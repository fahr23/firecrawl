import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "base" / "collector-window.sh"
RUNNING = (200, {"status": "running"})
COMPLETED = (200, {"status": "completed", "total": 2, "completed": 2, "fetched": 2, "failed": 0})


@pytest.fixture
def run_collector(tmp_path):
    trace = tmp_path / "trace"
    mocks = {
        "kubectl": """#!/bin/bash
case "$*" in
  *' get pods '*)
    if [ "$FAIL_POD_LIST" = 1 ]; then exit 1; fi
    if [ "$COLLECTOR_RUNNING" = 1 ]; then echo pod/collector; fi
    ;;
  *'--replicas=0') echo scale-down >> "$TRACE" ;;
esac
exit 0
""",
        "sleep": """#!/bin/bash
if [ "$INTERRUPT_POLL" = 1 ]; then kill -TERM "$PPID"; fi
exec /bin/sleep "$POLL_DELAY"
""",
    }
    for name, body in mocks.items():
        mock = tmp_path / name
        mock.write_text(body)
        mock.chmod(0o755)

    def run(responses, mode="collect", **settings):
        polls = 0

        def record(event):
            with trace.open("a") as handle:
                handle.write(f"{event}\n")

        class DataHub(BaseHTTPRequestHandler):
            def do_GET(self):
                nonlocal polls
                record(f"poll-{polls + 1}")
                code, body = responses[min(polls, len(responses) - 1)]
                polls += 1
                if code is not None:
                    self.respond(code, body)

            def do_POST(self):
                record(f"post-{self.path.rsplit('/', 2)[-2]}")
                self.respond(200, {"status": "started"})

            def respond(self, code, body):
                self.send_response(code)
                self.end_headers()
                self.wfile.write((body if isinstance(body, str) else json.dumps(body)).encode())

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), DataHub) as server:
            worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
            worker.start()
            try:
                result = subprocess.run(
                    ["bash", str(SCRIPT), mode],
                    env={
                        **os.environ,
                        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
                        "TRACE": str(trace),
                        "NO_PROXY": "127.0.0.1",
                        "POD_NAMESPACE": "test",
                        "FINANCE_API_URL": f"http://127.0.0.1:{server.server_port}",
                        "ISYATIRIM_ENABLED": "false",
                        "SOCIAL_TICKERS": "",
                        "FUNDAMENTAL_TIMEOUT_SECONDS": "5",
                        "FAIL_POD_LIST": "0",
                        "COLLECTOR_RUNNING": "0",
                        "INTERRUPT_POLL": "0",
                        "POLL_DELAY": "0",
                        **settings,
                    },
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
            finally:
                server.shutdown()
                worker.join()
        return result, trace.read_text().splitlines() if trace.exists() else []

    return run


@pytest.mark.parametrize(
    "unreliable",
    [
        (None, ""),
        (503, COMPLETED[1]),
        (302, COMPLETED[1]),
        (200, "invalid JSON"),
        (200, {"status": "unexpected"}),
        (200, {"status": "idle"}),
        (200, {"status": "completed", "total": 2, "completed": 1, "fetched": 1, "failed": 0}),
    ],
    ids=["connection-closed", "http-error", "redirect", "invalid-json", "unknown-status", "idle-after-start", "invalid-counters"],
)
def test_collect_waits_for_confirmed_completion(run_collector, unreliable):
    result, events = run_collector([unreliable, RUNNING, COMPLETED])

    assert result.returncode == 0, result.stdout + result.stderr
    assert events == [
        "post-news-sentiment", "post-fundamental", "poll-1", "poll-2", "poll-3",
        "scale-down", "post-disclosures", "post-youtube-sentiment",
    ]


@pytest.mark.parametrize(
    ("state", "message"),
    [
        ({**COMPLETED[1], "fetched": 1, "failed": 1}, "partial"),
        ({**COMPLETED[1], "fetched": 0, "failed": 2}, "failed"),
        ({"status": "failed"}, "failed"),
    ],
    ids=["partial", "all-tickers-failed", "aborted-run"],
)
def test_collect_reports_unsuccessful_terminal_run(run_collector, state, message):
    result, events = run_collector([RUNNING, (200, state)])

    assert result.returncode == 1, result.stdout + result.stderr
    assert f"KAP fundamentals {message}" in result.stdout
    if state["status"] == "completed":
        assert f"({state['fetched']} fetched, {state['failed']} failed)" in result.stdout
    assert events == [
        "post-news-sentiment", "post-fundamental", "poll-1", "poll-2",
        "scale-down", "post-disclosures", "post-youtube-sentiment",
    ]


@pytest.mark.parametrize("unresolved", [RUNNING, (503, {})], ids=["still-running", "unreachable"])
def test_collect_timeout_leaves_firecrawl_up(run_collector, unresolved):
    result, events = run_collector([unresolved], FUNDAMENTAL_TIMEOUT_SECONDS="1", POLL_DELAY="1")

    assert result.returncode == 1, result.stdout + result.stderr
    assert "poll-1" in events
    assert "scale-down" not in events
    assert "post-disclosures" in events


def test_collector_termination_does_not_stop_active_kap(run_collector):
    result, events = run_collector([RUNNING], INTERRUPT_POLL="1")

    assert result.returncode == 143, result.stdout + result.stderr
    assert "scale-down" not in events


@pytest.mark.parametrize(
    ("response", "settings", "events", "exit_code"),
    [
        (RUNNING, {}, ["poll-1"], 0),
        ((503, {}), {}, ["poll-1"], 1),
        (COMPLETED, {}, ["poll-1", "scale-down"], 0),
        ((200, {"status": "idle"}), {}, ["poll-1", "scale-down"], 0),
        (COMPLETED, {"COLLECTOR_RUNNING": "1"}, [], 0),
        (COMPLETED, {"FAIL_POD_LIST": "1"}, [], 1),
    ],
    ids=["active-kap", "unreachable", "completed", "idle", "active-collector", "unknown-pods"],
)
def test_sleeper_requires_inactive_kap(run_collector, response, settings, events, exit_code):
    result, actual_events = run_collector([response], "sleep-if-idle", **settings)

    assert result.returncode == exit_code, result.stdout + result.stderr
    assert actual_events == events

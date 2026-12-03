#!/usr/bin/env bash
# Collector window for the Data Hub workspace.
#
#   collect.sh collect        wake the Firecrawl stack, run Firecrawl-backed
#                             collections, put the stack back to 0, then run the
#                             collections that do not need Firecrawl.
#   collect.sh sleep-if-idle  safety net: scale the stack to 0 once both the
#                             collector pod and KAP collection are inactive.
set -uo pipefail

NS="${POD_NAMESPACE:?POD_NAMESPACE is required}"
API="${FINANCE_API_URL:-http://data-hub-api:8000}"
# Dependencies first; firecrawl-api's init containers wait for them anyway.
DEPS="redis rabbitmq go-html-to-md-service playwright-service"
STACK="firecrawl-api $DEPS"

log() { echo "[$(date -u +%FT%TZ)] $*"; }

sleep_stack() {
  log "scaling Firecrawl stack to 0"
  # shellcheck disable=SC2086
  kubectl -n "$NS" scale deploy $STACK --replicas=0
}

wake_stack() {
  log "waking Firecrawl stack"
  # shellcheck disable=SC2086
  kubectl -n "$NS" scale deploy $DEPS --replicas=1 || return 1
  for d in $DEPS; do
    kubectl -n "$NS" rollout status "deploy/$d" --timeout=5m || return 1
  done
  kubectl -n "$NS" scale deploy firecrawl-api --replicas=1 || return 1
  kubectl -n "$NS" rollout status deploy/firecrawl-api --timeout=10m || return 1
}

failures=0

# post NAME PATH JSON_BODY TIMEOUT_SECONDS
post() {
  local name="$1" path="$2" body="$3" timeout="$4" code
  log "-> $name"
  code=$(curl -sS -o /tmp/out.json -w '%{http_code}' --max-time "$timeout" \
    -H 'Content-Type: application/json' -X POST "$API$path" -d "$body") || code=000
  log "<- $name HTTP $code: $(head -c 500 /tmp/out.json 2>/dev/null)"
  case "$code" in
    200|202|409) ;;  # 202: started in the background; 409: a run is already going
    *) failures=$((failures + 1)) ;;
  esac
}

# Returns an outcome and, for a completed batch, its fetched and failed counts.
kap_outcome() {
  local response
  response=$(curl -fsS --max-time "${1:-10}" -w '\n%{http_code}' \
    "$API/api/external/v1/fundamental/collection-status") || return 1
  [ "${response##*$'\n'}" = 200 ] || return 1
  jq -ers '
    def count: type == "number" and . >= 0 and . == floor;
    if length != 1 then error("expected one KAP status response") else .[0] end
    | if .status == "completed" then
        if ([.total, .completed, .fetched, .failed] | all(count))
           and .total == .completed and .total == (.fetched + .failed) then
          [(if .failed == 0 then "completed"
            elif .fetched == 0 then "failed"
            else "partial" end), .fetched, .failed] | @tsv
        else error("inconsistent KAP collection counts") end
      elif .status == "idle" or .status == "running" or .status == "failed" then .status
      else error("unrecognized KAP collection status") end
  ' <<< "${response%$'\n'*}"
}

# Return success once KAP can release Firecrawl. Record unsuccessful collections
# separately so direct collectors still run and the CronJob reports failure.
wait_for_kap() {
  local timeout="$1" deadline=$((SECONDS + $1)) remaining outcome status fetched failed
  while (( (remaining = deadline - SECONDS) > 0 )); do
    if outcome=$(kap_outcome "$((remaining < 10 ? remaining : 10))"); then
      read -r status fetched failed <<< "$outcome"
      case "$status" in
        completed) log "KAP fundamentals completed ($fetched fetched)"; return 0 ;;
        partial|failed)
          log "KAP fundamentals $status${fetched:+ ($fetched fetched, $failed failed)}"
          failures=$((failures + 1))
          return 0
          ;;
        idle) log "KAP fundamentals reported idle after the start request. Retrying status." ;;
      esac
    else
      log "KAP fundamentals status check failed. Retrying."
    fi
    remaining=$((deadline - SECONDS))
    if (( remaining > 0 )); then
      sleep "$((remaining < 30 ? remaining : 30))"
    fi
  done
  log "KAP fundamentals did not confirm completion within ${timeout}s. Leaving Firecrawl running for the next cleanup check."
  failures=$((failures + 1))
  return 1
}

sleep_when_kap_inactive() {
  local outcome
  if ! outcome=$(kap_outcome); then
    log "KAP fundamentals status could not be verified. Leaving Firecrawl running."
    return 1
  fi
  if [ "$outcome" = running ]; then
    log "KAP fundamentals is still running. Leaving Firecrawl running."
    return 0
  fi
  sleep_stack
}

collect() {
  local days="${DAYS_BACK:-2}"

  # KAP runs in the Finance API and can outlive this pod. The hourly sleeper
  # checks KAP before cleaning up after termination.
  trap 'exit 143' TERM INT

  if wake_stack; then
    post "news sentiment" /api/external/v1/news-sentiment/collect \
      "{\"days_back\": $days}" 1800
    if [ -n "${SOCIAL_TICKERS:-}" ]; then
      tickers=$(jq -cn --arg t "$SOCIAL_TICKERS" '$t | split(",") | map(gsub("\\s"; "")) | map(select(length > 0))')
      post "social sentiment" /api/external/v1/social-sentiment/collect \
        "{\"tickers\": $tickers, \"days_back\": $days, \"limit_per_ticker\": ${SOCIAL_LIMIT_PER_TICKER:-20}}" 1800
    fi
    # KAP financial statements need Firecrawl, so they must finish before sleep.
    # Bounded batch per day (never-collected tickers first); coverage accrues.
    post "KAP fundamentals" /api/external/v1/fundamental/collect \
      "{\"max_instruments\": ${FUNDAMENTAL_MAX_INSTRUMENTS:-20}}" 60
    if wait_for_kap "${FUNDAMENTAL_TIMEOUT_SECONDS:-1800}"; then
      sleep_stack || failures=$((failures + 1))
    fi
  else
    log "Firecrawl stack did not become ready; skipping Firecrawl-backed collections"
    failures=$((failures + 1))
    sleep_when_kap_inactive
  fi

  # These run inside the finance pod and do not use Firecrawl.
  # KAP disclosures via KAP's disclosure search API (plain HTTP): stored under
  # KAP's own index and ticker, and classified into events/dividends/calendar.
  post "KAP disclosures" /api/external/v1/kap/disclosures/collect \
    "{\"days_back\": $days}" 900
  post "YouTube sentiment" /api/external/v1/youtube-sentiment/collect \
    "{\"days_back\": $days, \"limit_per_channel\": ${YOUTUBE_LIMIT_PER_CHANNEL:-10}}" 3600
  if [ "${ISYATIRIM_ENABLED:-true}" = "true" ]; then
    # Starts a paced background task in the finance pod; poll
    # GET /api/external/v1/isyatirim/fundamentals/collection-status for progress.
    post "İş Yatırım fundamentals" /api/external/v1/isyatirim/fundamentals/collect \
      '{"force": false}' 60
    # Market history for the whole universe (+ corporate-action detection), so
    # point reads never trigger a fetch; poll .../market/collection-status.
    post "BIST market history" /api/external/v1/market/collect \
      "{\"days\": ${MARKET_DAYS:-7}}" 60
    # Daily ownership snapshot; history accrues one row per run.
    post "ownership snapshots" /api/external/v1/ownership/collect '{}' 60
  fi

  log "done with $failures failure(s)"
  [ "$failures" -eq 0 ]
}

sleep_if_idle() {
  local collectors
  if ! collectors=$(kubectl -n "$NS" get pods -l app=collector-window,mode=collect \
    --field-selector='status.phase!=Succeeded,status.phase!=Failed' -o name); then
    log "Collector pods could not be checked. Leaving Firecrawl running."
    return 1
  fi
  if [ -n "$collectors" ]; then
    log "collector active ($collectors); leaving the stack alone"
    return 0
  fi
  sleep_when_kap_inactive
}

case "${1:-collect}" in
  collect) collect ;;
  sleep-if-idle) sleep_if_idle ;;
  *) echo "usage: $0 [collect|sleep-if-idle]" >&2; exit 2 ;;
esac

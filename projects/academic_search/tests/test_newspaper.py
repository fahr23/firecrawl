"""Daily publication editions through the workspace API, with mocked OpenAlex."""

import asyncio
from datetime import datetime, timedelta, timezone
import json
import sqlite3
from unittest.mock import Mock

from fastapi.testclient import TestClient
from academic_search import newspaper
from academic_search.config import Config
from academic_search.project_store import ProjectStore
from academic_search.providers import OpenAlexSearcher
from academic_search.service import create_app, get_journal_searcher


PATH = "/api/v1/newspaper"


def publication(label, day):
    return [{
        "title": label, "summary": f"Abstract for {label}.",
        "url": "https://journal.example/" + label.lower().replace(" ", "-"),
        "publisher": "Example Journal", "published_at": day.isoformat(), "work_type": "article",
    }], None


def test_editions_cover_every_topic_and_preserve_history(tmp_path, monkeypatch):
    db = str(tmp_path / "projects.db")
    store = ProjectStore(db)
    client = TestClient(create_app(store))
    now = datetime(2026, 12, 1, 8, tzinfo=timezone.utc)
    monkeypatch.setattr(newspaper, "clock", lambda: now)
    fetch = Mock(side_effect=lambda _, query, checked: publication(query or "Recent studies", checked))
    monkeypatch.setattr(newspaper, "fetch_publications", fetch)

    for name in ("Solar forecasting", "Supply chains"):
        response = client.post("/api/v1/projects", json={"name": name, "research_question": "Private notes"})
        assert response.status_code == 201
    response = client.post(f"{PATH}/interests", json={"name": " Climate policy "})
    assert response.status_code == 201
    interest = response.json()
    assert client.post(f"{PATH}/interests", json={"name": "climate  policy"}).status_code == 409
    assert client.get(PATH).json()["edition"] is None

    first = client.post(f"{PATH}/check").json()["edition"]
    assert first["day"] == "2026-12-01"
    assert [section["kind"] for section in first["sections"]] == ["publications", "study", "study", "interest"]
    assert {section["stories"][0]["title"] for section in first["sections"]} == {
        "Recent studies", "Solar forecasting", "Supply chains", "Climate policy",
    }
    assert all(call.args[1] != "Private notes" for call in fetch.call_args_list)
    assert client.post(f"{PATH}/check").json()["edition"] == first
    assert fetch.call_count == 4

    now += timedelta(days=1)
    assert client.delete(f"{PATH}/interests/{interest['id']}").status_code == 204
    app = create_app(ProjectStore(db))
    asyncio.run(app.state.newspaper.build())
    reopened = TestClient(app)
    second = reopened.get(PATH).json()
    assert second["history"] == ["2026-12-02", "2026-12-01"]
    assert all(section["kind"] != "interest" for section in second["edition"]["sections"])
    assert reopened.get(PATH, params={"day": "2026-12-01"}).json()["edition"] == first


def test_provider_failures_are_distinct_from_no_publications_and_retry(tmp_path, monkeypatch):
    store = ProjectStore(str(tmp_path / "projects.db"))
    client = TestClient(create_app(store))
    now = datetime(2026, 12, 1, 5, tzinfo=timezone.utc)
    monkeypatch.setattr(newspaper, "clock", lambda: now)
    client.post(f"{PATH}/interests", json={"name": "Narrow topic"})
    fetch = Mock()

    def coverage(_, query, checked):
        if query:
            return [], None
        if fetch.call_count <= 2:
            return publication("General", checked)
        return [], {"code": "rate_limited"}

    fetch.side_effect = coverage
    monkeypatch.setattr(newspaper, "fetch_publications", fetch)
    assert [s["status"] for s in client.post(f"{PATH}/check").json()["edition"]["sections"]] == ["ready", "empty"]
    refreshed = client.post(f"{PATH}/check?refresh=true").json()["edition"]
    assert [s["status"] for s in refreshed["sections"]] == ["unavailable", "empty"]
    assert refreshed["sections"][0]["stories"][0]["title"] == "General"
    client.post(f"{PATH}/check")
    assert fetch.call_count == 4

    now += timedelta(minutes=31)
    fetch.side_effect = None
    fetch.return_value = publication("Recovered", now.date())
    recovered = client.post(f"{PATH}/check").json()["edition"]
    assert fetch.call_count == 5
    assert recovered["sections"][0]["status"] == "ready"
    assert recovered["sections"][1]["status"] == "empty"


def test_newspaper_schedule_uses_istanbul_morning_and_adds_new_topics(monkeypatch):
    app = create_app(ProjectStore(":memory:"))
    client = TestClient(app)
    now = datetime(2026, 12, 1, 3, 59, tzinfo=timezone.utc)
    monkeypatch.setattr(newspaper, "clock", lambda: now)
    fetch = Mock(side_effect=lambda _, query, checked: publication(query or "Overview", checked))
    monkeypatch.setattr(newspaper, "fetch_publications", fetch)

    asyncio.run(app.state.newspaper.build())
    fetch.assert_not_called()
    now += timedelta(minutes=1)
    asyncio.run(app.state.newspaper.build())
    assert client.get(PATH).json()["edition"]["day"] == "2026-12-01"
    assert fetch.call_args.args[1:] == (None, now.date())

    assert client.post("/api/v1/projects", json={"name": "Energy transition"}).status_code == 201
    pending = client.get(PATH).json()
    assert pending["pending"]
    assert pending["edition"]["sections"][-1]["status"] == "pending"
    updated = client.post(f"{PATH}/check").json()
    assert not updated["pending"]
    assert updated["edition"]["sections"][-1]["stories"][0]["title"] == "Energy transition"
    assert fetch.call_count == 2


def test_broader_search_is_labeled_and_leaves_other_topics_intact(monkeypatch):
    client = TestClient(create_app(ProjectStore(":memory:")))
    for name in ["AI renewable energy", "Ocean currents"]:
        assert client.post("/api/v1/projects", json={"name": name}).status_code == 201
    fetch = Mock(side_effect=lambda _, query, day: ([], None) if query == "AI renewable energy"
                 else publication(query or "Overview", day))
    monkeypatch.setattr(newspaper, "fetch_publications", fetch)

    sections = client.post(f"{PATH}/check").json()["edition"]["sections"]
    assert sections[1]["name"] == "AI renewable energy"
    assert sections[1]["coverage_query"] == "renewable energy"
    assert sections[1]["stories"][0]["title"] == "renewable energy"
    assert sections[2]["coverage_query"] is None
    assert fetch.call_count == 4


def test_newspaper_accepts_recent_journal_publications_and_rejects_other_works(monkeypatch):
    now = datetime(2026, 12, 1, 8, tzinfo=timezone.utc)
    monkeypatch.setattr(newspaper, "clock", lambda: now)
    journal = {"type": "journal", "display_name": "Example Journal"}
    work = {"title": "Grid study", "type": "article", "publication_date": "2026-11-30",
            "doi": "https://doi.org/10.1234/grid", "authorships": [{"author": {"display_name": "A. Researcher"}}],
            "primary_location": {"source": journal, "landing_page_url": "https://journal.example/grid"},
            "abstract_inverted_index": {"An": [0], "abstract.": [1]}}
    searcher = OpenAlexSearcher(Config())
    payload = {"results": [
        work, {"type": []}, {**work, "is_retracted": True, "doi": "https://doi.org/10.1234/retracted"},
        {**work, "is_pulled": True, "doi": "https://doi.org/10.1234/pulled"},
        {**work, "title": "Duplicate", "primary_location": {"source": journal}},
        {**work, "publication_date": "2026-12-02", "doi": "https://doi.org/10.1234/future"},
        {**work, "publication_date": "2026-09-01", "doi": "https://doi.org/10.1234/old"},
        {**work, "type": "posted-content", "doi": "https://doi.org/10.1234/posted"},
        {**work, "primary_location": {"source": {"type": "other"}}, "doi": "https://doi.org/10.1234/news"},
    ]}
    mocked = Mock(return_value=payload)
    monkeypatch.setattr(searcher, "_make_request", mocked)
    app = create_app(ProjectStore(":memory:"))
    app.dependency_overrides[get_journal_searcher] = lambda: searcher
    response = TestClient(app).post(f"{PATH}/check").json()
    assert response["provider"] == "OpenAlex"
    assert response["edition"]["sections"][0]["stories"] == [{
        "title": "Grid study", "work_type": "article", "published_at": "2026-11-30", "date_precision": None,
        "publisher": "Example Journal", "authors": "A. Researcher", "doi": "10.1234/grid",
        "url": "https://journal.example/grid", "summary": "An abstract.",
    }]
    assert "type:article|review,primary_location.source.type:journal" in mocked.call_args.args[1]["filter"]
    assert "to_publication_date:2026-12-01" in mocked.call_args.args[1]["filter"]
    assert mocked.call_args.args[1]["sort"] == "publication_date:desc"


def test_news_issues_are_outside_the_publication_archive(tmp_path, monkeypatch):
    db = str(tmp_path / "projects.db")
    now = datetime(2026, 12, 1, 8, tzinfo=timezone.utc)
    monkeypatch.setattr(newspaper, "clock", lambda: now)
    with sqlite3.connect(db) as connection:
        connection.execute("CREATE TABLE newspaper_editions (day TEXT PRIMARY KEY, checked_at TEXT, sections_json TEXT)")
        connection.execute("INSERT INTO newspaper_editions VALUES (?, ?, ?)",
                           (now.date().isoformat(), now.isoformat(), '[{"kind": "headlines"}]'))
    client = TestClient(create_app(ProjectStore(db)))
    view = client.get(PATH).json()
    assert view["pending"] and view["edition"] is None and view["history"] == []
    monkeypatch.setattr(newspaper, "fetch_publications", lambda _, query, day: publication("Recent research", day))
    issue = client.post(f"{PATH}/check").json()["edition"]
    assert issue["sections"][0]["kind"] == "publications"
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM newspaper_editions").fetchone()[0] == 1


def test_archive_search_uses_publication_dates_and_deduplicates_preserving_saved_sources():
    store = ProjectStore(":memory:")
    client = TestClient(create_app(store))
    now = datetime(2026, 12, 2, 8, tzinfo=timezone.utc)
    first, newest = "2026-12-01", "2026-12-02"
    early = {**publication("Storage study", now.date() - timedelta(days=3))[0][0],
             "authors": "İpek Kaya", "doi": "10.1234/STORAGE"}
    latest = publication("New journal review", now.date() - timedelta(days=1))[0][0]
    section = {"id": "energy", "name": "Grid storage", "kind": "study", "status": "ready", "stories": [early, latest]}
    with store._lock, store._connection:
        # A saved issue created before source snapshots were introduced.
        store._connection.execute("INSERT INTO newspaper_publication_editions VALUES (?, ?, ?)",
                                  (first, now.isoformat(), json.dumps([section])))
    replacement = {**early, "url": "https://publisher.example/storage", "doi": "10.1234/storage"}
    overview = {**section, "id": "publications", "name": "Latest across academia", "stories": [replacement]}
    store.newspaper.save(newest, now, [overview])
    store.newspaper.save(newest, now, [{**overview, "stories": []}])

    result = client.get(f"{PATH}/publications").json()
    assert [paper["title"] for paper in result["items"]] == ["New journal review", "Storage study"]
    assert result["total"] == 2
    assert result["items"][1]["url"] == replacement["url"] and result["items"][1]["day"] == newest
    assert {item["name"] for item in result["sections"]} == {"Grid storage", "Latest across academia"}

    for query in ("kaya journal", "10.1234/storage", "https://doi.org/10.1234/STORAGE", "abstract storage"):
        filtered = client.get(f"{PATH}/publications", params={"q": query, "section_id": "energy"}).json()
        assert [paper["url"] for paper in filtered["items"]] == [early["url"]]
        assert filtered["items"][0]["day"] == first
    assert client.get(f"{PATH}/publications", params={"q": "no matching authors"}).json()["total"] == 0
    assert client.get(f"{PATH}/publications", params={"page": 0}).status_code == 422


def test_archive_search_paginates_unique_publications():
    store = ProjectStore(":memory:")
    client = TestClient(create_app(store))
    now = datetime(2026, 12, 2, 8, tzinfo=timezone.utc)
    size = newspaper.ARCHIVE_PAGE_SIZE
    papers = [publication(f"Research report {index}", now.date())[0][0] for index in range(size + 2)]
    store.newspaper.save(now.date().isoformat(), now, [
        {"id": "publications", "name": "Latest across academia", "stories": papers},
    ])
    first = client.get(f"{PATH}/publications").json()
    second = client.get(f"{PATH}/publications", params={"page": 2}).json()
    assert len(first["items"]) == size and len(second["items"]) == 2
    assert first["total"] == second["total"] == size + 2
    assert {item["url"] for item in first["items"]}.isdisjoint(item["url"] for item in second["items"])

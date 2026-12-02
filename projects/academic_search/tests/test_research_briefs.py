"""Newspaper provenance and research-brief discovery through the local API."""

from datetime import datetime, timezone

from fastapi.testclient import TestClient

from academic_search import newspaper
from academic_search.project_store import ProjectStore
from academic_search.service import create_app


DAY = "2026-12-01"
URL = "https://journal.example/grid-storage"


def setup_workspace(monkeypatch):
    store = ProjectStore(":memory:")
    client = TestClient(create_app(store))
    now = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)
    article = {"title": "New grid storage capacity", "url": URL, "publisher": "Example Journal",
               "published_at": DAY, "date_precision": "day", "work_type": "article", "doi": "10.1234/grid"}
    monkeypatch.setattr(newspaper, "clock", lambda: now)
    store.newspaper.save(DAY, now, [
        {"id": "publications", "kind": "publications", "name": "Latest across academia",
         "status": "ready", "stories": [article]},
    ])
    first, second = (store.create_project({"name": name}) for name in ("Energy markets", "Climate policy"))
    url = f"/api/v1/projects/{first['id']}/workspace/ideas"
    return client, first, second, url


def test_newspaper_story_can_start_and_update_briefs_without_duplicates(monkeypatch):
    client, project, _, url = setup_workspace(monkeypatch)
    source = {"day": DAY, "section_id": "publications", "url": URL, "note": "Follow capacity announcements."}
    response = client.post(f"{url}/from-news", json={**source, "question": "How does storage change peak demand?"})
    assert response.status_code == 201
    brief = response.json()
    [story] = brief["data"]["news"]
    assert story == {"edition_day": DAY, "section": "Latest across academia", "url": URL,
                     "title": "New grid storage capacity", "publisher": "Example Journal",
                     "published_at": DAY, "date_precision": "day", "work_type": "article",
                     "doi": "10.1234/grid", "note": source["note"]}
    assert brief["data"]["evidence"] == []
    assert client.post(f"{url}/from-news", json={
        **source, "question": brief["data"]["question"],
    }).json() == brief

    prior = client.post(url, json={"data": {"question": "How is demand forecast?", "group": "Forecasting"}}).json()
    attached = client.post(f"{url}/from-news", json={**source, "brief_id": prior["id"]}).json()
    assert attached["revision"] == 2 and attached["id"] == prior["id"]
    assert attached["data"]["group"] == "Forecasting"
    assert client.post(f"{url}/from-news", json={**source, "brief_id": prior["id"]}).json() == attached

    legacy = client.put(f"{url}/{attached['id']}", json={"revision": 2, "data": {
        "question": attached["data"]["question"], "rationale": "New rationale",
    }}).json()
    assert legacy["data"]["news"] == [story]
    revised = client.put(f"{url}/{attached['id']}", json={"revision": 3, "data": {
        **legacy["data"], "news": [{**story, "title": "Forged title", "note": "Revised context"}],
    }}).json()
    assert revised["data"]["news"] == [{**story, "note": "Revised context"}]

    for query in ("capacity announcements", "STORAGE capacity", "Example Journal", "10.1234/grid"):
        assert client.get("/api/v1/research-briefs", params={"q": query}).json()["items"]
    matched = client.get("/api/v1/research-briefs", params={"q": "REVISED context", "project_id": project["id"]})
    assert [(item["id"], item["project_name"]) for item in matched.json()["items"]] == [
        (prior["id"], project["name"]),
    ]


def test_brief_search_and_story_scope_failures(monkeypatch):
    client, first, second, url = setup_workspace(monkeypatch)
    foreign = f"/api/v1/projects/{second['id']}/workspace/ideas"
    brief = client.post(foreign, json={"data": {"question": "Forecast electricity", "group": "Energy & Policy"}}).json()
    found = client.get("/api/v1/research-briefs", params={"q": "forecast policy"}).json()["items"]
    assert [item["id"] for item in found] == [brief["id"]]
    assert client.get("/api/v1/research-briefs", params={"q": "forecast", "project_id": first["id"]}).json() == {"items": []}
    source = {"day": DAY, "section_id": "publications", "url": URL}
    assert client.post(f"{url}/from-news", json={**source, "brief_id": brief["id"]}).status_code == 404
    assert client.post(f"{url}/from-news", json={**source, "url": "https://other.example", "question": "Test?"}).status_code == 404
    assert client.post(f"{url}/from-news", json=source).status_code == 422
    assert client.post(url, json={"data": {"question": "Test?", "news": [{
        "edition_day": DAY, "section": "World headlines", "url": URL, "title": "Fake link",
        "publisher": "Example Press", "published_at": f"{DAY}T10:00:00+00:00",
    }]}}).status_code == 422


def test_publication_remains_attachable_after_its_edition_is_refreshed(monkeypatch):
    client, _, _, url = setup_workspace(monkeypatch)
    store = client.app.state.project_store
    original = store.newspaper.edition(DAY)["sections"][0]["stories"][0]
    # Model an existing edition from before publication references were indexed.
    with store._lock, store._connection:
        store._connection.execute("DELETE FROM newspaper_publication_sources")
    monkeypatch.setattr(newspaper, "fetch_publications", lambda *_: ([], None))
    refreshed = client.post("/api/v1/newspaper/check?refresh=true")
    assert refreshed.status_code == 200
    assert refreshed.json()["edition"]["sections"][0]["stories"] == []

    request = {"day": DAY, "section_id": "publications", "url": URL,
               "question": "How large is the change in demand?", "note": "Check the reported baseline."}
    created = client.post(f"{url}/from-news", json=request)
    assert created.status_code == 201
    assert created.json()["data"]["news"][0]["title"] == original["title"]
    assert created.json()["data"]["news"][0]["doi"] == original["doi"]
    assert client.post(f"{url}/from-news", json=request).json() == created.json()

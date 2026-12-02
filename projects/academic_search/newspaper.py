"""Build and archive a daily edition of recent scholarly publications."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta, timezone
import json
import logging
from typing import Optional
from urllib.parse import urlsplit
import uuid
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field
from . import discovery
from .literature_store import _doi, _url


logger = logging.getLogger(__name__)
EDITION_ZONE = ZoneInfo("Europe/Istanbul")
EDITION_TIME = time(7)
RETRY_AFTER = timedelta(minutes=30)
PUBLICATION_WINDOW = 30
WORK_TYPES = ("article", "review")
ARCHIVE_PAGE_SIZE = 12


def clock():
    return datetime.now(timezone.utc)


def publication_url(value):
    if (not isinstance(value, str) or not value or len(value) > 4000
            or any(char.isspace() or ord(char) < 32 for char in value)):
        return None
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    if parsed.scheme in {"http", "https"} and parsed.hostname and not parsed.username and not parsed.password:
        return parsed._replace(fragment="").geturl()
    return None


def fetch_publications(searcher, query, day):
    """Return a bounded OpenAlex sample of recent journal articles and reviews."""
    start = day - timedelta(days=PUBLICATION_WINDOW - 1)
    filters = discovery._corpus_filter(
        query,
        f"type:article|review,primary_location.source.type:journal,has_abstract:true,"
        f"from_publication_date:{start},to_publication_date:{day}",
    )
    limit = 4 if query else 6
    data, error = discovery._works(searcher, {
        "filter": filters, "sort": "publication_date:desc", "per_page": 2 * limit,
    }, "results")
    if error:
        return [], error

    publications = []
    seen = set()
    for work in data["results"]:
        if not isinstance(work, dict) or work.get("type") not in WORK_TYPES:
            continue
        if work.get("is_retracted") or work.get("is_pulled"):
            continue
        try:
            published = date.fromisoformat(work.get("publication_date", ""))
        except (TypeError, ValueError):
            continue
        if not start <= published <= day:
            continue
        location = work.get("primary_location") or {}
        source = location.get("source") if isinstance(location, dict) else None
        if not isinstance(source, dict) or source.get("type") != "journal":
            continue
        article = searcher._parse_work(work)
        if not article or not isinstance(article.title, str) or not article.title.strip():
            continue
        link = next(filter(None, map(publication_url, (article.url, work.get("doi"), work.get("id")))), None)
        identity = article.doi.casefold() if article.doi else link
        if not link or identity in seen:
            continue
        abstract = " ".join((article.abstract or "").split())
        excerpt = abstract[:419].rsplit(" ", 1)[0] + "…" if len(abstract) > 420 else abstract
        precision = work.get("publication_date_precision")
        journal = source.get("display_name")
        journal = journal.strip() if isinstance(journal, str) else ""
        publications.append({
            "title": article.title.strip()[:320], "summary": excerpt, "url": link,
            "publisher": (journal or "Journal name unavailable")[:255],
            "authors": article.authors, "doi": article.doi, "work_type": work["type"],
            "published_at": published.isoformat(), "date_precision": precision if precision in ("day", "month", "year") else None,
        })
        seen.add(identity)
    return sorted(publications, key=lambda item: item["published_at"], reverse=True)[:limit], None


def broader_query(query):
    words = query.split()
    if len(words) > 2:
        if words[-1].casefold() in {"study", "research", "project"}:
            words.pop()
        return " ".join(words[-2:])
    return None


class DuplicateInterest(ValueError):
    pass


class NewspaperStore:
    def __init__(self, connection, lock):
        self.db = connection
        self.lock = lock
        with self.lock:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS newspaper_interests (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, normalized_name TEXT NOT NULL UNIQUE
                );
                CREATE TABLE IF NOT EXISTS newspaper_publication_editions (
                    day TEXT PRIMARY KEY, checked_at TEXT NOT NULL, sections_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS newspaper_publication_sources (
                    day TEXT NOT NULL REFERENCES newspaper_publication_editions(day),
                    section_id TEXT NOT NULL,
                    url TEXT NOT NULL,
                    source_json TEXT NOT NULL,
                    PRIMARY KEY (day, section_id, url)
                );
            """)

    def interests(self):
        with self.lock:
            return [dict(row) for row in self.db.execute(
                "SELECT id, name FROM newspaper_interests ORDER BY name COLLATE NOCASE, id"
            )]

    def add_interest(self, name):
        name = " ".join(name.split())
        interest_id = str(uuid.uuid4())
        with self.lock, self.db:
            inserted = self.db.execute(
                "INSERT INTO newspaper_interests VALUES (?, ?, ?) ON CONFLICT(normalized_name) DO NOTHING",
                (interest_id, name, name.casefold()),
            )
            if not inserted.rowcount:
                raise DuplicateInterest(name)
        return {"id": interest_id, "name": name}

    def remove_interest(self, interest_id):
        with self.lock, self.db:
            return self.db.execute("DELETE FROM newspaper_interests WHERE id = ?", (interest_id,)).rowcount > 0

    def edition(self, day):
        with self.lock:
            row = self.db.execute("SELECT * FROM newspaper_publication_editions WHERE day = ?", (day,)).fetchone()
        return {"day": day, "checked_at": row["checked_at"], "sections": json.loads(row["sections_json"])} if row else None

    def history(self):
        with self.lock:
            return [row["day"] for row in self.db.execute(
                "SELECT day FROM newspaper_publication_editions ORDER BY day DESC LIMIT 90"
            )]

    def publication_source(self, day, section_id, url):
        with self.lock:
            row = self.db.execute(
                "SELECT source_json FROM newspaper_publication_sources WHERE day = ? AND section_id = ? AND url = ?",
                (day, section_id, url),
            ).fetchone()
            if row:
                return json.loads(row["source_json"])
            edition = self.edition(day)
            for section in (edition or {}).get("sections", []):
                if section["id"] == section_id:
                    for publication in section["stories"]:
                        if publication["url"] == url:
                            return {**publication, "section": section["name"]}
        return None

    def search_publications(self, query, section_id, page):
        with self.lock:
            snapshots = self.db.execute(
                "SELECT day, section_id, source_json FROM newspaper_publication_sources "
                "ORDER BY day DESC, section_id, url"
            ).fetchall()
            older_editions = self.db.execute(
                """SELECT day, sections_json FROM newspaper_publication_editions AS edition
                   WHERE NOT EXISTS (
                     SELECT 1 FROM newspaper_publication_sources WHERE day = edition.day
                   ) ORDER BY day DESC"""
            ).fetchall()
        candidates = [
            {**json.loads(row["source_json"]), "day": row["day"], "section_id": row["section_id"]}
            for row in snapshots
        ]
        candidates.extend(
            {**paper, "day": row["day"], "section_id": section["id"], "section": section["name"]}
            for row in older_editions
            for section in json.loads(row["sections_json"])
            for paper in section["stories"]
        )
        # Use the most recent matching issue as the source of a repeated paper.
        candidates.sort(key=lambda paper: paper["day"], reverse=True)
        terms = query.casefold().split()
        sections = {}
        papers = {}
        for paper in candidates:
            sections.setdefault(paper["section_id"], paper["section"])
            if section_id and paper["section_id"] != section_id:
                continue
            doi = _doi(paper.get("doi")) or _doi(paper.get("url"))
            searchable = " ".join(str(paper.get(key) or "") for key in (
                "title", "authors", "publisher", "summary", "url",
            )).casefold()
            if doi:
                searchable += f" https://doi.org/{doi}"
            if not all(term in searchable for term in terms):
                continue
            identity = doi or _url(paper["url"]) or paper["url"]
            papers.setdefault(identity, paper)
        matches = sorted(papers.values(), key=lambda paper: (
            paper["published_at"], paper["day"], paper["title"].casefold(),
        ), reverse=True)
        start = (page - 1) * ARCHIVE_PAGE_SIZE
        return {
            "items": matches[start:start + ARCHIVE_PAGE_SIZE],
            "sections": [{"id": key, "name": name} for key, name in sorted(sections.items(), key=lambda item: item[1].casefold())],
            "page": page, "page_size": ARCHIVE_PAGE_SIZE, "total": len(matches),
        }

    def save(self, day, now, sections):
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            previous = self.edition(day)
            self.db.execute(
                """INSERT INTO newspaper_publication_editions VALUES (?, ?, ?) ON CONFLICT(day) DO UPDATE
                   SET checked_at = excluded.checked_at, sections_json = excluded.sections_json""",
                (day, now.isoformat(), json.dumps(sections, ensure_ascii=False)),
            )
            self.db.executemany(
                "INSERT OR IGNORE INTO newspaper_publication_sources VALUES (?, ?, ?, ?)",
                (
                    (day, section["id"], publication["url"],
                     json.dumps({**publication, "section": section["name"]}, ensure_ascii=False))
                    for section in [*(previous or {}).get("sections", []), *sections]
                    for publication in section["stories"]
                ),
            )


class Newspaper:
    def __init__(self, projects, get_openalex):
        self.projects = projects
        self.store = projects.newspaper
        self.get_openalex = get_openalex
        self.build_lock = asyncio.Lock()

    def sections(self, interests):
        studies = sorted(self.projects.list_projects(), key=lambda project: project["name"].casefold())
        return [
            {"id": "publications", "kind": "publications", "name": "Latest across academia"},
            *({"id": project["id"], "kind": "study", "name": project["name"]} for project in studies),
            *({**interest, "kind": "interest"} for interest in interests),
        ]

    @staticmethod
    def saved_sections(edition):
        return {(item["id"], item["name"]): item for item in edition["sections"]} if edition else {}

    def view(self, day=None):
        today = clock().astimezone(EDITION_ZONE).date().isoformat()
        selected = day or today
        edition = self.store.edition(selected)
        interests = self.store.interests()
        pending = False
        if selected == today:
            desired = self.sections(interests)
            previous = self.saved_sections(edition)
            pending = len(previous) != len(desired) or any(
                (item["id"], item["name"]) not in previous for item in desired
            )
            if edition:
                edition["sections"] = [
                    previous.get((item["id"], item["name"]), {**item, "status": "pending", "stories": []})
                    for item in desired
                ]
        return {
            "today": today, "day": selected, "edition": edition, "history": self.store.history(),
            "interests": interests, "pending": pending, "timezone": EDITION_ZONE.key,
            "provider": "OpenAlex", "publication_window_days": PUBLICATION_WINDOW,
        }

    async def build(self, *, manual=False, refresh=False):
        async with self.build_lock:
            now = clock()
            local = now.astimezone(EDITION_ZONE)
            if not manual and local.time() < EDITION_TIME:
                return
            day = local.date().isoformat()
            edition = await run_in_threadpool(self.store.edition, day)
            interests = await run_in_threadpool(self.store.interests)
            desired = await run_in_threadpool(self.sections, interests)
            previous = self.saved_sections(edition)
            limit = asyncio.Semaphore(5)
            fetches = {}

            async def get_stories(query):
                async with limit:
                    papers, error = await run_in_threadpool(fetch_publications, self.get_openalex(), query, local.date())
                    if error:
                        logger.info("Publication search unavailable (%s)", error.get("code", "provider_error"))
                    return ("unavailable" if error else "ready" if papers else "empty"), papers

            async def lookup(query):
                key = query.casefold() if query else None
                if key not in fetches:
                    fetches[key] = asyncio.create_task(get_stories(query))
                return await fetches[key]

            async def update(section):
                prior = previous.get((section["id"], section["name"]))
                if prior and not refresh:
                    if prior["status"] != "unavailable" or now < datetime.fromisoformat(prior["checked_at"]) + RETRY_AFTER:
                        return prior
                query = None if section["kind"] == "publications" else section["name"]
                status, stories = await lookup(query)
                coverage_query = None
                if status == "empty" and query:
                    related = broader_query(query)
                    if related:
                        related_status, related_stories = await lookup(related)
                        if related_status == "ready":
                            status, stories, coverage_query = related_status, related_stories, related
                if status == "unavailable" and prior:
                    stories = prior["stories"]
                    coverage_query = prior.get("coverage_query")
                return {**section, "status": status, "stories": stories,
                        "coverage_query": coverage_query, "checked_at": now.isoformat()}

            sections = await asyncio.gather(*(update(section) for section in desired))
            if not edition or edition["sections"] != sections:
                await run_in_threadpool(self.store.save, day, now, sections)

    async def scheduler(self):
        while True:
            await asyncio.sleep(30)
            try:
                await self.build()
            except Exception:
                logger.exception("Newspaper edition could not complete")


class InterestInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=2, max_length=160)


def newspaper_router(newspaper):
    router = APIRouter(prefix="/api/v1/newspaper", tags=["Daily newspaper"])

    @router.get("")
    def edition(response: Response, day: Optional[date] = None):
        response.headers["Cache-Control"] = "no-store"
        return newspaper.view(day.isoformat() if day else None)

    @router.get("/publications")
    def publications(response: Response, q: str = Query("", max_length=250),
                     section_id: str = Query("", max_length=90), page: int = Query(1, ge=1)):
        response.headers["Cache-Control"] = "no-store"
        return newspaper.store.search_publications(q, section_id, page)

    @router.post("/check")
    async def check(refresh: bool = False):
        await newspaper.build(manual=True, refresh=refresh)
        return await run_in_threadpool(newspaper.view)

    @router.post("/interests", status_code=201)
    def add_interest(interest: InterestInput):
        try:
            return newspaper.store.add_interest(interest.name)
        except DuplicateInterest:
            raise HTTPException(409, "This interest is already on your newspaper.") from None

    @router.delete("/interests/{interest_id}", status_code=204)
    def remove_interest(interest_id: str):
        if not newspaper.store.remove_interest(interest_id):
            raise HTTPException(404, "Newspaper interest was not found.")
        return Response(status_code=204)

    return router

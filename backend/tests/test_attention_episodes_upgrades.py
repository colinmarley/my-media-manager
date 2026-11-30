"""
The To-Do kinds ``missing_episodes`` and ``upgrade_candidate``
(services/attention_service.py), the season dismissals of api/attention.py,
and the stored episode file flags kept fresh (episode_sync.refresh_series_files).

The builder tests run anywhere. The rest need Postgres: set
INGRESS_TRIAGE_TEST_DATABASE_URL to a throwaway ``postgres:16``.
"""

import os
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from services import attention_service as svc
from services import episode_sync
from services.library_inventory_service import changed_series, episode_key

TEST_DB_URL = os.environ.get("INGRESS_TRIAGE_TEST_DATABASE_URL")
integration = pytest.mark.skipif(not TEST_DB_URL, reason="INGRESS_TRIAGE_TEST_DATABASE_URL not set")

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
AIRED = "2001-01-01"
FUTURE = "2099-01-01"


# ---------------------------------------------------------------------------
# builders, no database
# ---------------------------------------------------------------------------

def _series_inputs(files, episodes, today=date(2026, 11, 29)):
    from db.models import Series

    inputs = svc.AttentionInputs(files=list(files), episodes=list(episodes), today=today)
    row = Series(id="s1", title="The Show", running_years=["2001"], imdb_id="tt0000001", raw_data={"title": "The Show"})
    inputs.titles[("series", "s1")] = svc.title_info("series", row)
    return inputs


def _file(id_, season, episode, end=None, *, role="episode", available=True, series_id="s1"):
    return SimpleNamespace(
        id=id_, series_id=series_id, movie_id=None, role=role, season_number=season, episode_number=episode,
        episode_end_number=end, is_available=available,
    )


def _ep(season, episode, air_date=AIRED, series_id="s1"):
    return svc.EpisodeRow(series_id=series_id, season_number=season, episode_number=episode, air_date=air_date)


def test_missing_episodes_counts_aired_numbered_episodes_without_specials():
    inputs = _series_inputs(
        files=[_file("f1", 1, 1), _file("f2", 1, 2, 3), _file("f3", 2, 1), _file("gone", 2, 2, available=False)],
        episodes=[
            _ep(0, 1),                                   # a special: not counted
            _ep(1, 1), _ep(1, 2), _ep(1, 3),             # E02-E03 is one file
            _ep(2, 1), _ep(2, 2), _ep(2, 3),             # E02's file is gone, E03 never had one
            _ep(2, 4, FUTURE), _ep(2, 5, None),          # not aired yet / no date
            _ep(2, 6, "2026-11-29"),                     # airs today: not missing yet
        ],
    )
    [item] = svc.build_missing_episodes(inputs)
    assert item["id"] == "missing_episodes:title:s1"
    assert item["title"] == "Missing 2 of 6 episodes"
    assert item["seasons"] == [{"seasonNumber": 2, "missing": 2, "aired": 3}]
    assert item["fingerprint"] == "seasons:2"
    assert item["detail"].startswith("Missing from season 2 (2 of 3). Specials")
    assert (item["mediaType"], item["mediaId"], item["catalogType"]) == ("series", "s1", "series")


def test_no_missing_episodes_item_without_episodes_or_without_files():
    never_fetched = _series_inputs(files=[_file("f1", 1, 1)], episodes=[])
    no_files = _series_inputs(files=[], episodes=[_ep(1, 1), _ep(1, 2)])
    extras_only = _series_inputs(files=[_file("x", 1, 1, role="extra")], episodes=[_ep(1, 1)])
    complete = _series_inputs(files=[_file("f1", 1, 1), _file("f2", 1, 2)], episodes=[_ep(1, 1), _ep(1, 2)])
    for inputs in (never_fetched, no_files, extras_only, complete):
        assert svc.build_missing_episodes(inputs) == []


def _dismissal(fingerprint, until=None):
    return SimpleNamespace(kind="missing_episodes", subject_type="title", subject_id="s1",
                           fingerprint=fingerprint, dismissed_until=until)


def test_season_dismissals_hide_or_narrow_the_item():
    inputs = _series_inputs(
        files=[_file("f1", 1, 1), _file("f2", 2, 1)],
        episodes=[_ep(1, 1), _ep(1, 2), _ep(2, 1), _ep(2, 2), _ep(2, 3)],
    )
    [item] = svc.build_missing_episodes(inputs)
    assert item["fingerprint"] == "seasons:1,2"

    assert svc.apply_dismissals([item], [_dismissal("seasons:1,2")], T0) == []
    assert svc.apply_dismissals([item], [_dismissal("seasons:1,2,5")], T0) == []
    [narrowed] = svc.apply_dismissals([item], [_dismissal("seasons:1")], T0)
    assert narrowed["title"] == "Missing 2 of 3 episodes"
    assert narrowed["seasons"] == [{"seasonNumber": 2, "missing": 2, "aired": 3}]
    assert narrowed["fingerprint"] == "seasons:1,2"  # dismissing it now covers both
    assert "seasons_dismissed" in narrowed["reasons"]
    # An expired dismissal does nothing.
    expired = _dismissal("seasons:1,2", until=datetime(2025, 1, 1, tzinfo=timezone.utc))
    assert svc.apply_dismissals([item], [expired], T0) == [item]


def test_season_set_parsing():
    assert svc.season_set("seasons:3,1") == {1, 3}
    assert svc.season_set(None) == set() and svc.season_set("other") == set()
    assert svc.seasons_fingerprint([3, 1, 3]) == "seasons:1,3"


def test_changed_series_sees_new_relinked_and_renumbered_episode_files():
    a = SimpleNamespace(id="a", series_id="s1", role="episode", season_number=1, episode_number=1,
                        episode_end_number=None, is_available=True)
    before = {"a": episode_key(a)}
    assert changed_series(before, [a]) == set()
    a.series_id = "s2"
    assert changed_series(before, [a]) == {"s1", "s2"}
    new = SimpleNamespace(id="n", series_id="s3", role="episode", season_number=1, episode_number=2,
                          episode_end_number=None, is_available=True)
    extra = SimpleNamespace(id="x", series_id="s4", role="extra", season_number=None, episode_number=None,
                            episode_end_number=None, is_available=True)
    assert changed_series({}, [new, extra]) == {"s3"}


def test_disc_format_labels():
    assert svc.disc_format_label("BLURAY") == "Blu-ray"
    assert svc.disc_format_label("Blu-ray") == "Blu-ray"
    assert svc.disc_format_label("UHD_BLURAY") == "4K Blu-ray"
    assert svc.disc_format_label("HD-DVD") == "HD DVD"


# ---------------------------------------------------------------------------
# Postgres
# ---------------------------------------------------------------------------

@pytest.fixture()
async def engine_and_sessions():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from db.models import Base

    engine = create_async_engine(TEST_DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    try:
        yield engine, async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


@pytest.fixture()
def sessions(engine_and_sessions):
    return engine_and_sessions[1]


@pytest.fixture()
async def api(sessions):
    from api.mobile_auth import require_any_auth
    from db.database import get_db
    from main import app

    async def override():
        async with sessions() as session:
            yield session

    svc.invalidate_summary()
    app.dependency_overrides[get_db] = override
    app.dependency_overrides[require_any_auth] = lambda: None
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            yield ac
    finally:
        app.dependency_overrides.clear()
        svc.invalidate_summary()


async def _add(sessions, *rows):
    async with sessions() as db:
        for row in rows:
            db.add(row)
            await db.flush()
        await db.commit()


def _series(series_id, title):
    from db.models import Series

    return Series(id=series_id, title=title, raw_data={"title": title})


def _season_and_episodes(series_id, season, air_dates):
    """A season row and one episode per air date (numbered from 1)."""
    from db.models import Episode, Season

    season_id = f"{series_id}-season{season}"
    rows = [Season(id=season_id, series_id=series_id, series_title=series_id, season_number=season)]
    for number, air_date in enumerate(air_dates, start=1):
        rows.append(Episode(
            id=f"{season_id}-e{number}", series_id=series_id, season_id=season_id, series_title=series_id,
            season_number=season, episode_number=number, air_date=air_date,
        ))
    return rows


def _episode_file(series_id, season, episode, end=None, *, available=True, role="episode", n=None):
    from db.models import MediaFile

    name = f"{series_id}-s{season}e{episode}{'-' + str(end) if end else ''}{n or ''}"
    return MediaFile(
        id=name, file_path=f"/lib/TV Shows/{series_id}/{name}.mkv", file_name=f"{name}.mkv", location="library",
        series_id=series_id, role=role, season_number=season, episode_number=episode, episode_end_number=end,
        is_available=available, probed_at=T0, width=1920, height=1080,
    )


async def _missing(api):
    return (await api.get("/api/attention/items", params={"kind": "missing_episodes"})).json()


async def _count(api, kind):
    svc.invalidate_summary()
    return (await api.get("/api/attention/summary")).json()["counts"][kind]


async def _seed_shows(sessions):
    """never: files, no episodes. full: every aired episode. part: gaps, specials, unaired, a two-episode file."""
    rows = [_series("never", "Never Fetched"), _series("full", "Fully Owned"), _series("part", "Part Owned")]
    rows += [_episode_file("never", 1, 1)]
    rows += _season_and_episodes("full", 1, [AIRED, AIRED]) + [_episode_file("full", 1, 1), _episode_file("full", 1, 2)]
    rows += _season_and_episodes("part", 0, [AIRED])                       # a special, no file
    rows += _season_and_episodes("part", 1, [AIRED, AIRED, AIRED])          # E02-E03 in one file
    rows += _season_and_episodes("part", 2, [AIRED, AIRED, AIRED, FUTURE, None])
    rows += [_episode_file("part", 1, 1), _episode_file("part", 1, 2, 3), _episode_file("part", 2, 1)]
    await _add(sessions, *rows)


@integration
@pytest.mark.integration
async def test_missing_episodes_on_postgres(api, sessions):
    await _seed_shows(sessions)
    body = await _missing(api)
    assert body["total"] == 1
    [item] = body["items"]
    assert (item["id"], item["mediaTitle"], item["mediaType"]) == ("missing_episodes:title:part", "Part Owned", "series")
    assert item["title"] == "Missing 2 of 6 episodes"
    assert item["seasons"] == [{"seasonNumber": 2, "missing": 2, "aired": 3}]
    assert item["dismissible"] is True and item["fingerprint"] == "seasons:2"
    assert set(item) == set(svc.ITEM_KEYS)

    # The count is the list's length, and the kind is in the badge total.
    svc.invalidate_summary()
    summary = (await api.get("/api/attention/summary")).json()
    assert summary["counts"]["missing_episodes"] == body["total"] == 1
    assert "missing_episodes" not in svc.EXCLUDED_FROM_TOTAL
    # The title page's banner asks for the title's items.
    for_title = (await api.get("/api/attention/items", params={"mediaType": "series", "mediaId": "part"})).json()
    assert "missing_episodes:title:part" in {i["id"] for i in for_title["items"]}


@integration
@pytest.mark.integration
async def test_a_file_becoming_unavailable_creates_the_item(api, sessions):
    from services.library_inventory_service import LibraryInventoryService
    from sqlalchemy import select

    from db.models import Episode

    await _seed_shows(sessions)
    async with sessions() as db:
        await episode_sync.recompute_series_files(db, "full")
        await db.commit()
    assert [i["mediaId"] for i in (await _missing(api))["items"]] == ["part"]

    # The library check marks the file missing (the same write the scan does).
    marked = await LibraryInventoryService(sessions)._mark_missing(["full-s1e2"])
    assert marked == 1
    body = await _missing(api)
    full = next(i for i in body["items"] if i["mediaId"] == "full")
    assert full["title"] == "Missing 1 of 2 episodes"
    assert await _count(api, "missing_episodes") == body["total"] == 2
    # ... and the stored copy followed.
    async with sessions() as db:
        stored = (await db.execute(select(Episode).where(Episode.series_id == "full").order_by(Episode.episode_number))).scalars().all()
    assert [e.has_file for e in stored] == [True, False]


@integration
@pytest.mark.integration
async def test_dismissal_sticks_and_seasons_can_be_dismissed_one_by_one(api, sessions):
    from sqlalchemy import update

    from db.models import MediaFile

    await _seed_shows(sessions)
    # Not collecting season 2 of "part".
    resp = await api.post("/api/attention/dismiss", json={
        "kind": "missing_episodes", "subjectType": "title", "subjectId": "part", "seasons": [2]})
    assert resp.status_code == 200, resp.text
    assert resp.json()["fingerprint"] == "seasons:2"
    assert (await _missing(api))["total"] == 0
    assert await _count(api, "missing_episodes") == 0

    # More of season 2 goes missing: still dismissed.
    async with sessions() as db:
        await db.execute(update(MediaFile).where(MediaFile.id == "part-s2e1").values(is_available=False))
        await db.commit()
    assert (await _missing(api))["total"] == 0

    # Season 1 gets a gap: the item comes back, for season 1 only.
    async with sessions() as db:
        await db.execute(update(MediaFile).where(MediaFile.id == "part-s1e2-3").values(is_available=False))
        await db.commit()
    [item] = (await _missing(api))["items"]
    assert item["title"] == "Missing 2 of 3 episodes"
    assert item["seasons"] == [{"seasonNumber": 1, "missing": 2, "aired": 3}]
    assert await _count(api, "missing_episodes") == 1

    # Unknown seasons and seasons on other kinds are refused.
    bad = await api.post("/api/attention/dismiss", json={
        "kind": "missing_episodes", "subjectType": "title", "subjectId": "part", "seasons": [7]})
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "UNKNOWN_SEASON"

    # Dismissing the whole item keeps season 2 and adds season 1.
    resp = await api.post("/api/attention/dismiss", json={
        "kind": "missing_episodes", "subjectType": "title", "subjectId": "part", "days": None})
    assert resp.status_code == 200, resp.text
    assert resp.json()["fingerprint"] == "seasons:1,2"
    assert (await _missing(api))["total"] == 0

    # Filling a season back in never resurrects it.
    async with sessions() as db:
        await db.execute(update(MediaFile).where(MediaFile.id == "part-s1e2-3").values(is_available=True))
        await db.commit()
    assert (await _missing(api))["total"] == 0
    listed = (await api.get("/api/attention/dismissals")).json()["dismissals"]
    assert [d["itemId"] for d in listed] == ["missing_episodes:title:part"]


@integration
@pytest.mark.integration
async def test_summary_query_count_does_not_grow_with_series(api, engine_and_sessions):
    from sqlalchemy import event

    engine, sessions = engine_and_sessions
    statements = []

    def count(*_args, **_kwargs):
        statements.append(1)

    await _seed_shows(sessions)
    event.listen(engine.sync_engine, "before_cursor_execute", count)
    try:
        svc.invalidate_summary()
        await api.get("/api/attention/summary")
        few = len(statements)
        more = []
        for i in range(6):
            sid = f"extra{i}"
            more += [_series(sid, f"Extra {i}")] + _season_and_episodes(sid, 1, [AIRED, AIRED]) + [_episode_file(sid, 1, 1)]
        await _add(sessions, *more)
        statements.clear()
        svc.invalidate_summary()
        summary = (await api.get("/api/attention/summary")).json()
        many = len(statements)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", count)
    assert summary["counts"]["missing_episodes"] == 7
    assert many == few, (few, many)  # 13 on this data (no name-check scan stored)
    assert many <= 16, many


# -- upgrade candidates --------------------------------------------------------

def _movie(movie_id, title):
    from db.models import Movie

    return Movie(id=movie_id, title=title, release_date="2000", raw_data={"title": title})


def _movie_file(movie_id, *, width=720, height=480, role="main", disc_id=None, n="", probed=True):
    from db.models import MediaFile

    return MediaFile(
        id=f"{movie_id}-{role}{n}", file_path=f"/lib/Movies/{movie_id}/{role}{n}.mkv", file_name=f"{role}{n}.mkv",
        location="library", movie_id=movie_id, role=role, is_available=True, disc_id=disc_id,
        probed_at=T0 if probed else None, width=width if probed else None, height=height if probed else None,
    )


def _disc(disc_id, fmt, *, rip_intent="rip", content_role=None):
    from db.models import Disc

    return Disc(id=disc_id, title=f"Disc {disc_id}", format=fmt, rip_intent=rip_intent, content_role=content_role,
                raw_data={}, created_at=T0)


def _link(disc_id, media_type, media_id, season=None):
    from db.models import DiscMediaLink

    return DiscMediaLink(disc_id=disc_id, media_type=media_type, media_id=media_id, season_number=season)


async def _upgrades(api):
    return (await api.get("/api/attention/items", params={"kind": "upgrade_candidate"})).json()


@integration
@pytest.mark.integration
async def test_upgrade_candidates_on_postgres(api, sessions):
    rows = [
        # SD file + unripped Blu-ray: the one candidate.
        _movie("sd_bd", "SD and Blu-ray"), _disc("d1", "BLURAY"), _link("d1", "movie", "sd_bd"), _movie_file("sd_bd"),
        # SD file + a Blu-ray a file names (ripped).
        _movie("ripped", "Ripped"), _disc("d2", "Blu-ray"), _link("d2", "movie", "ripped"),
        _movie_file("ripped"), _movie_file("ripped", role="extra", disc_id="d2"),
        # HD file + Blu-ray.
        _movie("hd", "HD"), _disc("d3", "Blu-ray"), _link("d3", "movie", "hd"), _movie_file("hd", width=1920, height=1080),
        # A cropped HD rip is not SD.
        _movie("cropped", "Cropped"), _disc("d4", "Blu-ray"), _link("d4", "movie", "cropped"),
        _movie_file("cropped", width=1280, height=534),
        # SD file + DVD only.
        _movie("dvd", "DVD"), _disc("d5", "DVD"), _link("d5", "movie", "dvd"), _movie_file("dvd"),
        # SD file + a Blu-ray marked skip, and a bonus Blu-ray.
        _movie("skip", "Skipped"), _disc("d6", "Blu-ray", rip_intent="skip"), _link("d6", "movie", "skip"),
        _disc("d7", "Blu-ray", content_role="bonus"), _link("d7", "movie", "skip"), _movie_file("skip"),
        # SD main + a version not probed yet: cannot tell.
        _movie("unknown", "Unknown"), _disc("d8", "Blu-ray"), _link("d8", "movie", "unknown"),
        _movie_file("unknown"), _movie_file("unknown", role="version", probed=False),
        # A series: season 1 files SD, a 4K disc of season 1; season 2 files HD with a Blu-ray of season 2.
        _series("show", "Show"), _disc("d9", "UHD_BLURAY"), _link("d9", "series", "show", season=1),
        _disc("d10", "Blu-ray"), _link("d10", "series", "show", season=2),
    ]
    from db.models import MediaFile

    for season, (w, h) in ((1, (720, 576)), (2, (1920, 1080))):
        for ep in (1, 2):
            rows.append(MediaFile(
                id=f"show-{season}-{ep}", file_path=f"/lib/TV Shows/show/{season}-{ep}.mkv", file_name=f"{season}-{ep}.mkv",
                location="library", series_id="show", role="episode", season_number=season, episode_number=ep,
                is_available=True, probed_at=T0, width=w, height=h,
            ))
    await _add(sessions, *rows)

    body = await _upgrades(api)
    by_title = {i["mediaId"]: i for i in body["items"]}
    assert sorted(by_title) == ["sd_bd", "show"]
    movie = by_title["sd_bd"]
    assert movie["title"] == "You own this on Blu-ray, but the file is DVD quality"
    assert (movie["discId"], movie["current"], movie["subjectType"]) == ("d1", "480p", "title")
    assert movie["detail"].startswith("This disc is not ripped yet: Disc d1.")
    show = by_title["show"]
    assert show["title"] == "You own season 1 on 4K Blu-ray, but the files are DVD quality"
    assert show["discId"] == "d9" and "uhd" in show["reasons"]

    # Listed, counted, but not in the badge total.
    svc.invalidate_summary()
    summary = (await api.get("/api/attention/summary")).json()
    assert summary["counts"]["upgrade_candidate"] == body["total"] == 2
    assert "upgrade_candidate" in svc.EXCLUDED_FROM_TOTAL

    # Dismissible like the others, and it stays away.
    resp = await api.post("/api/attention/dismiss", json={
        "kind": "upgrade_candidate", "subjectType": "title", "subjectId": "sd_bd", "days": None})
    assert resp.status_code == 200, resp.text
    assert [i["mediaId"] for i in (await _upgrades(api))["items"]] == ["show"]
    assert await _count(api, "upgrade_candidate") == 1
    seasons_elsewhere = await api.post("/api/attention/dismiss", json={
        "kind": "upgrade_candidate", "subjectType": "title", "subjectId": "show", "seasons": [1]})
    assert seasons_elsewhere.status_code == 422


# -- stored flags --------------------------------------------------------------

@integration
@pytest.mark.integration
async def test_refresh_series_files_is_per_series_and_never_raises(sessions, monkeypatch):
    from sqlalchemy import select, update

    from db.models import Episode, MediaFile

    await _seed_shows(sessions)
    calls = []
    real = episode_sync.recompute_series_files

    async def recompute(db, series_id):
        calls.append(series_id)
        if series_id == "full":
            raise RuntimeError("boom")
        return await real(db, series_id)

    monkeypatch.setattr(episode_sync, "recompute_series_files", recompute)
    async with sessions() as db:
        await db.execute(update(MediaFile).where(MediaFile.id == "part-s2e1").values(is_available=False))
        # "never" has no episodes catalogued, None and duplicates are ignored, "full" fails.
        done = await episode_sync.refresh_series_files(db, ["part", "never", None, "full", "part"])
        await db.commit()
    assert done == 1
    assert sorted(calls) == ["full", "part"]
    async with sessions() as db:
        stored = (await db.execute(
            select(Episode.has_file).where(Episode.series_id == "part", Episode.season_number == 2, Episode.episode_number == 1)
        )).scalar_one()
        file_row = await db.get(MediaFile, "part-s2e1")
    assert stored is False and file_row.is_available is False  # the caller's own write still committed

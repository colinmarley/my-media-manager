"""The web's disc and tape edits are partial (?merge=true): fields only the
phone app sets survive, a field sent as null is cleared, and a record gone
in the meantime is a 404, never a new one."""

from unittest.mock import MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from db.models import Disc, DiscSet, Tape
from tests.fake_db import FakeSession


@pytest.fixture()
def wired():
    from api.mobile_auth import require_any_auth
    from db.database import get_db
    from main import app

    session = FakeSession([
        DiscSet(id="rel-1", title="Heat", packaging="loose", raw_data={}),
        Disc(id="d1", title="Heat", format="BLURAY", barcode="085391163121", disc_number=1, set_id="rel-1",
             rip_intent="rip", raw_data={
                 "title": "Heat", "format": "BLURAY", "barcode": "085391163121",
                 "disc_number": 1, "photos": ["front.jpg"], "ripQueuedAt": "2026-11-01T10:00:00Z",
             }),
        Tape(id="t1", title="Holiday", tape_type="vhs", brand="TDK",
             raw_data={"title": "Holiday", "tapeType": "vhs", "brand": "TDK", "photos": ["label.jpg"]}),
    ])

    async def override_db():
        yield session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[require_any_auth] = lambda: MagicMock()
    yield app, session
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_a_partial_disc_edit_keeps_phone_fields_and_clears_what_was_sent_as_null(wired):
    app, session = wired
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        resp = await ac.put("/api/catalog/discs/d1?merge=true", json={
            "title": "Heat (1995)", "barcode": None, "discNumber": None, "format": "UHD_BLURAY",
        })
    assert resp.status_code == 200, resp.text
    disc = session.all_of(Disc)[0]
    assert disc.title == "Heat (1995)" and disc.format == "UHD_BLURAY"
    assert disc.barcode is None
    # An older snake_case copy of the field does not bring the cleared value back.
    assert disc.disc_number is None and "disc_number" not in disc.raw_data
    assert disc.raw_data["photos"] == ["front.jpg"]
    assert disc.raw_data["ripQueuedAt"] == "2026-11-01T10:00:00Z"
    assert disc.set_id == "rel-1"


@pytest.mark.asyncio
async def test_a_partial_tape_edit_keeps_phone_fields(wired):
    app, session = wired
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        resp = await ac.put("/api/catalog/tapes/t1?merge=true", json={"title": "Holiday 1998", "brand": None})
    assert resp.status_code == 200, resp.text
    tape = session.all_of(Tape)[0]
    assert tape.title == "Holiday 1998" and tape.brand is None and tape.tape_type == "vhs"
    assert tape.raw_data["photos"] == ["label.jpg"]


@pytest.mark.asyncio
async def test_a_merge_into_a_deleted_record_is_a_plain_404(wired):
    app, session = wired
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        disc = await ac.put("/api/catalog/discs/gone?merge=true", json={"title": "X"})
        tape = await ac.put("/api/catalog/tapes/gone?merge=true", json={"title": "X"})
    assert disc.status_code == 404 and "no longer in the catalog" in disc.json()["detail"]
    assert tape.status_code == 404 and "no longer in the catalog" in tape.json()["detail"]
    assert {d.id for d in session.all_of(Disc)} == {"d1"} and {t.id for t in session.all_of(Tape)} == {"t1"}

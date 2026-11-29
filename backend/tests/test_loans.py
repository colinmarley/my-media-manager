"""
Loans: the `loans` table behind "lent to", the loan keys the disc and tape
routes still accept, and the loan routes.

The route tests run real SQL (one open loan per item is a partial unique
index), so they need Postgres: set INGRESS_TRIAGE_TEST_DATABASE_URL (a
throwaway ``postgres:16``). The helper tests run anywhere.
"""

import os
from datetime import date, timedelta

import pytest
from httpx import ASGITransport, AsyncClient

from services import loans as loan_service

TEST_DB_URL = os.environ.get("INGRESS_TRIAGE_TEST_DATABASE_URL")
integration = pytest.mark.skipif(not TEST_DB_URL, reason="INGRESS_TRIAGE_TEST_DATABASE_URL not set")
TODAY = loan_service.today().isoformat()


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def test_a_day_is_read_from_a_date_or_a_full_timestamp():
    assert loan_service.parse_day("2026-11-03") == date(2026, 11, 3)
    assert loan_service.parse_day("2026-11-03T18:45:10.000Z") == date(2026, 11, 3)
    assert loan_service.parse_day("") is None
    assert loan_service.parse_day(None) is None
    with pytest.raises(loan_service.LoanError):
        loan_service.parse_day("next week")


def test_loan_keys_are_lifted_out_of_a_body():
    body = {"title": "Heat", "loanedTo": "Sam", "loanedAt": "2026-11-03", "returnedAt": None}
    assert loan_service.take_loan_fields(body) == {"loanedTo": "Sam", "loanedAt": "2026-11-03", "returnedAt": None}
    assert body == {"title": "Heat"}


def test_a_body_that_does_not_mention_a_loan_leaves_it_alone():
    body = {"title": "Heat", "loanedAt": "2026-11-03"}
    assert loan_service.take_loan_fields(body) is None
    assert body == {"title": "Heat"}  # a stray date is still not stored


def test_a_borrower_name_is_trimmed_and_bounded():
    assert loan_service.clean_borrower("  Sam   Lee ") == "Sam Lee"
    assert loan_service.clean_borrower("   ") is None
    assert loan_service.clean_borrower(None) is None
    with pytest.raises(loan_service.LoanError):
        loan_service.clean_borrower("x" * 101)


# ---------------------------------------------------------------------------
# routes, on Postgres
# ---------------------------------------------------------------------------

@pytest.fixture()
async def client():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from api.mobile_auth import require_any_auth
    from db.database import get_db
    from db.models import Base
    from main import app

    engine = create_async_engine(TEST_DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def override():
        async with sessions() as session:
            yield session

    app.dependency_overrides[get_db] = override
    app.dependency_overrides[require_any_auth] = lambda: None
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            yield ac
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


async def _disc(client, **fields) -> dict:
    resp = await client.post("/api/catalog/discs", json={"title": "Heat", **fields})
    assert resp.status_code == 200, resp.text
    return resp.json()


@integration
@pytest.mark.integration
async def test_lending_through_the_disc_put_makes_a_loan_row_and_keeps_raw_data_clean(client):
    disc = await _disc(client)
    assert disc["loanedTo"] is None

    saved = (await client.put(
        f"/api/catalog/discs/{disc['id']}?merge=true",
        json={"loanedTo": " Sam ", "loanedAt": "2026-11-03T18:45:10.000Z"},
    )).json()
    assert (saved["loanedTo"], saved["loanedAt"], saved["returnedAt"]) == ("Sam", "2026-11-03", None)

    listed = {d["id"]: d for d in (await client.get("/api/catalog/discs")).json()}
    assert listed[disc["id"]]["loanedTo"] == "Sam"
    assert (await client.get(f"/api/catalog/discs/{disc['id']}")).json()["loanedAt"] == "2026-11-03"

    from sqlalchemy import text
    from db.database import get_db
    from main import app
    async for session in app.dependency_overrides[get_db]():
        raw = (await session.execute(text("SELECT raw_data FROM discs WHERE id = :id"), {"id": disc["id"]})).scalar()
    assert not {"loanedTo", "loanedAt", "returnedAt"} & set(raw)

    loans = (await client.get(f"/api/catalog/discs/{disc['id']}/loans")).json()
    assert [(l["borrower"], l["loanedOn"], l["returnedOn"]) for l in loans] == [("Sam", "2026-11-03", None)]


@integration
@pytest.mark.integration
async def test_an_edit_that_does_not_mention_the_loan_leaves_it_open(client):
    disc = await _disc(client, loanedTo="Sam", loanedAt="2026-11-03")
    assert disc["loanedTo"] == "Sam"

    # A full replace (the phone sends its whole cached record) and a merge.
    await client.put(f"/api/catalog/discs/{disc['id']}", json={"title": "Heat (1995)"})
    saved = (await client.put(f"/api/catalog/discs/{disc['id']}?merge=true", json={"storageId": "MED0001", "storageType": "Box"})).json()

    assert saved["title"] == "Heat (1995)"
    assert (saved["loanedTo"], saved["loanedAt"]) == ("Sam", "2026-11-03")


@integration
@pytest.mark.integration
async def test_the_phone_shape_for_returned_closes_the_loan_today(client):
    disc = await _disc(client, loanedTo="Sam", loanedAt="2026-11-03")

    saved = (await client.put(
        f"/api/catalog/discs/{disc['id']}", json={"title": "Heat", "loanedTo": None, "loanedAt": None},
    )).json()
    assert saved["loanedTo"] is None

    loans = (await client.get(f"/api/catalog/discs/{disc['id']}/loans")).json()
    assert [(l["borrower"], l["returnedOn"]) for l in loans] == [("Sam", TODAY)]
    assert (await client.get("/api/catalog/loans")).json() == []


@integration
@pytest.mark.integration
async def test_the_web_dialog_shape_closes_with_its_return_date_and_keeps_history(client):
    disc = await _disc(client, loanedTo="Sam", loanedAt="2026-11-03")
    url = f"/api/catalog/discs/{disc['id']}?merge=true"

    await client.put(url, json={"loanedTo": "Sam", "loanedAt": "2026-11-03", "returnedAt": "2026-11-10"})
    await client.put(url, json={"loanedTo": "Bo", "loanedAt": "2026-11-12", "returnedAt": None})
    # Lending to someone else while it is out closes the earlier loan.
    saved = (await client.put(url, json={"loanedTo": "Kim", "loanedAt": None, "returnedAt": None})).json()
    assert (saved["loanedTo"], saved["loanedAt"]) == ("Kim", TODAY)  # no date given: it left today

    loans = (await client.get(f"/api/catalog/discs/{disc['id']}/loans")).json()
    assert [(l["borrower"], l["returnedOn"]) for l in loans][0] == ("Kim", None)
    assert {(l["borrower"], l["returnedOn"]) for l in loans[1:]} == {("Bo", TODAY), ("Sam", "2026-11-10")}

    bad = await client.put(url, json={"loanedTo": "Kim", "loanedAt": "2026-11-12", "returnedAt": "2026-11-01"})
    assert bad.status_code == 422
    assert "before" in bad.json()["detail"]


@integration
@pytest.mark.integration
async def test_lend_and_return_routes(client):
    disc = await _disc(client)
    base = f"/api/catalog/discs/{disc['id']}/loans"

    assert (await client.post(f"{base}/return")).status_code == 409
    lent = await client.post(base, json={"borrower": "Sam"})
    assert lent.status_code == 200 and lent.json()["loanedOn"] == TODAY
    again = await client.post(base, json={"borrower": "Bo"})
    assert again.status_code == 409 and "Sam" in again.json()["detail"]

    out = (await client.get("/api/catalog/loans")).json()
    assert [(l["title"], l["itemType"], l["borrower"]) for l in out] == [("Heat", "disc", "Sam")]

    tomorrow = (loan_service.today() + timedelta(days=1)).isoformat()
    assert (await client.post(f"{base}/return", json={"returnedOn": tomorrow})).status_code == 422
    back = await client.post(f"{base}/return", json={})
    assert back.status_code == 200 and back.json()["returnedOn"] == TODAY

    assert (await client.get("/api/catalog/loans")).json() == []
    assert len((await client.get("/api/catalog/loans?status=all")).json()) == 1
    assert (await client.get("/api/catalog/discs/nope/loans")).status_code == 404
    assert (await client.post("/api/catalog/discs/nope/loans", json={"borrower": "Sam"})).status_code == 404


@integration
@pytest.mark.integration
async def test_tapes_lend_the_same_way_and_a_deleted_item_takes_its_loans(client):
    tape = (await client.post("/api/catalog/tapes", json={"title": "Home video", "loanedTo": "Ana"})).json()
    assert tape["loanedTo"] == "Ana"
    assert (await client.get(f"/api/catalog/tapes/{tape['id']}")).json()["loanedTo"] == "Ana"
    assert [t["loanedTo"] for t in (await client.get("/api/catalog/tapes")).json()] == ["Ana"]

    stats = (await client.get("/api/catalog/stats")).json()
    assert stats["lentOut"] == {
        "count": 1, "items": [{"id": tape["id"], "title": "Home video", "type": "tape", "borrower": "Ana"}],
    }

    assert (await client.delete(f"/api/catalog/tapes/{tape['id']}")).status_code == 200
    assert (await client.get("/api/catalog/loans?status=all")).json() == []

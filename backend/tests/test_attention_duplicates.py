"""The To-Do "Possible duplicates" kind (attention_service.build_possible_duplicate)."""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from db.models import AttentionDismissal, ComplianceFinding, ComplianceScan, Disc, DiscSet, MediaFile, Movie
from services import attention_service as svc
from tests.fake_db import FakeSession

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
ROOT = "/library"
HEAT = "Heat (1995) [imdbid-tt0113277]"


def disc(id_, title="Heat", fmt="BLURAY", created=T0, **fields):
    row = Disc(id=id_, title=title, format=fmt, raw_data={}, **fields)
    row.created_at = created
    return row


def lib_file(id_, rel, **fields):
    fields.setdefault("is_available", True)
    fields.setdefault("location", "library")
    fields.setdefault("probed_at", T0)
    row = MediaFile(id=id_, file_path=f"{ROOT}/{rel}", file_name=rel.rsplit("/", 1)[-1], relative_path=rel, **fields)
    row.created_at = T0
    return row


def heat():
    return Movie(id="m1", title="Heat", release_date="1995", imdb_id="tt0113277", raw_data={"title": "Heat"})


def inputs_for(discs=(), files=(), titles=(), **kw):
    inputs = svc.AttentionInputs(discs=list(discs), files=list(files), **kw)
    for kind, row in titles:
        inputs.titles[(kind, row.id)] = svc.title_info(kind, row)
    return inputs


def dismissal(item, **kw):
    return AttentionDismissal(
        kind=item["kind"], subject_type=item["subjectType"], subject_id=item["subjectId"],
        fingerprint=item["fingerprint"], dismissed_until=None, **kw,
    )


# ---------------------------------------------------------------------------
# Two main features
# ---------------------------------------------------------------------------

def test_two_main_features_name_the_files_and_the_title():
    f = lib_file("f1", f"Movies/{HEAT}/{HEAT}.mkv", role="main", movie_id="m1")
    finding = ComplianceFinding(
        id="x1", scan_id="s", issue_type="duplicate_main_feature", file_path=f.file_path, status="open",
        current_state={"primaryCandidate": "a.mkv", "secondaryCandidate": "b.mkv"}, created_at=T0,
    )
    inputs = inputs_for(files=[f], titles=[("movie", heat())], findings=[finding], fixable_findings={"x1"})
    [item] = svc.build_possible_duplicate(inputs)
    assert item["id"] == "possible_duplicate:finding:x1"
    assert item["title"] == "Two main features: Heat"
    assert "'a.mkv' and 'b.mkv'" in item["detail"] and "fix button" in item["detail"]
    assert item["reasons"] == ["duplicate_main_feature", "has_fix"]
    assert (item["mediaType"], item["mediaId"], item["severity"]) == ("movie", "m1", "high")
    assert item["fingerprint"] == f"duplicate_main_feature|{f.file_path}"
    # It is not listed a second time under needs_review.
    assert svc.build_needs_review(inputs) == []


def test_two_main_features_on_a_folder_find_the_title_from_its_files():
    f = lib_file("f1", f"Movies/{HEAT}/{HEAT}.mkv", role="main", movie_id="m1")
    finding = ComplianceFinding(
        id="x1", scan_id="s", issue_type="duplicate_main_feature", folder_path=f"{ROOT}/Movies/{HEAT}",
        status="open", current_state={},
    )
    [item] = svc.build_possible_duplicate(inputs_for(files=[f], titles=[("movie", heat())], findings=[finding]))
    assert item["mediaId"] == "m1" and item["reasons"] == ["duplicate_main_feature"]
    assert "Two similarly sized" in item["detail"]


def test_a_dismissed_main_feature_finding_stays_hidden_after_names_are_checked_again():
    path = f"{ROOT}/Movies/{HEAT}/{HEAT}.mkv"
    first = ComplianceFinding(id="x1", scan_id="s1", issue_type="duplicate_main_feature", file_path=path,
                              status="open", current_state={})
    [item] = svc.build_possible_duplicate(inputs_for(findings=[first]))
    rescanned = ComplianceFinding(id="x2", scan_id="s2", issue_type="duplicate_main_feature", file_path=path,
                                  status="open", current_state={})
    items = svc.build_possible_duplicate(inputs_for(findings=[rescanned]))
    assert svc.apply_dismissals(items, [dismissal(item)]) == []


# ---------------------------------------------------------------------------
# Discs entered twice
# ---------------------------------------------------------------------------

def test_same_barcode_on_two_discs():
    discs = [
        disc("b", barcode="085391163121", storage_type="Box", storage_id="MED0001"),
        disc("a", barcode="085391163121", created=T0 + timedelta(days=1)),
        disc("c", barcode="000000000017", title="Alien"),
    ]
    [item] = svc.build_possible_duplicate(inputs_for(discs))
    assert item["id"] == "possible_duplicate:disc:a+b"
    assert item["discIds"] == ["b", "a"] and item["discId"] == "b"  # oldest entry first
    assert item["title"] == "Heat is in the catalog twice"
    assert "barcode 085391163121" in item["detail"]
    assert "'Heat' (BLURAY, Box MED0001) and 'Heat' (BLURAY, no location)" in item["detail"]
    assert item["reasons"] == ["same_barcode"] and item["fingerprint"] == "barcode|085391163121"
    assert item["severity"] == "low" and item["dismissible"] is True
    assert item["createdAt"] == (T0 + timedelta(days=1)).isoformat()


def test_discs_of_one_box_are_not_duplicates():
    discs = [
        disc("d1", set_id="box", disc_number=1, barcode="085391163121"),
        disc("d2", set_id="box", disc_number=2, barcode="085391163121"),
        disc("d3", set_id="box", disc_number=2),
    ]
    assert svc.build_possible_duplicate(inputs_for(discs)) == []


def test_two_boxes_with_the_same_release_barcode_list_one_disc_each():
    discs = [
        disc("a1", set_id="r1", disc_number=1, title="Lord of the Rings"),
        disc("a2", set_id="r1", disc_number=2, title="Lord of the Rings Extras"),
        disc("b1", set_id="r2", disc_number=1, title="The Lord of the Rings"),
        disc("b2", set_id="r2", disc_number=2, title="The Lord of the Rings Extras"),
    ]
    inputs = inputs_for(discs, release_barcodes={"r1": "794043123456", "r2": "794043123456"})
    [item] = svc.build_possible_duplicate(inputs)
    assert item["discIds"] == ["a1", "b1"] and item["reasons"] == ["same_barcode"]
    assert "2 discs have the barcode 794043123456" in item["detail"]


def test_same_title_and_format():
    discs = [
        disc("a", title="Heat ", barcode="085391163121"),
        disc("b", title="heat", barcode="085391999999"),
        disc("c", title="Heat", fmt="DVD"),
        disc("d", title="Heat", disc_number=2),
        disc("u", title="Untitled"),
        disc("v", title="Untitled"),
    ]
    [item] = svc.build_possible_duplicate(inputs_for(discs))
    assert item["id"] == "possible_duplicate:disc:a+b" and item["reasons"] == ["same_title_format"]
    assert "same title and format (BLURAY)" in item["detail"]
    assert item["fingerprint"] == "title|heat|BLURAY|"


def test_a_pair_with_the_same_barcode_and_title_is_listed_once():
    discs = [disc("a", barcode="085391163121"), disc("b", barcode="085391163121")]
    items = svc.build_possible_duplicate(inputs_for(discs))
    assert [i["reasons"] for i in items] == [["same_barcode"]]


def test_three_copies():
    discs = [disc("a"), disc("b"), disc("c")]
    [item] = svc.build_possible_duplicate(inputs_for(discs))
    assert item["title"] == "Heat is in the catalog 3 times" and len(item["discIds"]) == 3


def test_disc_duplicates_link_to_their_title():
    discs = [disc("a"), disc("b")]
    discs[0].raw_data = {"mediaId": "m1"}
    inputs = inputs_for(discs, titles=[("movie", heat())])
    [item] = svc.build_possible_duplicate(inputs)
    assert (item["mediaType"], item["mediaId"], item["mediaTitle"]) == ("movie", "m1", "Heat")


def test_dismiss_until_it_changes_for_disc_duplicates():
    pair = [disc("a", barcode="085391163121"), disc("b", barcode="085391163121")]
    [item] = svc.build_possible_duplicate(inputs_for(pair))
    hidden = svc.apply_dismissals(svc.build_possible_duplicate(inputs_for(pair)), [dismissal(item)])
    assert hidden == []
    # A third copy is a new fact: the item comes back.
    trio = pair + [disc("c", barcode="085391163121")]
    back = svc.apply_dismissals(svc.build_possible_duplicate(inputs_for(trio)), [dismissal(item)])
    assert [i["subjectId"] for i in back] == ["a+b+c"]
    # A dismissal for 30 days expires.
    expired = dismissal(item)
    expired.dismissed_until = datetime.now(timezone.utc) - timedelta(days=1)
    assert len(svc.apply_dismissals(svc.build_possible_duplicate(inputs_for(pair)), [expired])) == 1


def test_counts_in_the_badge_total():
    summary = svc.summarize(svc.build_possible_duplicate(inputs_for([disc("a"), disc("b")])))
    assert summary["counts"][svc.POSSIBLE_DUPLICATE] == 1 and summary["total"] == 1


# ---------------------------------------------------------------------------
# Through the database and the API
# ---------------------------------------------------------------------------

def _library():
    return FakeSession([
        DiscSet(id="r1", title="Heat", barcode="085391163121", packaging="case", raw_data={}),
        DiscSet(id="r2", title="Heat", barcode="085391163121", packaging="case", raw_data={}),
        disc("a", set_id="r1"),
        disc("b", set_id="r2", fmt="DVD"),
        ComplianceScan(id="s1", library_path=f"{ROOT}/Movies", status="completed", started_at=T0),
    ])


@pytest.fixture()
def app():
    from main import app as fastapi_app
    svc.invalidate_summary()
    yield fastapi_app
    fastapi_app.dependency_overrides.clear()
    svc.invalidate_summary()


def _client(app, session):
    from db.database import get_db
    from api.mobile_auth import require_any_auth

    async def override_db():
        yield session

    async def override_auth():
        return MagicMock()

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[require_any_auth] = override_auth
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_load_inputs_reads_release_barcodes():
    items = await svc.collect_items(_library())
    [item] = [i for i in items if i["kind"] == svc.POSSIBLE_DUPLICATE]
    assert item["subjectId"] == "a+b" and item["reasons"] == ["same_barcode"]


async def test_dismiss_through_the_api(app):
    session = _library()
    async with _client(app, session) as ac:
        listed = (await ac.get("/api/attention/items", params={"kind": "possible_duplicate"})).json()
        [item] = listed["items"]
        assert item["discIds"] == ["a", "b"]
        resp = await ac.post("/api/attention/dismiss", json={
            "kind": "possible_duplicate", "subjectType": "disc", "subjectId": item["subjectId"], "days": None,
        })
        assert resp.status_code == 200, resp.text
        after = (await ac.get("/api/attention/items", params={"kind": "possible_duplicate"})).json()
        summary = (await ac.get("/api/attention/summary")).json()
    assert resp.json()["fingerprint"] == "barcode|085391163121"
    assert after["total"] == 0 and summary["counts"]["possible_duplicate"] == 0

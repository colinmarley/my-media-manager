"""
Tests for services/catalog_stats.py — the aggregation behind
`GET /api/catalog/stats` (issue #16, web stats page), at the builder level.

`tests/test_catalog_stats.py` covers the same figures through the endpoint
with mocked rows; this file drives `build_catalog_stats()` directly with the
real SQLAlchemy models (`Movie`, `Series`, `Disc`, `Tape`), because the
service reads the mirrored columns first and only falls back to `raw_data`:
a `MagicMock` answers every attribute, so it stays green if the service
reads a column that does not exist, mis-orders the two sources, or invents a
key in the payload. No database is needed — the service only reads
attributes.

Issue #16 acceptance criteria -> the tests here.  These are the aggregator
half of AC1 and the "no database" half of AC3; the endpoint-level map lives in
tests/test_catalog_stats.py.

  AC1 "counts by type"            -> test_counts_by_type_totals_and_recent_window,
                                    test_empty_catalog_has_no_buckets
  AC1 "recently added (last 30 days)"
                                  -> test_recent_window_is_inclusive_of_the_requested_days,
                                    test_lists_are_capped_but_the_count_stays_the_whole_total
  AC1 "by disc format"            -> test_disc_format_reads_the_column_then_raw_data_and_ignores_series_and_tapes,
                                    test_disc_format_labels_are_normalised_not_verbatim,
                                    test_unknown_or_missing_disc_format_buckets_as_unspecified
  AC1 "by decade of release"      -> test_decades_prefer_running_years_then_carry_undated,
                                    test_decades_read_the_mirrored_columns_before_raw_data,
                                    test_invalid_year_text_never_opens_a_decade_bucket,
                                    test_the_raw_data_year_fallback_holds_the_same_bounds
  AC1 "with/without a storage location"
                                  -> test_storage_locations_column_and_bare_counts_as_without
  AC1 "lent out"                  -> test_open_loans_are_lent_out_with_the_title_of_the_item,
                                    test_a_returned_loan_is_not_lent_out,
                                    test_a_loan_for_an_item_that_is_gone_is_skipped,
                                    test_loan_fields_left_in_raw_data_are_ignored
  AC3 "backend unit test ... (mocked DB)"
                                  -> every test in this file: the rows are real
                                     Movie/Series/Disc/Tape instances built in
                                     memory and never flushed, so no engine,
                                     session or connection is involved.
"""

from datetime import datetime, timedelta, timezone

import pytest

from datetime import date

from db.models import Disc, Loan, Movie, Series, Tape
from services.catalog_stats import RECENT_DAYS_DEFAULT, build_catalog_stats

NOW = datetime(2026, 2, 1, 12, 0, tzinfo=timezone.utc)


def _movie(*, id="m1", title="Alien", release_date=None, raw=None, created_at=NOW) -> Movie:
    row = Movie(
        id=id, title=title, release_date=release_date,
        raw_data=raw if raw is not None else {"title": title},
    )
    row.created_at = created_at
    return row


def _series(*, id="s1", title="Babylon 5", status=None, running_years=None, raw=None, created_at=NOW) -> Series:
    row = Series(
        id=id, title=title, status=status, running_years=running_years,
        raw_data=raw if raw is not None else {"title": title},
    )
    row.created_at = created_at
    return row


def _disc(
    *,
    id="d1",
    title="Alien Blu-ray",
    format=None,
    release_date=None,
    storage_id=None,
    storage_type=None,
    raw=None,
    created_at=NOW,
) -> Disc:
    row = Disc(
        id=id, title=title, format=format, release_date=release_date,
        storage_id=storage_id, storage_type=storage_type,
        raw_data=raw if raw is not None else {"title": title},
    )
    row.created_at = created_at
    return row


def _loan(item_type="disc", item_id="d1", borrower="Sam", returned_on=None) -> Loan:
    return Loan(id=f"l-{item_type}-{item_id}-{borrower}", item_type=item_type, item_id=item_id,
                borrower=borrower, loaned_on=date(2026, 1, 4), returned_on=returned_on)


def _tape(*, id="t1", title="Betamax tape", storage_id=None, storage_type=None, raw=None, created_at=NOW) -> Tape:
    row = Tape(
        id=id, title=title, storage_id=storage_id, storage_type=storage_type,
        raw_data=raw if raw is not None else {"title": title},
    )
    row.created_at = created_at
    return row


# --- counts, windows, lists -------------------------------------------------

def test_counts_by_type_totals_and_recent_window():
    stats = build_catalog_stats(
        movies=[
            _movie(id="m1", title="Alien", created_at=NOW),
            _movie(id="m2", title="Aliens", created_at=NOW - timedelta(days=2)),
            _movie(id="m3", title="Old film", created_at=NOW - timedelta(days=45)),
        ],
        series=[_series(id="s1", title="Babylon 5", created_at=NOW - timedelta(hours=1))],
        discs=[_disc(id="d1", title="Alien 4K", format="BLURAY", created_at=NOW - timedelta(days=3))],
        tapes=[],
        now=NOW,
    )

    assert stats["totalItems"] == 5
    assert stats["byType"] == {"movie": 3, "series": 1, "disc": 1, "tape": 0}
    assert stats["recentDays"] == RECENT_DAYS_DEFAULT
    # 45 days old, so `Old film` is outside the window; newest first.
    assert stats["recentlyAdded"] == {
        "days": RECENT_DAYS_DEFAULT,
        "count": 4,
        "items": [
            {"id": "m1", "title": "Alien", "type": "movie", "createdAt": NOW.isoformat()},
            {"id": "s1", "title": "Babylon 5", "type": "series", "createdAt": (NOW - timedelta(hours=1)).isoformat()},
            {"id": "m2", "title": "Aliens", "type": "movie", "createdAt": (NOW - timedelta(days=2)).isoformat()},
            {"id": "d1", "title": "Alien 4K", "type": "disc", "createdAt": (NOW - timedelta(days=3)).isoformat()},
        ],
    }


def test_recent_window_is_inclusive_of_the_requested_days():
    row = _movie(id="m1", created_at=NOW - timedelta(days=7))
    stats = build_catalog_stats(movies=[row], now=NOW, recent_days=7)

    assert stats["recentlyAdded"] == {
        "days": 7,
        "count": 1,
        "items": [{"id": "m1", "title": "Alien", "type": "movie", "createdAt": (NOW - timedelta(days=7)).isoformat()}],
    }


def test_lists_are_capped_but_the_count_stays_the_whole_total():
    """A UI has to be able to say "showing 12 of 23": `count` is never reduced
    to the size of the list the payload publishes, and no extra key is
    invented to carry the limit."""
    many = [_disc(id=f"d{n}", title=f"Alien {n}", created_at=NOW) for n in range(1, 24)]
    stats = build_catalog_stats(
        discs=many, open_loans=[_loan(item_id=disc.id) for disc in many], now=NOW,
    )

    assert stats["recentlyAdded"]["count"] == 23
    assert len(stats["recentlyAdded"]["items"]) == 12
    assert stats["lentOut"]["count"] == 23
    assert len(stats["lentOut"]["items"]) == 12
    assert stats["recentlyAdded"].keys() == {"days", "count", "items"}
    assert stats["lentOut"].keys() == {"count", "items"}


def test_empty_catalog_has_no_buckets():
    stats = build_catalog_stats(now=NOW)

    assert stats["totalItems"] == 0
    assert stats["byType"] == {"movie": 0, "series": 0, "disc": 0, "tape": 0}
    assert stats["byDiscFormat"] == []
    assert stats["byDecade"] == []
    assert stats["recentlyAdded"] == {"days": RECENT_DAYS_DEFAULT, "count": 0, "items": []}
    assert stats["storage"] == {"total": 0, "withLocation": 0, "withoutLocation": 0, "byType": []}
    assert stats["lentOut"] == {"count": 0, "items": []}


# --- disc format ------------------------------------------------------------

def test_disc_format_reads_the_column_then_raw_data_and_ignores_series_and_tapes():
    stats = build_catalog_stats(
        discs=[
            _disc(id="d1", title="a", format="BLURAY"),
            _disc(id="d2", title="b", raw={"format": "Blu-ray"}),      # column unset, raw_data only
            _disc(id="d3", title="c", format="DVD"),
        ],
        series=[
            _series(id="s1", status="Continuing"),
            _series(id="s2", status="Ended"),
            _series(id="s3", raw={"status": "Continuing"}),
            _series(id="s4"),
        ],
        tapes=[_tape(id="t1"), _tape(id="t2")],
        now=NOW,
    )

    assert stats["byDiscFormat"] == [{"label": "Blu-ray", "count": 2}, {"label": "DVD", "count": 1}]
    assert stats["totalItems"] == 3 + 4 + 2


def test_disc_format_labels_are_normalised_not_verbatim():
    """The web form writes its own enum values ("BLURAY", "UHD_BLURAY") while
    imported JSONB says "Blu-ray" or "Blu Ray"; verbatim strings opened four
    bars for one format."""
    stats = build_catalog_stats(
        discs=[
            _disc(id="d1", format="BLURAY"),
            _disc(id="d2", format=" Blu-ray "),
            _disc(id="d3", format="Blu Ray"),
            _disc(id="d4", raw={"format": "bluray"}),
            _disc(id="d5", format="UHD_BLURAY"),
            _disc(id="d6", format="4K UHD Blu-ray"),
            _disc(id="d7", format=" dvd "),
            _disc(id="d8", format="LASERDISC"),
            _disc(id="d9", format="SACD  Stereo"),
        ],
        now=NOW,
    )

    assert {item["label"]: item["count"] for item in stats["byDiscFormat"]} == {
        "Blu-ray": 4,
        "4K UHD Blu-ray": 2,
        "DVD": 1,
        "LaserDisc": 1,
        "SACD Stereo": 1,      # unknown wording is kept, only whitespace collapsed
    }


def test_unknown_or_missing_disc_format_buckets_as_unspecified():
    stats = build_catalog_stats(
        discs=[_disc(id="d1"), _disc(id="d2", format="   "), _disc(id="d3", raw={"format": ""})],
        now=NOW,
    )

    assert stats["byDiscFormat"] == [{"label": "Unspecified", "count": 3}]


# --- release years ----------------------------------------------------------

def test_decades_prefer_running_years_then_carry_undated():
    stats = build_catalog_stats(
        movies=[
            _movie(id="m1", release_date="1979-05-25"),
            _movie(id="m2", release_date="1979"),
            _movie(id="m3", release_date="1982"),
            _movie(id="m4"),
            _movie(id="m5", release_date="not a date"),
        ],
        discs=[_disc(id="d1", release_date="2010-06-15T00:00:00.000Z")],
        series=[
            _series(id="s1", running_years="1993–1998"),
            _series(id="s2", running_years=1993),
            _series(id="s3", raw={"runningYears": [2002, 2008]}),
        ],
        now=NOW,
    )

    assert stats["byDecade"] == [
        {"label": "1970s", "startYear": 1970, "count": 2},
        {"label": "1980s", "startYear": 1980, "count": 1},
        {"label": "1990s", "startYear": 1990, "count": 2},
        {"label": "2000s", "startYear": 2000, "count": 1},
        {"label": "2010s", "startYear": 2010, "count": 1},
    ]
    assert stats["undated"] == 2


def test_decades_read_the_mirrored_columns_before_raw_data():
    """`release_date`/`running_years`/`format` are what the list and search
    endpoints filter on, so they win when the JSONB copy disagrees."""
    stats = build_catalog_stats(
        movies=[_movie(id="m1", release_date="1979-05-25", raw={"releaseDate": "2003-01-01"})],
        series=[_series(id="s1", running_years="1993–1998", raw={"runningYears": [1970]})],
        discs=[_disc(id="d1", format="BLURAY", release_date="2010-06-15", raw={"format": "VHS", "releaseDate": "1980"})],
        now=NOW,
    )

    assert stats["byDecade"] == [
        {"label": "1970s", "startYear": 1970, "count": 1},
        {"label": "1990s", "startYear": 1990, "count": 1},
        {"label": "2010s", "startYear": 2010, "count": 1},
    ]
    assert stats["byDiscFormat"] == [{"label": "Blu-ray", "count": 1}]


def test_invalid_year_text_never_opens_a_decade_bucket():
    """A loose four-digit *search* turned inventory codes and DD/MM dates into
    decades: "SP-1234" opened a "1230s" bar and stopped that record from being
    counted as undated."""
    stats = build_catalog_stats(
        movies=[
            _movie(id="m1", release_date="SP-1234"),
            _movie(id="m2", release_date="12/03/2026"),
            _movie(id="m3", release_date="Disk 1979"),
            _movie(id="m4", release_date="1262304000"),
            _movie(id="m5", release_date="19, 79"),
            _movie(id="m6", release_date="2030s"),
            _movie(id="m7", release_date="1889"),
        ],
        discs=[_disc(id="d1", release_date="2035-01-01")],
        now=NOW,
    )

    assert stats["byDecade"] == []
    assert stats["undated"] == 8


def test_the_raw_data_year_fallback_holds_the_same_bounds():
    """Free text in the JSONB document is scanned for a year rather than
    matched against it — "Berserk 1997" and "1979–1983" both count — but the
    plausibility bounds still apply, so an inventory code stays undated."""
    stats = build_catalog_stats(
        movies=[_movie(id="m1", raw={"releaseDate": "SP-1234"}), _movie(id="m2", raw={"year": "1262304000"})],
        series=[_series(id="s1", raw={"runningYears": "Berserk 1997"})],
        now=NOW,
    )

    assert stats["byDecade"] == [{"label": "1990s", "startYear": 1990, "count": 1}]
    assert stats["undated"] == 2


# --- storage locations ------------------------------------------------------

def test_storage_locations_column_and_bare_counts_as_without():
    stats = build_catalog_stats(
        discs=[
            _disc(id="d1", storage_type="Box", storage_id="box-1"),
            _disc(id="d2", raw={"storageType": "Binder", "storageId": "b-1"}),   # raw_data only
            _disc(id="d3", storage_type="Box"),                                  # no storage_id
            _disc(id="d4", storage_type="Box", storage_id="box-2"),
        ],
        tapes=[_tape(id="t1", storage_type="Cabinet", storage_id="c-1")],
        now=NOW,
    )

    assert stats["storage"] == {
        "total": 5,
        "withLocation": 4,
        "withoutLocation": 1,
        # most-used first, ties alphabetically
        "byType": [{"label": "Box", "count": 2}, {"label": "Binder", "count": 1}, {"label": "Cabinet", "count": 1}],
    }


# --- lent out ---------------------------------------------------------------
# A disc or tape is out while it has an open row in `loans`; the endpoint hands
# those rows to the builder.

def test_open_loans_are_lent_out_with_the_title_of_the_item():
    stats = build_catalog_stats(
        discs=[_disc(id="d1", title="Zardoz"), _disc(id="d2", title="At home")],
        tapes=[_tape(id="t1", title="Alien VHS")],
        open_loans=[_loan("disc", "d1", "Sam"), _loan("tape", "t1", "Bo")],
        now=NOW,
    )

    assert stats["lentOut"] == {
        "count": 2,
        "items": [
            {"id": "t1", "title": "Alien VHS", "type": "tape", "borrower": "Bo"},
            {"id": "d1", "title": "Zardoz", "type": "disc", "borrower": "Sam"},
        ],
    }


def test_a_returned_loan_is_not_lent_out():
    stats = build_catalog_stats(
        discs=[_disc(id="d1")], open_loans=[_loan("disc", "d1", "Sam", returned_on=date(2026, 1, 20))], now=NOW,
    )

    assert stats["lentOut"] == {"count": 0, "items": []}


def test_a_loan_for_an_item_that_is_gone_is_skipped():
    """The same id on the other kind of item is a different thing."""
    stats = build_catalog_stats(
        discs=[_disc(id="d1")], open_loans=[_loan("disc", "deleted"), _loan("tape", "d1")], now=NOW,
    )

    assert stats["lentOut"] == {"count": 0, "items": []}


@pytest.mark.parametrize("raw", [
    {"loanedTo": "Sam"},
    {"loans": [{"loanedTo": "Sam"}]},
    {"onLoan": True},
])
def test_loan_fields_left_in_raw_data_are_ignored(raw):
    """Loans used to be guessed out of raw_data; only the table counts now."""
    stats = build_catalog_stats(
        movies=[_movie(raw=raw)], series=[_series(raw=raw)], discs=[_disc(raw=raw)], tapes=[_tape(raw=raw)], now=NOW,
    )

    assert stats["lentOut"] == {"count": 0, "items": []}

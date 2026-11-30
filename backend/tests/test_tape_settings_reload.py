"""Tape ingest settings saved from the screen are what the service uses after a restart (D9).

The Postgres test runs when INGRESS_TRIAGE_TEST_DATABASE_URL is set.
"""

import json
import os

import pytest

from api import tape_settings
from config.settings import settings

TEST_DB_URL = os.environ.get("INGRESS_TRIAGE_TEST_DATABASE_URL")
integration = pytest.mark.skipif(not TEST_DB_URL, reason="INGRESS_TRIAGE_TEST_DATABASE_URL not set")
FIELDS = ("tape_ingest_ingress_folder", "tape_ingest_default_destination",
          "tape_ingest_ffmpeg_crf", "tape_ingest_ffmpeg_preset")


@pytest.fixture()
def env_defaults(monkeypatch):
    """The env defaults a fresh process starts with."""
    monkeypatch.setattr(settings, "tape_ingest_ingress_folder", "/env/tapes")
    monkeypatch.setattr(settings, "tape_ingest_default_destination", "/env/library")
    monkeypatch.setattr(settings, "tape_ingest_ffmpeg_crf", 20)
    monkeypatch.setattr(settings, "tape_ingest_ffmpeg_preset", "medium")


def test_saved_values_replace_the_env_defaults(env_defaults):
    applied = tape_settings._apply({"ingress_folder": "/saved/tapes", "destination_base": "/saved/library",
                                    "ffmpeg_crf": 18, "ffmpeg_preset": "slow"})

    assert applied["ffmpeg_crf"] == 18
    assert (settings.tape_ingest_ingress_folder, settings.tape_ingest_default_destination,
            settings.tape_ingest_ffmpeg_crf, settings.tape_ingest_ffmpeg_preset) == (
        "/saved/tapes", "/saved/library", 18, "slow")


def test_keys_never_saved_keep_the_env_default_and_junk_is_ignored(env_defaults):
    tape_settings._apply({"ffmpeg_crf": "not a number", "ffmpeg_preset": "warp-speed", "destination_base": "/x"})

    assert settings.tape_ingest_ingress_folder == "/env/tapes"
    assert settings.tape_ingest_ffmpeg_crf == 20
    assert settings.tape_ingest_ffmpeg_preset == "medium"
    assert settings.tape_ingest_default_destination == "/x"


def test_lifespan_loads_the_saved_tape_settings():
    import inspect

    import main

    assert main.apply_saved_tape_settings is tape_settings.apply_saved_tape_settings
    assert "apply_saved_tape_settings(tape_db)" in inspect.getsource(main.lifespan)


@integration
@pytest.mark.integration
async def test_values_saved_before_a_restart_are_used_after_it(env_defaults):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from db.models import AppConfig, Base

    engine = create_async_engine(TEST_DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as session:  # what PATCH /api/settings/tape-ingest stored
            await tape_settings._save(session, {"ingress_folder": "/saved/tapes", "destination_base": "/saved/lib",
                                                "ffmpeg_crf": 23, "ffmpeg_preset": "fast"})
        async with sessions() as session:
            shown = await tape_settings.get_tape_ingest_settings(db=session)
        async with sessions() as session:  # the next start
            await tape_settings.apply_saved_tape_settings(session)
        async with sessions() as session:
            stored = json.loads((await session.get(AppConfig, "tape_ingest_settings")).value)
    finally:
        await engine.dispose()

    used = {field: getattr(settings, field) for field in FIELDS}
    assert used == {
        "tape_ingest_ingress_folder": shown.ingress_folder,
        "tape_ingest_default_destination": shown.destination_base,
        "tape_ingest_ffmpeg_crf": shown.ffmpeg_crf,
        "tape_ingest_ffmpeg_preset": shown.ffmpeg_preset,
    }
    assert stored["ffmpeg_crf"] == 23

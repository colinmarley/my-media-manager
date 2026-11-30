"""
Tape Ingest Settings API
========================
GET  /api/settings/tape-ingest   — return current settings (DB overrides merged with defaults)
PATCH /api/settings/tape-ingest  — persist overrides to the app_config table
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional

from api.auth import require_session
from db.database import get_db
from db.models import AppConfig
from config.settings import settings
from utils.logging import logger

router = APIRouter(prefix="/api/settings", tags=["Settings"])

FFMPEG_PRESETS = [
    "ultrafast", "superfast", "veryfast", "faster",
    "fast", "medium", "slow", "slower", "veryslow",
]

_CFG_KEY = "tape_ingest_settings"


class TapeIngestSettings(BaseModel):
    ingress_folder: str = Field(default="", description="Default source folder shown on scan step")
    destination_base: str = Field(default="", description="Default NAS destination base path")
    ffmpeg_crf: int = Field(default=20, ge=0, le=51)
    ffmpeg_preset: str = Field(default="medium")


async def _load(db: AsyncSession) -> dict:
    result = await db.execute(select(AppConfig).where(AppConfig.key == _CFG_KEY))
    row = result.scalar_one_or_none()
    if row:
        import json
        try:
            return json.loads(row.value)
        except Exception:
            logger.warning("Failed to parse stored tape ingest settings", exc_info=True)
    return {}


async def _save(db: AsyncSession, data: dict) -> None:
    import json
    result = await db.execute(select(AppConfig).where(AppConfig.key == _CFG_KEY))
    row = result.scalar_one_or_none()
    serialized = json.dumps(data)
    if row:
        row.value = serialized
    else:
        db.add(AppConfig(key=_CFG_KEY, value=serialized))
    await db.commit()


# Stored key -> the settings attribute the tape service reads.
_SETTINGS_FIELDS = {
    "ingress_folder": "tape_ingest_ingress_folder",
    "destination_base": "tape_ingest_default_destination",
    "ffmpeg_crf": "tape_ingest_ffmpeg_crf",
    "ffmpeg_preset": "tape_ingest_ffmpeg_preset",
}


def _apply(overrides: dict) -> dict:
    """Put the saved values on ``settings``, where the tape service reads them. Returns what was applied."""
    applied = {}
    for key, attribute in _SETTINGS_FIELDS.items():
        if key not in overrides:
            continue
        value = overrides[key]
        if key == "ffmpeg_crf":
            try:
                value = int(value)
            except (TypeError, ValueError):
                logger.warning("Ignoring a stored tape ingest CRF that is not a number", value=str(value))
                continue
        elif key == "ffmpeg_preset" and value not in FFMPEG_PRESETS:
            logger.warning("Ignoring an unknown stored ffmpeg preset", value=str(value))
            continue
        setattr(settings, attribute, value)
        applied[key] = value
    return applied


async def apply_saved_tape_settings(db: AsyncSession) -> dict:
    """At startup: load the values saved from the screen, so the service uses what the screen shows."""
    return _apply(await _load(db))


@router.get("/tape-ingest", response_model=TapeIngestSettings)
async def get_tape_ingest_settings(db: AsyncSession = Depends(get_db)):
    """Return tape ingest settings, merging DB overrides with configured defaults."""
    overrides = await _load(db)
    return TapeIngestSettings(
        ingress_folder=overrides.get("ingress_folder", settings.tape_ingest_ingress_folder),
        destination_base=overrides.get("destination_base", settings.tape_ingest_default_destination),
        ffmpeg_crf=overrides.get("ffmpeg_crf", settings.tape_ingest_ffmpeg_crf),
        ffmpeg_preset=overrides.get("ffmpeg_preset", settings.tape_ingest_ffmpeg_preset),
    )


@router.patch("/tape-ingest", response_model=TapeIngestSettings)
async def patch_tape_ingest_settings(
    patch: TapeIngestSettings,
    db: AsyncSession = Depends(get_db),
):
    """Persist tape ingest setting overrides."""
    if patch.ffmpeg_preset not in FFMPEG_PRESETS:
        raise HTTPException(
            status_code=422,
            detail=f"ffmpeg_preset must be one of: {FFMPEG_PRESETS}",
        )
    await _save(db, patch.model_dump())

    # The running service uses them from now on; apply_saved_tape_settings does the same at startup.
    _apply(patch.model_dump())

    return patch

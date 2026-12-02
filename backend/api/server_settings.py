"""
Settings > Server: server settings that used to be environment-only. Signed in.

  GET   /api/settings/server   {settings: [...], readOnly: [...], secrets: [...]}
  PATCH /api/settings/server   {values: {key: value | null}}: validates all, saves, applies;
                               null resets that setting to the server default. Answers as GET.

settings[]:  {key, label, group, description, type: int|bool, unit, min, max, zeroAllowed,
              zeroMeans, value, default, source: default|saved, envVar, applies,
              restartNeeded, note}
readOnly[]:  {key, label, value, note}  where the server sends requests (shown, never changed here)
secrets[]:   {key, label, set, onStatusTab}  set / not set only: no route returns a key, the
             passphrase, the database URL or a service token.

What is changeable and when each change is used: services/server_settings.py.
"""

from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.mobile_auth import require_any_auth
from config.settings import settings
from db.database import get_db
from db.models import AppConfig
from services import server_settings
from services.job_status import redact

router = APIRouter(prefix="/api/settings", tags=["Settings"], dependencies=[Depends(require_any_auth)])


class ServerSettingsPatch(BaseModel):
    values: Dict[str, Any]


def _setting_rows() -> List[Dict[str, Any]]:
    saved = server_settings.saved()
    rows = []
    for spec in server_settings.SERVER_SETTINGS:
        rows.append({
            "key": spec.key,
            "label": spec.label,
            "group": spec.group,
            "description": spec.description,
            "type": spec.kind,
            "unit": spec.unit,
            "min": spec.minimum,
            "max": spec.maximum,
            "zeroAllowed": spec.zero_allowed,
            "zeroMeans": spec.zero_means,
            "value": server_settings.current(spec.key),
            "default": server_settings.server_default(spec.key),
            "source": "saved" if spec.key in saved else "default",
            "envVar": server_settings.env_var(spec.key),
            "applies": spec.applies,
            "restartNeeded": server_settings.restart_needed(spec.key),
            "note": server_settings.unavailable_note(spec.key),
        })
    return rows


def _address(value: str) -> str:
    """An address as set, with any user name or password in it blanked out."""
    return redact((value or "").strip()) or ""


def _read_only_rows() -> List[Dict[str, Any]]:
    note = "Set on the server"
    return [
        {"key": "disc_ripper_url", "label": "Disc ripper address", "value": _address(settings.disc_ripper_url), "note": note},
        {"key": "localai_url", "label": "Vision model address", "value": _address(settings.localai_url), "note": note},
        {"key": "jellyfin_url", "label": "Jellyfin address", "value": _address(settings.jellyfin_url), "note": note},
        {"key": "jellyfin_public_url", "label": "Jellyfin address for browsers",
         "value": _address(settings.jellyfin_public_url), "note": note},
    ]


async def _secret_rows(db: AsyncSession) -> List[Dict[str, Any]]:
    passphrase = (await db.execute(select(AppConfig).where(AppConfig.key == "password_hash"))).scalar_one_or_none()
    return [
        {"key": "omdb_api_key", "label": "OMDb key", "set": bool(settings.omdb_api_key), "onStatusTab": True},
        {"key": "tmdb_api_key", "label": "TMDB key", "set": bool(settings.tmdb_api_key), "onStatusTab": True},
        {"key": "passphrase", "label": "Passphrase", "set": passphrase is not None, "onStatusTab": False},
        {"key": "database_url", "label": "Database address", "set": bool(settings.database_url), "onStatusTab": False},
        {"key": "ripper_service_token", "label": "Disc ripper service token",
         "set": bool(settings.ripper_service_token), "onStatusTab": False},
        {"key": "localai_api_key", "label": "Vision model key", "set": bool(settings.localai_api_key), "onStatusTab": False},
        {"key": "ingest_ai_api_key", "label": "Decision model key", "set": bool(settings.ingest_ai_api_key), "onStatusTab": False},
        {"key": "jellyfin_api_key", "label": "Jellyfin key", "set": bool(settings.jellyfin_api_key), "onStatusTab": False},
    ]


async def _report(db: AsyncSession) -> Dict[str, Any]:
    return {"settings": _setting_rows(), "readOnly": _read_only_rows(), "secrets": await _secret_rows(db)}


@router.get("/server")
async def get_server_settings(db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    return await _report(db)


@router.patch("/server")
async def patch_server_settings(body: ServerSettingsPatch, db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    if not body.values:
        raise HTTPException(status_code=422, detail="Nothing to change.")
    try:
        await server_settings.save(db, body.values)
    except server_settings.InvalidSetting as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return await _report(db)

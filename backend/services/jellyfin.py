"""
Links from a catalog title to the same title in Jellyfin.

Settings (config/settings.py, all optional):
  JELLYFIN_URL         where this backend reaches Jellyfin's API
  JELLYFIN_PUBLIC_URL  what a browser on the LAN opens; empty means JELLYFIN_URL
  JELLYFIN_API_KEY     lets the backend look a title up (Jellyfin > Dashboard > API Keys)

The catalog stores no Jellyfin item id, so a title is looked up on demand:
``GET <JELLYFIN_URL>/Items`` searched by title, then matched by the IMDb, TMDB
or TVDB id Jellyfin's ProviderIds carry, else by title and year when exactly one
item has both. No key, no match or an unreachable server: the link falls back to
Jellyfin's search page for the title.

Nothing here returns the key, and a public URL is given without any user name,
password, query string or fragment.
"""

from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import quote, urlsplit, urlunsplit

import httpx

from config.settings import settings
from services.job_status import error_text
from utils.logging import logger

LOOKUP_TIMEOUT_SECONDS = 5.0
SEARCH_LIMIT = 25
_ITEM_TYPES = {"movie": "Movie", "series": "Series"}


def _clean_base(value: str | None) -> Optional[str]:
    """``scheme://host[:port][/path]`` of a URL, without credentials, query or a trailing
    slash; None when it is blank or not an http(s) URL."""
    text = (value or "").strip()
    if not text:
        return None
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    host = parts.hostname
    if ":" in host:  # IPv6 literal
        host = f"[{host}]"
    netloc = f"{host}:{parts.port}" if parts.port else host
    return urlunsplit((parts.scheme, netloc, parts.path.rstrip("/"), "", ""))


def public_url() -> Optional[str]:
    """The Jellyfin web address a browser on the LAN opens, or None when Jellyfin is not set up."""
    return _clean_base(settings.jellyfin_public_url) or _clean_base(settings.jellyfin_url)


def api_url() -> Optional[str]:
    """Where this backend calls Jellyfin's API: JELLYFIN_URL, else the public address."""
    return _clean_base(settings.jellyfin_url) or _clean_base(settings.jellyfin_public_url)


def details_url(base: str, item_id: str) -> str:
    return f"{base}/web/#/details?id={quote(item_id, safe='')}"


def search_url(base: str, title: str) -> str:
    return f"{base}/web/#/search.html?query={quote(title or '', safe='')}"


def _norm_title(text: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


def _year(value: Any) -> Optional[int]:
    match = re.search(r"\b(\d{4})\b", str(value or ""))
    return int(match.group(1)) if match else None


def _title_year(media_type: str, row: Any) -> Optional[int]:
    if media_type == "movie":
        return _year(getattr(row, "release_date", None)) or _year((row.raw_data or {}).get("releaseDate"))
    years = getattr(row, "running_years", None) or []
    return _year(years[0]) if years else _year((row.raw_data or {}).get("year"))


def _provider_ids(media_type: str, row: Any) -> dict[str, str]:
    """The catalog's provider ids, keyed the way Jellyfin's ProviderIds are (lower-cased)."""
    ids = {"imdb": getattr(row, "imdb_id", None), "tmdb": getattr(row, "tmdb_id", None)}
    if media_type == "series":
        ids["tvdb"] = getattr(row, "tvdb_id", None)
    return {key: str(value).strip().lower() for key, value in ids.items() if value and str(value).strip()}


def pick_item(media_type: str, row: Any, items: list[dict]) -> Optional[str]:
    """The Jellyfin item id for ``row`` among ``items`` (Jellyfin's /Items ``Items`` list)."""
    wanted = _provider_ids(media_type, row)
    for item in items:
        have = {str(k).lower(): str(v).strip().lower() for k, v in (item.get("ProviderIds") or {}).items() if v}
        if any(have.get(key) == value for key, value in wanted.items()):
            return item.get("Id")
    title, year = _norm_title(row.title), _title_year(media_type, row)
    same = [
        item for item in items
        if _norm_title(item.get("Name")) == title and (year is None or item.get("ProductionYear") == year)
    ]
    return same[0].get("Id") if len(same) == 1 else None


async def find_item_id(media_type: str, row: Any, client: httpx.AsyncClient | None = None) -> Optional[str]:
    """Look ``row`` (a Movie or Series) up in Jellyfin. None without a key, on no match or on any error."""
    base, key = api_url(), (settings.jellyfin_api_key or "").strip()
    if not base or not key or not (row.title or "").strip():
        return None
    params = {
        "Recursive": "true",
        "IncludeItemTypes": _ITEM_TYPES[media_type],
        "SearchTerm": row.title,
        "Fields": "ProviderIds,ProductionYear",
        "Limit": str(SEARCH_LIMIT),
    }
    headers = {"Authorization": f'MediaBrowser Token="{key}"', "Accept": "application/json"}
    owns_client = client is None
    client = client or httpx.AsyncClient(timeout=LOOKUP_TIMEOUT_SECONDS)
    try:
        resp = await client.get(f"{base}/Items", params=params, headers=headers)
        resp.raise_for_status()
        items = (resp.json() or {}).get("Items") or []
        return pick_item(media_type, row, items)
    except Exception as exc:  # noqa: BLE001 - a lookup failure only drops the deep link
        logger.warning("Jellyfin lookup failed", media_type=media_type, title_id=row.id, error=error_text(exc))
        return None
    finally:
        if owns_client:
            await client.aclose()


async def link_for_title(media_type: str, row: Any, client: httpx.AsyncClient | None = None) -> dict:
    """``{itemId, url}`` for the phone's "Watch in Jellyfin" button.

    Jellyfin not set up: both null. Found: the item's details page. Otherwise
    (no key, no match, server down): itemId null and Jellyfin's search page for the title.
    """
    base = public_url()
    if not base:
        return {"itemId": None, "url": None}
    item_id = await find_item_id(media_type, row, client)
    if item_id:
        return {"itemId": item_id, "url": details_url(base, item_id)}
    return {"itemId": None, "url": search_url(base, row.title)}

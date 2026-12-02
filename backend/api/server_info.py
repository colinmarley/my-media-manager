"""
What a signed-in client needs to know about this server's companions. Signed in.

  GET /api/server-info   {jellyfinUrl: string | null}

jellyfinUrl: the Jellyfin web address a browser on the LAN opens (JELLYFIN_PUBLIC_URL,
else JELLYFIN_URL), without a trailing slash or any credentials; null when neither is
set. A title's page there is ``<jellyfinUrl>/web/#/details?id=<itemId>``; the item id
comes from GET /api/catalog/{movies|series}/{id}/jellyfin. No key or token is returned.
"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends

from api.mobile_auth import require_any_auth
from services import jellyfin

router = APIRouter(prefix="/api", tags=["Server info"], dependencies=[Depends(require_any_auth)])


@router.get("/server-info")
async def get_server_info() -> Dict[str, Any]:
    return {"jellyfinUrl": jellyfin.public_url()}

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets
import uuid

import bcrypt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete

from config.settings import settings
from db.database import get_db
from db.models import AppConfig, MobileToken, Session as DBSession
from services.login_throttle import LoginThrottle, client_address, parse_networks

router = APIRouter(prefix="/auth", tags=["auth"])

SESSION_COOKIE = "session_id"

_login_throttle = LoginThrottle(
    max_failures=settings.auth_login_max_failures,
    window_seconds=settings.auth_login_window_seconds,
    lockout_seconds=settings.auth_login_lockout_seconds,
    global_max_failures=settings.auth_login_global_max_failures,
)
_trusted_proxies = parse_networks(settings.auth_trusted_proxies)


def get_login_throttle() -> LoginThrottle:
    """The process-wide sign-in throttle (a dependency so tests can swap it)."""
    return _login_throttle


class LoginRequest(BaseModel):
    password: str


class ChangePasswordRequest(BaseModel):
    currentPassword: str
    newPassword: str


async def _get_password_hash(db: AsyncSession) -> str | None:
    result = await db.execute(select(AppConfig).where(AppConfig.key == "password_hash"))
    row = result.scalar_one_or_none()
    return row.value if row else None


async def _upsert_password_hash(db: AsyncSession, hashed: str) -> None:
    result = await db.execute(select(AppConfig).where(AppConfig.key == "password_hash"))
    row = result.scalar_one_or_none()
    if row:
        row.value = hashed
    else:
        db.add(AppConfig(key="password_hash", value=hashed))
    await db.commit()


async def _passphrase_matches(password: str, stored_hash: str) -> bool:
    # bcrypt.checkpw compares in constant time; it is slow on purpose, so it
    # runs off the event loop.
    return await run_in_threadpool(bcrypt.checkpw, password.encode(), stored_hash.encode())


async def check_sign_in(
    request: Request,
    password: str,
    db: AsyncSession,
    throttle: LoginThrottle,
) -> None:
    """Shared by the web and phone sign-in: refuse while the caller's address
    (or everyone) is cooling down, otherwise check the passphrase and count the
    result. Raises HTTPException on any refusal."""
    client = client_address(request, _trusted_proxies)
    refusal = throttle.check(client)
    if refusal:
        raise _too_many(refusal)

    stored_hash = await _get_password_hash(db)
    if not stored_hash:
        raise HTTPException(status_code=500, detail="App password not configured")

    if not await _passphrase_matches(password, stored_hash):
        refusal = throttle.record_failure(client)
        if refusal:
            raise _too_many(refusal)
        raise HTTPException(status_code=401, detail="Incorrect password")

    throttle.record_success(client)


def _too_many(refusal) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail=refusal.message,
        headers={"Retry-After": str(refusal.retry_after)},
    )


async def require_session(request: Request, db: AsyncSession = Depends(get_db)) -> DBSession:
    """Dependency that validates the session cookie on every protected request."""
    session_id = request.cookies.get(SESSION_COOKIE)
    if not session_id:
        raise HTTPException(status_code=401, detail="Not authenticated")
    result = await db.execute(
        select(DBSession).where(
            DBSession.session_id == session_id,
            DBSession.expires_at > datetime.now(timezone.utc),
        )
    )
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=401, detail="Session expired or invalid")
    return session


@router.post("/login")
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    throttle: LoginThrottle = Depends(get_login_throttle),
):
    await check_sign_in(request, body.password, db, throttle)

    session = DBSession(
        session_id=str(uuid.uuid4()),
        expires_at=datetime.now(timezone.utc) + timedelta(hours=settings.session_expiry_hours),
        ip_address=str(request.client.host) if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    db.add(session)
    await db.commit()

    response.set_cookie(
        key=SESSION_COOKIE,
        value=session.session_id,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
        path="/",
        max_age=settings.session_expiry_hours * 3600,
    )
    return {"authenticated": True}


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    session_id = request.cookies.get(SESSION_COOKIE)
    if session_id:
        await db.execute(delete(DBSession).where(DBSession.session_id == session_id))
        await db.commit()
    response.delete_cookie(
        SESSION_COOKIE,
        path="/",
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
    )
    return {"authenticated": False}


@router.get("/password-status")
async def password_status(db: AsyncSession = Depends(get_db)):
    """Expose whether a password hash is configured (no secret values returned)."""
    return {"configured": bool(await _get_password_hash(db))}


@router.post("/change-password")
async def change_password(
    body: ChangePasswordRequest,
    _session: DBSession = Depends(require_session),
    db: AsyncSession = Depends(get_db),
):
    current_hash = await _get_password_hash(db)
    if not current_hash:
        raise HTTPException(status_code=500, detail="App password not configured")

    if not body.newPassword or len(body.newPassword.strip()) < 8:
        raise HTTPException(status_code=400, detail="New password must be at least 8 characters")

    if not await _passphrase_matches(body.currentPassword, current_hash):
        raise HTTPException(status_code=401, detail="Current password is incorrect")

    new_hash = bcrypt.hashpw(body.newPassword.encode(), bcrypt.gensalt()).decode()
    await _upsert_password_hash(db, new_hash)
    # Every other browser signed in with the old passphrase is signed out; the
    # caller's own session stays.
    await db.execute(delete(DBSession).where(DBSession.session_id != _session.session_id))
    await db.commit()
    return {"changed": True}


@router.get("/me")
async def me(session: DBSession = Depends(require_session)):
    return {"authenticated": True, "expires_at": session.expires_at.isoformat()}


# ---------------------------------------------------------------------------
# Phones signed in (mobile_tokens), for Settings -> Security.
#
# Web session only: a phone token cannot list or sign out other phones (a phone
# signs itself out with POST /api/mobile/logout). The token is the table's key
# and is never returned; each phone is named by an id keyed with a secret made
# fresh at every backend start, so an id cannot be checked against a token and
# goes stale on restart (the list is simply fetched again).
# ---------------------------------------------------------------------------

_PHONE_ID_KEY = secrets.token_bytes(32)


def phone_id(token: str) -> str:
    return hmac.new(_PHONE_ID_KEY, token.encode(), hashlib.sha256).hexdigest()[:24]


def _iso(value) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


async def _signed_in_phones(db: AsyncSession) -> list[MobileToken]:
    result = await db.execute(
        select(MobileToken).where(
            MobileToken.revoked_at.is_(None),
            MobileToken.expires_at > datetime.now(timezone.utc),
        )
    )
    return list(result.scalars().all())


@router.get("/phones")
async def list_phones(
    _session: DBSession = Depends(require_session),
    db: AsyncSession = Depends(get_db),
):
    rows = await _signed_in_phones(db)
    epoch = datetime.min.replace(tzinfo=timezone.utc)
    rows.sort(
        key=lambda r: (r.last_used_at or epoch, r.created_at or epoch),
        reverse=True,
    )
    return [
        {
            "id": phone_id(row.token),
            "deviceName": row.device_name,
            "createdAt": _iso(row.created_at),
            "lastUsedAt": _iso(row.last_used_at),
            "expiresAt": _iso(row.expires_at),
        }
        for row in rows
    ]


@router.delete("/phones/{phone}")
async def remove_phone(
    phone: str,
    _session: DBSession = Depends(require_session),
    db: AsyncSession = Depends(get_db),
):
    now = datetime.now(timezone.utc)
    for row in await _signed_in_phones(db):
        if hmac.compare_digest(phone_id(row.token), phone):
            row.revoked_at = now
            await db.commit()
            return {"removed": 1}
    raise HTTPException(status_code=404, detail="That phone is not signed in any more. Refresh the list.")


@router.delete("/phones")
async def remove_all_phones(
    _session: DBSession = Depends(require_session),
    db: AsyncSession = Depends(get_db),
):
    now = datetime.now(timezone.utc)
    rows = await _signed_in_phones(db)
    for row in rows:
        row.revoked_at = now
    if rows:
        await db.commit()
    return {"removed": len(rows)}

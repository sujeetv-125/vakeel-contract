"""API-key authentication and per-owner data scoping.

Every API key maps to a stable, non-reversible ``owner_id``.  Contracts are
stored with that ID and every read, write and analysis is filtered by it, so one
key can never see another key's contracts.

When ``AUTH_ENABLED=false`` the dependency returns ``None`` and no scoping is
applied (local experiments only).
"""

from __future__ import annotations

import hashlib
import hmac
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Security
from fastapi.security import APIKeyHeader

from app.config import get_settings


API_KEY_HEADER = "X-API-Key"

_api_key_header = APIKeyHeader(
    name=API_KEY_HEADER,
    auto_error=False,
    description="API key configured through the API_KEYS environment variable.",
)


def owner_id_for_key(api_key: str) -> str:
    """Derive the stored owner ID from an API key (the key itself is never stored)."""

    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:32]


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=401,
        detail="Missing or invalid API key.",
        headers={"WWW-Authenticate": "ApiKey"},
    )


async def authenticated_owner(
    api_key: Annotated[str | None, Security(_api_key_header)] = None,
) -> str | None:
    """Return the caller's owner ID, or ``None`` when authentication is disabled."""

    settings = get_settings()
    if not settings.auth_enabled:
        return None
    if not api_key:
        raise _unauthorized()

    candidate = api_key.strip().encode("utf-8")
    matched: str | None = None
    # Compare against every key (no early exit) with a constant-time comparison.
    for configured in settings.api_key_values:
        if hmac.compare_digest(candidate, configured.encode("utf-8")):
            matched = configured
    if matched is None:
        raise _unauthorized()
    return owner_id_for_key(matched)


def owner_filter(owner_id: str | None) -> dict[str, Any]:
    """MongoDB filter fragment that restricts a query to one owner."""

    return {"owner_id": owner_id} if owner_id else {}


# Use as ``owner_id: OwnerId = None`` in route signatures.  FastAPI resolves it per
# request; calling the route function directly (e.g. in unit tests) leaves it None.
OwnerId = Annotated[str | None, Depends(authenticated_owner)]

"""API-key authentication and per-owner / public-workspace data scoping.

Every API key maps to a stable, non-reversible ``owner_id``. Contracts are
stored with that ID and every read, write, and analysis is filtered by it, so one
key can never see another key's contracts.

When ``AUTH_ENABLED=false``:
  * If ``WORKSPACE_ISOLATION_ENABLED=false`` (default), returns ``None`` with no
    scoping (local experiments and unit tests).
  * If ``WORKSPACE_ISOLATION_ENABLED=true`` (public demo mode), callers may pass
    an ``X-Workspace-ID`` header (e.g. a browser-generated UUID) which is hashed
    into a ``ws:<hash>`` tenant scope so public visitors never collide on uploads
    or inspect each other's contracts.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Security
from fastapi.security import APIKeyHeader

from app.config import get_settings


API_KEY_HEADER = "X-API-Key"
WORKSPACE_ID_HEADER = "X-Workspace-ID"
WORKSPACE_OWNER_PREFIX = "ws:"
PUBLIC_FALLBACK_WORKSPACE = f"{WORKSPACE_OWNER_PREFIX}public-shared"

_WORKSPACE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{12,64}$")

_api_key_header = APIKeyHeader(
    name=API_KEY_HEADER,
    auto_error=False,
    description="API key configured through the API_KEYS environment variable.",
)

_workspace_id_header = APIKeyHeader(
    name=WORKSPACE_ID_HEADER,
    auto_error=False,
    description=(
        "Optional client-generated workspace identifier (12-64 URL-safe chars) "
        "used to isolate browser sessions when WORKSPACE_ISOLATION_ENABLED=true."
    ),
)


def owner_id_for_key(api_key: str) -> str:
    """Derive the stored owner ID from an API key (the key itself is never stored)."""

    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:32]


def owner_id_for_workspace(workspace_id: str) -> str:
    """Derive a hashed tenant ID from an anonymous public workspace token."""

    digest = hashlib.sha256(workspace_id.encode("utf-8")).hexdigest()[:28]
    return f"{WORKSPACE_OWNER_PREFIX}{digest}"


def is_workspace_owner(owner_id: str | None) -> bool:
    """Return True when ``owner_id`` represents an unauthenticated public workspace."""

    return bool(owner_id and owner_id.startswith(WORKSPACE_OWNER_PREFIX))


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=401,
        detail="Missing or invalid API key.",
        headers={"WWW-Authenticate": "ApiKey"},
    )


async def authenticated_owner(
    api_key: Annotated[str | None, Security(_api_key_header)] = None,
    workspace_id: Annotated[str | None, Security(_workspace_id_header)] = None,
) -> str | None:
    """Return the caller's tenant scope (API key owner, workspace scope, or None)."""

    settings = get_settings()
    if not settings.auth_enabled:
        if not settings.workspace_isolation_enabled:
            return None
        if not workspace_id or not workspace_id.strip():
            return PUBLIC_FALLBACK_WORKSPACE
        cleaned = workspace_id.strip()
        if not _WORKSPACE_ID_RE.match(cleaned):
            raise HTTPException(
                status_code=400,
                detail="X-Workspace-ID must be 12-64 alphanumeric, hyphen, or underscore characters.",
            )
        return owner_id_for_workspace(cleaned)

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


async def require_metrics_access(
    api_key: Annotated[str | None, Security(_api_key_header)] = None,
) -> None:
    """Protect ``GET /metrics`` with API key auth when both auth and metrics auth are on."""

    settings = get_settings()
    if not settings.auth_enabled or not settings.metrics_require_auth:
        return
    await authenticated_owner(api_key=api_key, workspace_id=None)


def owner_filter(owner_id: str | None) -> dict[str, Any]:
    """MongoDB filter fragment that restricts a query to one owner."""

    return {"owner_id": owner_id} if owner_id else {}


# Use as ``owner_id: OwnerId = None`` in route signatures. FastAPI resolves it per
# request; calling the route function directly (e.g. in unit tests) leaves it None.
OwnerId = Annotated[str | None, Depends(authenticated_owner)]

from __future__ import annotations

import logging
import os
import time
import uuid
from contextvars import ContextVar

from fastapi import HTTPException
from fastapi.middleware.cors import CORSMiddleware
from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse

from app.config import get_settings
from app.metrics import metrics_registry


REQUEST_ID_HEADER = "X-Request-ID"

_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)

_CORS_ALLOW_METHODS = ["GET", "POST", "DELETE", "OPTIONS"]
_CORS_ALLOW_HEADERS = [
    "X-API-Key",
    "X-LLM-API-Key",
    "X-LLM-Base-URL",
    "X-LLM-Model",
    "X-Workspace-ID",
    "Content-Type",
]
_CORS_EXPOSE_HEADERS = ["X-Request-ID", "Content-Disposition"]
_SENSITIVE_PATH_PREFIXES = ("/contracts", "/analysis")


class _PayloadTooLargeError(HTTPException):
    """413 sentinel raised when streamed request bytes exceed the cap.

    Subclasses ``HTTPException`` so FastAPI's multipart form parser re-raises it
    as HTTP 413 instead of wrapping generic exceptions into HTTP 400.
    """

    def __init__(self, limit: int) -> None:
        super().__init__(
            status_code=413,
            detail=f"Request body exceeds {limit} bytes.",
        )
        self.limit = limit


def get_request_id() -> str | None:
    """Return the current request's ID, if any."""

    return _request_id.get()


class RequestIdFilter(logging.Filter):
    """Attach the current request ID to every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id() or "-"
        return True


class RequestIdMiddleware:
    """Generate an ID per HTTP request, attach security headers, and record metrics."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid.uuid4().hex
        token = _request_id.set(request_id)
        started = time.monotonic()
        status_code = 500
        req_path = str(scope.get("path", "/"))
        is_sensitive_route = req_path.startswith(_SENSITIVE_PATH_PREFIXES)

        async def send_with_request_id(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message.get("status", 500))
                headers = MutableHeaders(scope=message)
                headers[REQUEST_ID_HEADER] = request_id
                headers.setdefault("X-Content-Type-Options", "nosniff")
                headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
                headers.setdefault("X-Frame-Options", "DENY")
                if is_sensitive_route:
                    headers.setdefault("Cache-Control", "no-store")
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            metrics_registry.record_http_request(
                method=scope.get("method", "GET"),
                path=req_path,
                status_code=status_code,
                duration_seconds=time.monotonic() - started,
            )
            _request_id.reset(token)


class DynamicCORSMiddleware:
    """Apply Starlette's CORSMiddleware using runtime Settings (including ``.env``).

    Evaluated lazily so importing ``app.main`` never requires ``MONGODB_URI``.
    """

    def __init__(self, app) -> None:
        self.app = app
        self._cached_origins: tuple[str, ...] = ()
        self._cors_app: CORSMiddleware | None = None

    def _resolve_origins(self) -> tuple[str, ...]:
        try:
            origins = get_settings().cors_origin_list
        except Exception:  # noqa: BLE001 - fall back to raw env when settings are uninitialized
            raw = os.getenv("CORS_ORIGINS", "")
            origins = [part.strip() for part in raw.split(",") if part.strip()]
        return tuple(origins)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        origins = self._resolve_origins()
        if not origins:
            await self.app(scope, receive, send)
            return

        if self._cors_app is None or origins != self._cached_origins:
            self._cached_origins = origins
            self._cors_app = CORSMiddleware(
                self.app,
                allow_origins=list(origins),
                allow_credentials=False,
                allow_methods=_CORS_ALLOW_METHODS,
                allow_headers=_CORS_ALLOW_HEADERS,
                expose_headers=_CORS_EXPOSE_HEADERS,
            )

        await self._cors_app(scope, receive, send)


def _normalize_path(path: str) -> str:
    stripped = path.rstrip("/")
    return stripped or "/"


class MaxBodySizeMiddleware:
    """Reject oversized request bodies before the application buffers them.

    Two checks are applied: the declared ``Content-Length`` is rejected up front,
    and the bytes actually received are counted so a chunked upload (or a client
    that lies about its length) is stopped as soon as it exceeds the limit.
    """

    def __init__(
        self,
        app,
        *,
        default_limit: int,
        path_limits: dict[str, int] | None = None,
    ):
        self.app = app
        self.default_limit = default_limit
        self.path_limits = {
            _normalize_path(path): limit
            for path, limit in (path_limits or {}).items()
        }

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        limit = self.path_limits.get(_normalize_path(scope["path"]), self.default_limit)

        declared = None
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = None
                break

        if declared is not None and declared > limit:
            response = JSONResponse(
                {"detail": f"Request body exceeds {limit} bytes."},
                status_code=413,
            )
            await response(scope, receive, send)
            return

        received = 0
        response_started = False

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise _PayloadTooLargeError(limit)
            return message

        async def tracked_send(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracked_send)
        except _PayloadTooLargeError as exc:
            if response_started:
                raise
            response = JSONResponse({"detail": exc.detail}, status_code=413)
            await response(scope, receive, send)

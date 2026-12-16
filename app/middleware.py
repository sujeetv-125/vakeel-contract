import logging
import time
import uuid
from contextvars import ContextVar

from fastapi import HTTPException
from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse

from app.metrics import metrics_registry


REQUEST_ID_HEADER = "X-Request-ID"

_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)


def get_request_id() -> str | None:
    """Return the current request's ID, if any."""

    return _request_id.get()


class RequestIdFilter(logging.Filter):
    """Attach the current request ID to every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id() or "-"
        return True


class RequestIdMiddleware:
    """Generate an ID per HTTP request, expose it in logs, metrics, and the response."""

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

        async def send_with_request_id(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message.get("status", 500))
                headers = MutableHeaders(scope=message)
                headers[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            metrics_registry.record_http_request(
                method=scope.get("method", "GET"),
                path=scope.get("path", "/"),
                status_code=status_code,
                duration_seconds=time.monotonic() - started,
            )
            _request_id.reset(token)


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

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise HTTPException(
                        status_code=413,
                        detail=f"Request body exceeds {limit} bytes.",
                    )
            return message

        await self.app(scope, limited_receive, send)

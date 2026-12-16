import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.config import (
    MAX_FILE_SIZE_BYTES,
    MAX_JSON_BODY_BYTES,
    UPLOAD_BODY_OVERHEAD_BYTES,
    get_settings,
)
from app.database import close_db, init_db, ping_db
from app.logging_config import configure_logging
from app.middleware import MaxBodySizeMiddleware, RequestIdMiddleware
from app.routes.analysis import router as analysis_router
from app.routes.contracts import router as contracts_router
from app.service.analysis_service import shutdown_background_jobs
from app.service.engines.registry import EngineRegistry


configure_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()                # fails fast on invalid configuration
    settings.validate_security_configuration()
    if not settings.auth_enabled:
        logger.warning(
            "AUTH_ENABLED=false: the API is running WITHOUT authentication. "
            "Use this for local experiments only."
        )
    app.state.engine_registry = EngineRegistry.from_settings(settings)
    await init_db()                          # runs on startup
    try:
        yield
    finally:
        await shutdown_background_jobs()     # let running analyses finish or release leases
        await app.state.engine_registry.aclose()
        await close_db()                     # runs on shutdown


app = FastAPI(
    title="Vakeel Contract API",
    description="AI-assisted contract review and analysis API.",
    version=__version__,
    lifespan=lifespan,
)

# Optional CORS middleware configured from environment without requiring full settings at import time.
_raw_cors = os.getenv("CORS_ORIGINS", "")
_cors_origins = [origin.strip() for origin in _raw_cors.split(",") if origin.strip()]
if _cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["X-API-Key", "X-LLM-API-Key", "Content-Type"],
    )

# Middleware added last runs first: request IDs wrap everything, then the size guard.
app.add_middleware(
    MaxBodySizeMiddleware,
    default_limit=MAX_JSON_BODY_BYTES,
    path_limits={"/contracts/upload": MAX_FILE_SIZE_BYTES + UPLOAD_BODY_OVERHEAD_BYTES},
)
app.add_middleware(RequestIdMiddleware)


@app.get("/")
def root():
    return {
        "app_name": "Vakeel Contract API",
        "version": __version__,
        "docs": "/docs",
    }


@app.get("/health", tags=["operations"])
def health():
    """Liveness probe: the process is up. Does not touch the database."""

    return {"status": "ok"}


@app.get("/ready", tags=["operations"])
async def ready():
    """Readiness probe: the process can reach MongoDB."""

    if not await ping_db():
        raise HTTPException(status_code=503, detail="Database is not reachable.")
    return {"status": "ready"}


app.include_router(contracts_router)
app.include_router(analysis_router)

from contextlib import asynccontextmanager
import logging

from fastapi import Depends, FastAPI, HTTPException, Request, Response

from app import __version__
from app.config import (
    ALLOWED_EXTENSIONS,
    MAX_FILE_SIZE_BYTES,
    MAX_FILE_SIZE_MB,
    MAX_JSON_BODY_BYTES,
    UPLOAD_BODY_OVERHEAD_BYTES,
    get_settings,
)
from app.database import close_db, init_db, ping_db
from app.logging_config import configure_logging
from app.metrics import metrics_registry
from app.middleware import (
    DynamicCORSMiddleware,
    MaxBodySizeMiddleware,
    RequestIdMiddleware,
)
from app.models import CapabilitiesPublic
from app.routes.analysis import get_engine_registry
from app.routes.analysis import router as analysis_router
from app.routes.contracts import router as contracts_router
from app.routes.samples import router as samples_router
from app.security import require_metrics_access
from app.service.analysis_service import (
    active_background_job_count,
    shutdown_background_jobs,
)
from app.service.engines.registry import EngineRegistry


configure_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()  # fails fast on invalid configuration
    settings.validate_security_configuration()
    if not settings.auth_enabled:
        if settings.workspace_isolation_enabled:
            logger.info(
                "AUTH_ENABLED=false with WORKSPACE_ISOLATION_ENABLED=true: "
                "public workspace isolation is active."
            )
        else:
            logger.warning(
                "AUTH_ENABLED=false: the API is running WITHOUT authentication. "
                "Use this for local experiments only."
            )
    app.state.engine_registry = EngineRegistry.from_settings(settings)
    await init_db()  # runs on startup
    try:
        yield
    finally:
        await shutdown_background_jobs()  # let running analyses finish or release leases
        await app.state.engine_registry.aclose()
        await close_db()  # runs on shutdown


app = FastAPI(
    title="Vakeel Contract API",
    description="AI-assisted contract review and analysis API.",
    version=__version__,
    lifespan=lifespan,
)

# Middleware added last runs outermost:
# RequestId -> DynamicCORS -> MaxBodySize -> Routes
# This ensures CORS headers and X-Request-ID are attached even on 413/401/429 responses.
app.add_middleware(
    MaxBodySizeMiddleware,
    default_limit=MAX_JSON_BODY_BYTES,
    path_limits={"/contracts/upload": MAX_FILE_SIZE_BYTES + UPLOAD_BODY_OVERHEAD_BYTES},
)
app.add_middleware(DynamicCORSMiddleware)
app.add_middleware(RequestIdMiddleware)


@app.get("/")
def root():
    return {
        "app_name": "Vakeel Contract API",
        "version": __version__,
        "docs": "/docs",
        "capabilities": "/capabilities",
    }


@app.get("/capabilities", response_model=CapabilitiesPublic, tags=["operations"])
def capabilities(request: Request) -> CapabilitiesPublic:
    """Advertise active analysis engines, rule packs, limits, and auth mode."""

    settings = get_settings()
    registry = get_engine_registry(request)
    rule_packs: list[str] = []
    if "rules" in registry.available_engines:
        rules_engine = registry.resolve("rules")
        rule_packs = [part for part in rules_engine.version.split("+") if part]

    return CapabilitiesPublic(
        app_name="Vakeel Contract API",
        version=__version__,
        default_engine=registry.default_engine,
        available_engines=list(registry.available_engines),
        fallback_to_rules=settings.fallback_to_rules,
        auth_enabled=settings.auth_enabled,
        workspace_isolation_enabled=settings.workspace_isolation_enabled,
        allowed_extensions=sorted(ALLOWED_EXTENSIONS),
        max_file_size_mb=MAX_FILE_SIZE_MB,
        max_pdf_pages=settings.max_pdf_pages,
        max_contract_chars=settings.max_contract_chars,
        rule_packs=rule_packs,
    )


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


@app.get(
    "/metrics",
    tags=["operations"],
    dependencies=[Depends(require_metrics_access)],
)
def metrics() -> Response:
    """Prometheus-compatible operational and LLM telemetry endpoint."""

    if not get_settings().metrics_enabled:
        raise HTTPException(status_code=404, detail="Metrics endpoint is disabled.")
    payload = metrics_registry.render_prometheus(
        active_jobs=active_background_job_count()
    )
    return Response(
        content=payload,
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


app.include_router(contracts_router)
app.include_router(analysis_router)
app.include_router(samples_router)

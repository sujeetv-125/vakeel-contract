"""Thin HTTP routes for contract analysis workflows."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse

from app.config import get_settings
from app.models import (
    AnalysisComparisonResponse,
    AnalysisJobAccepted,
    AnalysisJobRequest,
    AnalysisPublic,
    AnalysisRunHistoryResponse,
    AnalysisStatusPublic,
)
from app.ratelimit import limit_analysis, limit_requests
from app.security import OwnerId, authenticated_owner
from app.service import analysis_service
from app.service.engines.registry import EngineRegistry
from app.service.errors import (
    AnalysisCapacityError,
    AnalysisConflictError,
    AnalysisLeaseLost,
    AnalysisNotFoundError,
    AnalysisPersistenceError,
    ContractAnalysisError,
    ContractEmptyTextError,
    ContractNotFoundError,
    DatabaseUnavailableError,
    EngineConfigurationError,
    InvalidContractIdError,
    InvalidContractInput,
)
from app.service.schemas import AnalysisType, EngineName


router = APIRouter(
    prefix="/analysis",
    tags=["analysis"],
    dependencies=[Depends(authenticated_owner), Depends(limit_requests)],
)


def get_engine_registry(request: Request) -> EngineRegistry:
    """Return the lifespan-managed EngineRegistry from ``app.state``."""

    registry: EngineRegistry | None = getattr(request.app.state, "engine_registry", None)
    if registry is None:
        registry = EngineRegistry.from_settings(get_settings())
        request.app.state.engine_registry = registry
    return registry


EngineRegistryDep = Annotated[EngineRegistry | None, Depends(get_engine_registry)]


def _to_http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, (InvalidContractIdError, ContractEmptyTextError)):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, (ContractNotFoundError, AnalysisNotFoundError)):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, (AnalysisLeaseLost, AnalysisConflictError)):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, (InvalidContractInput, EngineConfigurationError)):
        return HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, ContractAnalysisError):
        return HTTPException(
            status_code=502,
            detail={"message": str(exc), "errors": exc.errors_by_analysis},
        )
    if isinstance(exc, AnalysisCapacityError):
        return HTTPException(
            status_code=503,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after)},
        )
    if isinstance(exc, (AnalysisPersistenceError, DatabaseUnavailableError)):
        return HTTPException(status_code=503, detail=str(exc))
    return HTTPException(status_code=500, detail="An unexpected error occurred.")


@router.post(
    "/analyze/{contract_id}",
    response_model=AnalysisPublic,
    dependencies=[Depends(limit_analysis)],
)
async def analyze(
    contract_id: str,
    types: list[AnalysisType] | None = Query(
        default=None,
        description="Which analyses to run. Default: all four.",
    ),
    perspective: str | None = Query(
        default=None,
        max_length=120,
        description='Assess risk for this party, e.g. "the Client".',
    ),
    engine: EngineName | None = Query(
        default=None,
        description="Optional engine override (rules, gemini, openai_compat, or hybrid).",
    ),
    x_llm_api_key: Annotated[
        str | None,
        Header(
            alias="X-LLM-API-Key",
            description="Optional per-request key for gemini, openai_compat, or hybrid (kept in memory only).",
        ),
    ] = None,
    x_llm_base_url: Annotated[
        str | None,
        Header(
            alias="X-LLM-Base-URL",
            description="Optional trusted HTTPS OpenAI-compatible provider base URL for BYOK.",
        ),
    ] = None,
    x_llm_model: Annotated[
        str | None,
        Header(
            alias="X-LLM-Model",
            description="Optional model identifier override for BYOK.",
        ),
    ] = None,
    owner_id: OwnerId = None,
    registry: EngineRegistryDep = None,
) -> AnalysisPublic:
    """Analyze a contract and wait for the result."""

    try:
        return await analysis_service.run_sync_analysis(
            contract_id,
            types=types,
            perspective=perspective,
            requested_engine=engine,
            llm_api_key=x_llm_api_key,
            llm_base_url=x_llm_base_url,
            llm_model=x_llm_model,
            owner_id=owner_id,
            registry=registry,
        )
    except (
        InvalidContractIdError,
        ContractNotFoundError,
        ContractEmptyTextError,
        AnalysisConflictError,
        AnalysisLeaseLost,
        AnalysisPersistenceError,
        DatabaseUnavailableError,
        EngineConfigurationError,
        InvalidContractInput,
        ContractAnalysisError,
    ) as exc:
        raise _to_http_error(exc) from exc


@router.post(
    "/{contract_id}/jobs",
    status_code=202,
    response_model=AnalysisJobAccepted,
    dependencies=[Depends(limit_analysis)],
)
async def start_analysis_job(
    contract_id: str,
    body: AnalysisJobRequest | None = None,
    response: Response = None,  # type: ignore[assignment]  # None only when called directly
    x_llm_api_key: Annotated[
        str | None,
        Header(
            alias="X-LLM-API-Key",
            description="Optional per-request key for gemini, openai_compat, or hybrid (kept in memory only).",
        ),
    ] = None,
    x_llm_base_url: Annotated[
        str | None,
        Header(
            alias="X-LLM-Base-URL",
            description="Optional trusted HTTPS OpenAI-compatible provider base URL for BYOK.",
        ),
    ] = None,
    x_llm_model: Annotated[
        str | None,
        Header(
            alias="X-LLM-Model",
            description="Optional model identifier override for BYOK.",
        ),
    ] = None,
    owner_id: OwnerId = None,
    registry: EngineRegistryDep = None,
) -> AnalysisJobAccepted:
    """Start an analysis in the background and return immediately (202)."""

    body = body or AnalysisJobRequest()
    try:
        accepted = await analysis_service.start_background_job(
            contract_id,
            types=body.types,
            perspective=body.perspective,
            requested_engine=body.engine,
            llm_api_key=x_llm_api_key,
            llm_base_url=x_llm_base_url,
            llm_model=x_llm_model,
            owner_id=owner_id,
            registry=registry,
        )
    except (
        InvalidContractIdError,
        ContractNotFoundError,
        ContractEmptyTextError,
        AnalysisConflictError,
        AnalysisCapacityError,
        DatabaseUnavailableError,
        EngineConfigurationError,
    ) as exc:
        raise _to_http_error(exc) from exc

    if response is not None:
        response.headers["Location"] = accepted.status_url
    return accepted


@router.get("/{contract_id}/status", response_model=AnalysisStatusPublic)
async def get_analysis_status(
    contract_id: str,
    owner_id: OwnerId = None,
) -> AnalysisStatusPublic:
    """Report whether an analysis is running, finished or failed."""

    try:
        return await analysis_service.get_analysis_status(
            contract_id,
            owner_id=owner_id,
        )
    except (
        InvalidContractIdError,
        ContractNotFoundError,
        DatabaseUnavailableError,
    ) as exc:
        raise _to_http_error(exc) from exc


@router.get("/{contract_id}/runs", response_model=AnalysisRunHistoryResponse)
async def list_analysis_runs(
    contract_id: str,
    owner_id: OwnerId = None,
    limit: Annotated[int, Query(ge=1, le=100, description="Page size")] = 20,
    offset: Annotated[int, Query(ge=0, description="Runs to skip")] = 0,
) -> AnalysisRunHistoryResponse:
    """List immutable historical analysis runs for a contract, newest first."""

    try:
        return await analysis_service.list_analysis_runs(
            contract_id,
            owner_id=owner_id,
            limit=limit,
            offset=offset,
        )
    except (
        InvalidContractIdError,
        ContractNotFoundError,
        DatabaseUnavailableError,
    ) as exc:
        raise _to_http_error(exc) from exc


@router.get("/{contract_id}/compare", response_model=AnalysisComparisonResponse)
async def compare_analysis_runs(
    contract_id: str,
    run_a: Annotated[str, Query(min_length=1, description="First run_id to compare")],
    run_b: Annotated[str, Query(min_length=1, description="Second run_id to compare")],
    owner_id: OwnerId = None,
) -> AnalysisComparisonResponse:
    """Compare two historical analysis runs (e.g. different engines or perspectives)."""

    try:
        return await analysis_service.compare_analysis_runs(
            contract_id,
            run_a,
            run_b,
            owner_id=owner_id,
        )
    except (
        InvalidContractIdError,
        ContractNotFoundError,
        AnalysisNotFoundError,
        DatabaseUnavailableError,
    ) as exc:
        raise _to_http_error(exc) from exc


@router.get("/{contract_id}/events")
async def stream_analysis_events(
    contract_id: str,
    owner_id: OwnerId = None,
) -> StreamingResponse:
    """Stream Server-Sent Events (SSE) for a background analysis job until completion."""

    try:
        iterator = analysis_service.stream_analysis_events(
            contract_id,
            owner_id=owner_id,
        )
        # Prime the first event eagerly so 400/404/503 errors surface as proper HTTP status codes.
        first_chunk = await anext(iterator)
    except (
        InvalidContractIdError,
        ContractNotFoundError,
        DatabaseUnavailableError,
    ) as exc:
        raise _to_http_error(exc) from exc

    async def _body():
        yield first_chunk
        async for chunk in iterator:
            yield chunk

    return StreamingResponse(
        _body(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/{contract_id}/export")
async def export_analysis(
    contract_id: str,
    format: Annotated[
        Literal["markdown", "json"],
        Query(description="Export format: markdown (lawyer-ready brief) or json."),
    ] = "markdown",
    owner_id: OwnerId = None,
) -> Response:
    """Export a saved contract analysis as a Markdown review brief or JSON document."""

    try:
        if format == "json":
            public = await analysis_service.get_analysis(
                contract_id,
                owner_id=owner_id,
            )
            return Response(
                content=public.model_dump_json(indent=2),
                media_type="application/json",
                headers={
                    "Content-Disposition": f'attachment; filename="vakeel-review-{public.contract_id}.json"'
                },
            )

        download_name, markdown = await analysis_service.export_analysis_markdown(
            contract_id,
            owner_id=owner_id,
        )
        return Response(
            content=markdown,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{download_name}"'
            },
        )
    except (
        InvalidContractIdError,
        ContractNotFoundError,
        AnalysisNotFoundError,
        DatabaseUnavailableError,
    ) as exc:
        raise _to_http_error(exc) from exc


@router.get("/{contract_id}", response_model=AnalysisPublic)
async def get_analysis(
    contract_id: str,
    owner_id: OwnerId = None,
) -> AnalysisPublic:
    """Return the saved analysis for a contract using its canonical ID."""

    try:
        return await analysis_service.get_analysis(
            contract_id,
            owner_id=owner_id,
        )
    except (
        InvalidContractIdError,
        ContractNotFoundError,
        AnalysisNotFoundError,
        DatabaseUnavailableError,
    ) as exc:
        raise _to_http_error(exc) from exc

"""Domain service for synchronous and background contract analysis runs."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import json
import logging
import time
from typing import Any

from bson import ObjectId
from pymongo.errors import PyMongoError

from app.config import get_settings
from app.models import (
    AnalysisComparisonResponse,
    AnalysisJobAccepted,
    AnalysisPublic,
    AnalysisRunHistoryResponse,
    AnalysisRunRecordPublic,
    AnalysisStatusPublic,
    SeverityCounts,
)
from app.repository import analysis as analysis_repo
from app.repository import analysis_runs as analysis_runs_repo
from app.repository import contracts as contracts_repo
from app.repository.analysis import AnalysisLease
from app.service.contracts_service import parse_contract_id
from app.service.engines.base import AnalysisEngine
from app.service.engines.registry import EngineRegistry
from app.service.errors import (
    AnalysisCapacityError,
    AnalysisLeaseLost,
    AnalysisNotFoundError,
    AnalysisPersistenceError,
    ContractAnalysisError,
    ContractEmptyTextError,
    ContractNotFoundError,
    DatabaseUnavailableError,
    InvalidContractInput,
)
from app.service.orchestrator import analyze_contract
from app.service.report_exporter import render_markdown_report
from app.service.schemas import AnalysisType, EngineName


logger = logging.getLogger(__name__)

ANALYSIS_LEASE_RENEW_INTERVAL = 30.0
SSE_KEEPALIVE_INTERVAL_SECONDS = 15.0

# Strong references to running background jobs plus an in-flight slot reservation
# counter so concurrent requests cannot race past MAX_CONCURRENT_JOBS across awaits.
_background_tasks: set[asyncio.Task[None]] = set()
_reserved_jobs: int = 0


class _ContractText(str):
    """Contract text string carrying optional PDF page offsets from MongoDB."""

    page_offsets: list[dict[str, int]]

    def __new__(
        cls,
        text: str,
        page_offsets: list[dict[str, int]] | None = None,
    ) -> _ContractText:
        instance = super().__new__(cls, text)
        instance.page_offsets = list(page_offsets or [])
        return instance


def canonical_contract_id(contract_id: str) -> str:
    return str(parse_contract_id(contract_id))


def resolve_engines(
    registry: EngineRegistry | None,
    requested_engine: EngineName | None,
    *,
    llm_api_key: str | None = None,
    llm_base_url: str | None = None,
    llm_model: str | None = None,
) -> tuple[AnalysisEngine, AnalysisEngine | None]:
    active_registry = registry or EngineRegistry.from_settings(get_settings())
    primary = active_registry.resolve(
        requested_engine,
        api_key=llm_api_key,
        base_url=llm_base_url,
        model=llm_model,
    )
    return primary, active_registry.fallback_engine(primary)


async def _close_ephemeral_engine(engine: AnalysisEngine) -> None:
    if not getattr(engine, "is_ephemeral", False):
        return
    close = getattr(engine, "aclose", None)
    if callable(close):
        try:
            await close()
        except Exception:  # noqa: BLE001 - best-effort cleanup
            logger.exception("Failed to close ephemeral analysis engine")


async def load_contract_text(oid: ObjectId, owner_id: str | None) -> str:
    """Load the extracted text (and any PDF page offsets) of a contract."""

    try:
        contract = await contracts_repo.find_text_and_offsets(oid, owner_id)
    except PyMongoError as exc:
        logger.error("Failed to load contract: %s", exc.__class__.__name__)
        raise DatabaseUnavailableError("The analysis service is temporarily unavailable.") from exc

    if contract is None:
        raise ContractNotFoundError("Contract not found.")

    text = contract.get("text_content")
    if not text:
        raise ContractEmptyTextError("Contract has no text content.")
    raw_offsets = contract.get("page_offsets")
    offsets = raw_offsets if isinstance(raw_offsets, list) else []
    return _ContractText(text, offsets)


async def renew_analysis_lock(lease: AnalysisLease) -> None:
    """Heartbeat loop extending only the authoritative lease in ``analysis``."""

    while True:
        await asyncio.sleep(ANALYSIS_LEASE_RENEW_INTERVAL)
        try:
            still_owned = await analysis_repo.renew_lease_once(lease)
        except PyMongoError:
            logger.exception(
                "contract=%s run=%s could not renew the analysis lease",
                lease.contract_id,
                lease.run_id,
            )
            continue

        if not still_owned:
            logger.warning(
                "contract=%s run=%s lost the analysis lease; stopping renewal",
                lease.contract_id,
                lease.run_id,
            )
            return


async def execute_run(
    lease: AnalysisLease,
    text: str,
    requested: list[AnalysisType],
    perspective: str | None,
    engine: AnalysisEngine,
    fallback_engine: AnalysisEngine | None = None,
) -> AnalysisPublic:
    """Run the engine, persist sections atomically, and always release the lease.

    Raises domain exceptions only (never HTTPException).
    """

    renewal_task = asyncio.create_task(renew_analysis_lock(lease))
    release_status = "processed" if lease.had_results else "failed"
    failure: dict[str, Any] | None = None
    settings = get_settings()
    page_offsets = getattr(text, "page_offsets", None) or None

    try:
        try:
            result = await analyze_contract(
                lease.contract_id,
                str(text),
                requested,
                perspective=perspective,
                engine=engine,
                fallback_engine=fallback_engine,
                max_input_chars=settings.max_contract_chars,
                page_offsets=page_offsets,
            )
        except InvalidContractInput as exc:
            failure = analysis_repo.build_failure_document(str(exc))
            raise
        except ContractAnalysisError as exc:
            failure = analysis_repo.build_failure_document(str(exc), exc.errors_by_analysis)
            raise

        try:
            document = await analysis_repo.save_analysis(lease, result, requested)
        except AnalysisLeaseLost:
            logger.warning(
                "contract=%s run=%s lost ownership before persistence; results discarded",
                lease.contract_id,
                lease.run_id,
            )
            raise
        except AnalysisPersistenceError:
            failure = analysis_repo.build_failure_document(
                "Analysis finished but could not be saved."
            )
            raise

        release_status = "processed"
        return AnalysisPublic.from_document(document)

    except asyncio.CancelledError:
        failure = failure or analysis_repo.build_failure_document(
            "The analysis was interrupted."
        )
        raise
    except (
        InvalidContractInput,
        ContractAnalysisError,
        AnalysisLeaseLost,
        AnalysisPersistenceError,
    ):
        raise
    except Exception:
        failure = failure or analysis_repo.build_failure_document(
            "An unexpected error occurred during analysis."
        )
        raise

    finally:
        try:
            renewal_task.cancel()
            try:
                await renewal_task
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception(
                    "contract=%s run=%s heartbeat task failed",
                    lease.contract_id,
                    lease.run_id,
                )
        finally:
            try:
                await analysis_repo.release_lease(lease, release_status, failure)
            except Exception:
                logger.exception(
                    "contract=%s run=%s failed to release the analysis lock",
                    lease.contract_id,
                    lease.run_id,
                )
            await _close_ephemeral_engine(engine)


async def run_sync_analysis(
    contract_id: str,
    *,
    types: list[AnalysisType] | None = None,
    perspective: str | None = None,
    requested_engine: EngineName | None = None,
    llm_api_key: str | None = None,
    llm_base_url: str | None = None,
    llm_model: str | None = None,
    owner_id: str | None = None,
    registry: EngineRegistry | None = None,
) -> AnalysisPublic:
    oid = parse_contract_id(contract_id)
    requested = list(dict.fromkeys(types or list(AnalysisType)))
    engine, fallback_engine = resolve_engines(
        registry,
        requested_engine,
        llm_api_key=llm_api_key,
        llm_base_url=llm_base_url,
        llm_model=llm_model,
    )
    try:
        text = await load_contract_text(oid, owner_id)
        lease = await analysis_repo.claim_lease(oid, owner_id=owner_id)
    except BaseException:
        await _close_ephemeral_engine(engine)
        raise
    return await execute_run(
        lease, text, requested, perspective, engine, fallback_engine
    )


async def _background_run(
    lease: AnalysisLease,
    text: str,
    requested: list[AnalysisType],
    perspective: str | None,
    engine: AnalysisEngine,
    fallback_engine: AnalysisEngine | None = None,
) -> None:
    """Run one analysis in the background; outcomes are persisted via execute_run."""

    try:
        await execute_run(lease, text, requested, perspective, engine, fallback_engine)
        logger.info(
            "contract=%s run=%s background analysis finished",
            lease.contract_id,
            lease.run_id,
        )
    except (
        InvalidContractInput,
        ContractAnalysisError,
        AnalysisLeaseLost,
        AnalysisPersistenceError,
    ) as exc:
        logger.warning(
            "contract=%s run=%s background analysis failed (%s)",
            lease.contract_id,
            lease.run_id,
            exc.__class__.__name__,
        )
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception(
            "contract=%s run=%s background analysis crashed",
            lease.contract_id,
            lease.run_id,
        )


async def start_background_job(
    contract_id: str,
    *,
    types: list[AnalysisType] | None = None,
    perspective: str | None = None,
    requested_engine: EngineName | None = None,
    llm_api_key: str | None = None,
    llm_base_url: str | None = None,
    llm_model: str | None = None,
    owner_id: str | None = None,
    registry: EngineRegistry | None = None,
) -> AnalysisJobAccepted:
    """Reserve capacity, claim a fenced lease synchronously, and schedule background execution."""

    global _reserved_jobs

    oid = parse_contract_id(contract_id)
    canonical_id = str(oid)
    requested = list(dict.fromkeys(types or list(AnalysisType)))
    engine, fallback_engine = resolve_engines(
        registry,
        requested_engine,
        llm_api_key=llm_api_key,
        llm_base_url=llm_base_url,
        llm_model=llm_model,
    )

    if _reserved_jobs + len(_background_tasks) >= get_settings().max_concurrent_jobs:
        await _close_ephemeral_engine(engine)
        raise AnalysisCapacityError(
            "Too many analyses are running right now. Retry shortly.",
            retry_after=30,
        )
    _reserved_jobs += 1
    slot_handed_off = False

    try:
        text = await load_contract_text(oid, owner_id)
        lease = await analysis_repo.claim_lease(oid, owner_id=owner_id)

        try:
            task = asyncio.create_task(
                _background_run(
                    lease, text, requested, perspective, engine, fallback_engine
                ),
                name=f"analysis-{canonical_id}-{lease.run_id}",
            )
        except BaseException:
            await analysis_repo.release_lease(
                lease, "processed" if lease.had_results else "failed"
            )
            raise

        _background_tasks.add(task)
        task.add_done_callback(_background_tasks.discard)
        slot_handed_off = True
        _reserved_jobs -= 1
    finally:
        if not slot_handed_off:
            _reserved_jobs -= 1
            await _close_ephemeral_engine(engine)

    return AnalysisJobAccepted(
        contract_id=canonical_id,
        requested_sections=requested,
        status_url=f"/analysis/{canonical_id}/status",
        result_url=f"/analysis/{canonical_id}",
    )


async def shutdown_background_jobs(grace_period: float = 10.0) -> None:
    """Give running jobs a moment to finish, then cancel them (releasing leases)."""

    tasks = list(_background_tasks)
    if not tasks:
        return
    _, pending = await asyncio.wait(tasks, timeout=grace_period)
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


async def get_analysis_status(
    contract_id: str,
    *,
    owner_id: str | None = None,
) -> AnalysisStatusPublic:
    oid = parse_contract_id(contract_id)
    canonical_id = str(oid)

    try:
        if not await contracts_repo.exists_for_owner(oid, owner_id):
            raise ContractNotFoundError("Contract not found.")
        in_progress, document = await asyncio.gather(
            analysis_repo.has_active_lease(canonical_id),
            analysis_repo.find_status_document(canonical_id),
        )
    except PyMongoError as exc:
        logger.error("Failed to load analysis status: %s", exc.__class__.__name__)
        raise DatabaseUnavailableError("The analysis service is temporarily unavailable.") from exc

    return AnalysisStatusPublic.from_document(
        canonical_id,
        document,
        in_progress=in_progress,
    )


async def get_analysis(
    contract_id: str,
    *,
    owner_id: str | None = None,
) -> AnalysisPublic:
    oid = parse_contract_id(contract_id)
    canonical_id = str(oid)

    try:
        if owner_id and not await contracts_repo.exists_for_owner(oid, owner_id):
            raise ContractNotFoundError("Contract not found.")
        document = await analysis_repo.find_analysis_document(canonical_id)
    except PyMongoError as exc:
        logger.error("Failed to load analysis: %s", exc.__class__.__name__)
        raise DatabaseUnavailableError("The analysis service is temporarily unavailable.") from exc

    if not analysis_repo.has_analysis_results(document):
        raise AnalysisNotFoundError("No analysis found for this contract.")

    assert document is not None
    return AnalysisPublic.from_document(document)


def _to_run_record(document: dict[str, Any]) -> AnalysisRunRecordPublic:
    return AnalysisRunRecordPublic.model_validate(
        {
            "run_id": str(document.get("run_id") or ""),
            "requested_sections": document.get("requested_sections") or [],
            "status": document.get("status"),
            "engine": document.get("engine"),
            "engine_version": document.get("engine_version"),
            "model": document.get("model"),
            "perspective": document.get("perspective"),
            "analyzed_at": document.get("analyzed_at"),
            "duration_seconds": document.get("duration_seconds"),
            "errors": AnalysisPublic._errors(document.get("errors")),
            "usage": document.get("usage") or {},
            "prompt_version": document.get("prompt_version"),
        }
    )


def _clause_types_in_snapshot(doc: dict[str, Any]) -> set[str]:
    clauses_block = doc.get("clauses")
    if not isinstance(clauses_block, dict):
        return set()
    items = clauses_block.get("clauses") or []
    return {
        str(item["clause_type"])
        for item in items
        if isinstance(item, dict) and item.get("clause_type")
    }


def _risk_summary_in_snapshot(
    doc: dict[str, Any],
) -> tuple[str | None, int, SeverityCounts, set[str], dict[str, int], dict[str, str]]:
    risks_block = doc.get("risks")
    if not isinstance(risks_block, dict):
        return None, 0, SeverityCounts(), set(), {}, {}
    items = [item for item in (risks_block.get("risks") or []) if isinstance(item, dict)]
    counts = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    categories: dict[str, int] = {}
    rule_ids: set[str] = set()
    descriptions: dict[str, str] = {}
    for item in items:
        sev = str(item.get("severity") or "").lower()
        if sev in counts:
            counts[sev] += 1
        category = str(item.get("category") or "").lower()
        if category:
            categories[category] = categories.get(category, 0) + 1
        rule_id = item.get("rule_id")
        if isinstance(rule_id, str) and rule_id:
            rule_ids.add(rule_id)
        desc = str(item.get("description") or "").strip()
        if desc:
            key = " ".join(desc.casefold().split())
            descriptions.setdefault(key, desc)
    overall = risks_block.get("overall_risk_level")
    return (
        str(overall) if overall is not None else None,
        len(items),
        SeverityCounts(**counts),
        rule_ids,
        categories,
        descriptions,
    )


async def list_analysis_runs(
    contract_id: str,
    *,
    owner_id: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> AnalysisRunHistoryResponse:
    oid = parse_contract_id(contract_id)
    canonical_id = str(oid)

    try:
        if not await contracts_repo.exists_for_owner(oid, owner_id):
            raise ContractNotFoundError("Contract not found.")
        documents, total = await analysis_runs_repo.list_runs(
            canonical_id,
            limit=limit,
            offset=offset,
        )
    except (PyMongoError, RuntimeError) as exc:
        logger.error("Failed to list analysis runs: %s", exc.__class__.__name__)
        raise DatabaseUnavailableError("The analysis service is temporarily unavailable.") from exc

    return AnalysisRunHistoryResponse(
        contract_id=canonical_id,
        runs=[_to_run_record(doc) for doc in documents],
        total=total,
        limit=limit,
        offset=offset,
    )


async def compare_analysis_runs(
    contract_id: str,
    run_a_id: str,
    run_b_id: str,
    *,
    owner_id: str | None = None,
) -> AnalysisComparisonResponse:
    oid = parse_contract_id(contract_id)
    canonical_id = str(oid)

    try:
        if not await contracts_repo.exists_for_owner(oid, owner_id):
            raise ContractNotFoundError("Contract not found.")
        doc_a = await analysis_runs_repo.find_run(canonical_id, run_a_id)
        doc_b = await analysis_runs_repo.find_run(canonical_id, run_b_id)
    except (PyMongoError, RuntimeError) as exc:
        logger.error("Failed to compare analysis runs: %s", exc.__class__.__name__)
        raise DatabaseUnavailableError("The analysis service is temporarily unavailable.") from exc

    if doc_a is None:
        raise AnalysisNotFoundError(f"Analysis run '{run_a_id}' not found for this contract.")
    if doc_b is None:
        raise AnalysisNotFoundError(f"Analysis run '{run_b_id}' not found for this contract.")

    clauses_a = _clause_types_in_snapshot(doc_a)
    clauses_b = _clause_types_in_snapshot(doc_b)
    overall_a, risk_count_a, sev_a, rules_a, cats_a, descs_a = _risk_summary_in_snapshot(doc_a)
    overall_b, risk_count_b, sev_b, rules_b, cats_b, descs_b = _risk_summary_in_snapshot(doc_b)
    warnings_a = {str(w) for w in (doc_a.get("warnings") or [])}
    warnings_b = {str(w) for w in (doc_b.get("warnings") or [])}

    return AnalysisComparisonResponse(
        contract_id=canonical_id,
        run_a=_to_run_record(doc_a),
        run_b=_to_run_record(doc_b),
        overall_risk_level_a=overall_a,
        overall_risk_level_b=overall_b,
        clauses_in_both=sorted(clauses_a & clauses_b),
        clauses_only_in_a=sorted(clauses_a - clauses_b),
        clauses_only_in_b=sorted(clauses_b - clauses_a),
        risk_count_a=risk_count_a,
        risk_count_b=risk_count_b,
        severity_counts_a=sev_a,
        severity_counts_b=sev_b,
        risk_rules_in_both=sorted(rules_a & rules_b),
        risk_rules_only_in_a=sorted(rules_a - rules_b),
        risk_rules_only_in_b=sorted(rules_b - rules_a),
        risk_categories_a=cats_a,
        risk_categories_b=cats_b,
        risk_descriptions_only_in_a=[
            descs_a[k] for k in sorted(set(descs_a) - set(descs_b))
        ],
        risk_descriptions_only_in_b=[
            descs_b[k] for k in sorted(set(descs_b) - set(descs_a))
        ],
        warnings_only_in_a=sorted(warnings_a - warnings_b),
        warnings_only_in_b=sorted(warnings_b - warnings_a),
    )


def active_background_job_count() -> int:
    """Return the number of background analysis tasks currently running in this process."""

    return len(_background_tasks)


async def export_analysis_markdown(
    contract_id: str,
    *,
    owner_id: str | None = None,
) -> tuple[str, str]:
    """Return ``(download_filename, markdown_brief)`` for a contract's saved analysis."""

    oid = parse_contract_id(contract_id)
    canonical_id = str(oid)

    try:
        contract = await contracts_repo.find_public_by_id(oid, owner_id)
        if contract is None:
            raise ContractNotFoundError("Contract not found.")
        document = await analysis_repo.find_analysis_document(canonical_id)
    except PyMongoError as exc:
        logger.error("Failed to export analysis: %s", exc.__class__.__name__)
        raise DatabaseUnavailableError("The analysis service is temporarily unavailable.") from exc

    if not analysis_repo.has_analysis_results(document):
        raise AnalysisNotFoundError("No analysis found for this contract.")

    assert document is not None
    public = AnalysisPublic.from_document(document)
    source_name = str(contract.get("filename") or "") or None
    markdown = render_markdown_report(public, filename=source_name)
    download_name = f"vakeel-review-{canonical_id}.md"
    return download_name, markdown


async def stream_analysis_events(
    contract_id: str,
    *,
    owner_id: str | None = None,
    max_events: int = 240,
) -> AsyncIterator[str]:
    """Yield Server-Sent Events (SSE) tracking an analysis job until a terminal state."""

    initial = await get_analysis_status(contract_id, owner_id=owner_id)
    poll_interval = get_settings().sse_poll_interval_seconds
    last_payload: str | None = None
    last_emitted = time.monotonic()

    current = initial
    for _ in range(max_events):
        now = time.monotonic()
        serialized = json.dumps(current.model_dump(mode="json"))
        if serialized != last_payload:
            yield f"event: status\ndata: {serialized}\n\n"
            last_payload = serialized
            last_emitted = now
        elif now - last_emitted >= SSE_KEEPALIVE_INTERVAL_SECONDS:
            yield ": keepalive\n\n"
            last_emitted = now

        if current.state != "in_progress":
            return

        await asyncio.sleep(poll_interval)
        current = await get_analysis_status(contract_id, owner_id=owner_id)

    timeout_payload = json.dumps(
        {
            "contract_id": current.contract_id,
            "state": current.state,
            "detail": "Event stream reached poll limit; reconnect or poll /status.",
        }
    )
    yield f"event: timeout\ndata: {timeout_payload}\n\n"

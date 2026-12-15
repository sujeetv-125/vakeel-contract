import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
from typing import Any
import uuid

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.config import get_settings
from app.database import (
    active_lease_expression,
    find_active_analysis_lock,
    get_analysis_collection,
    get_contracts_collection,
    lease_deadline_expression,
    legacy_lease_expression,
    stale_lease_expression,
)
from app.models import (
    AnalysisJobAccepted,
    AnalysisJobRequest,
    AnalysisPublic,
    AnalysisStatusPublic,
)
from app.ratelimit import limit_analysis, limit_requests
from app.security import OwnerId, authenticated_owner, owner_filter
from app.service.gemini_analyze import (
    ContractAnalysisError,
    InvalidContractInput,
    analyze_contract,
)
from app.service.schemas import AnalysisType, ContractAnalysis


router = APIRouter(
    prefix="/analysis",
    tags=["analysis"],
    dependencies=[Depends(authenticated_owner), Depends(limit_requests)],
)

logger = logging.getLogger(__name__)

# A lease is short enough that a crashed request becomes recoverable quickly,
# while the heartbeat renews it during long free-tier analyses.
#
# Every lease validity decision and every lease timestamp is evaluated by
# MongoDB itself with ``$$NOW``.  Application clocks are never compared with
# stored lease deadlines, so host clock skew cannot shorten or extend a lease.
# MongoDB 4.2 or newer is required for ``$$NOW`` and pipeline updates.
ANALYSIS_LEASE_SECONDS = 120
ANALYSIS_LEASE_RENEW_INTERVAL = 30
ANALYSIS_LEASE_MILLISECONDS = ANALYSIS_LEASE_SECONDS * 1000

_RESULT_SECTIONS = tuple(analysis_type.value for analysis_type in AnalysisType)

# Strong references to running background jobs (asyncio only keeps weak ones).
_background_tasks: set[asyncio.Task] = set()


class AnalysisLeaseLost(Exception):
    """Raised when a lease-dependent write can no longer prove ownership."""


class AnalysisPersistenceError(Exception):
    """Raised when the atomic analysis persistence write itself fails."""


@dataclass(frozen=True)
class AnalysisLease:
    """A fencing lease stored in the same document as the analysis results."""

    oid: ObjectId
    contract_id: str
    run_id: str
    fence: int
    # True when earlier results already exist, so a failed re-run must not mark
    # the whole contract as "failed".
    had_results: bool = False


def _object_id(contract_id: str) -> ObjectId:
    if not ObjectId.is_valid(contract_id):
        raise HTTPException(status_code=400, detail="Invalid contract ID.")
    return ObjectId(contract_id)


def _canonical_contract_id(contract_id: str) -> str:
    """Return the one canonical lowercase representation of a contract ID."""

    return str(_object_id(contract_id))


async def _contract_lock_state(oid: ObjectId, owner_id: str | None = None) -> str:
    """Classify the legacy lock mirror on the contract document server-side.

    The analysis document is authoritative for ownership.  This check keeps the
    old ``in_progress`` lock protection intact for records written by older
    versions and prevents an analysis from starting over a genuinely active
    legacy lease.  MongoDB evaluates the lease comparison with ``$$NOW``.
    """

    contracts = get_contracts_collection()
    contract = await contracts.find_one(
        {"_id": oid, **owner_filter(owner_id)}, {"_id": 1, "status": 1}
    )
    if contract is None:
        return "missing"

    active = await contracts.find_one(
        {"_id": oid, "$expr": active_lease_expression()},
        {"_id": 1},
    )
    if active is not None:
        # A future timestamp is still respected, even if the status mirror has
        # not been updated yet.  This avoids stealing an older process's lease.
        return "active"

    if contract.get("status") == "in_progress":
        legacy = await contracts.find_one(
            {
                "_id": oid,
                "status": "in_progress",
                "$expr": legacy_lease_expression(),
            },
            {"_id": 1},
        )
        if legacy is not None:
            return "legacy"

    return "free"


def _database_unavailable(message: str, exc: BaseException) -> HTTPException:
    logger.error("%s: %s", message, exc.__class__.__name__)
    return HTTPException(
        status_code=503,
        detail="The analysis service is temporarily unavailable.",
    )


def _claim_update_pipeline(run_id: str) -> list[dict[str, Any]]:
    """Build an atomic, server-time acquisition pipeline.

    The equality filter used with this pipeline is required because MongoDB
    rejects ``$expr`` in an upsert predicate.  The server evaluates the lease
    availability condition inside the pipeline instead.  An active lease makes
    every field assignment a no-op, and the caller verifies that the returned
    ``analysis_run_id`` belongs to this attempt.
    """

    available = stale_lease_expression()
    return [
        {
            "$set": {
                "analysis_run_id": {
                    "$cond": [available, run_id, "$analysis_run_id"]
                },
                "analysis_started_at": {
                    "$cond": [available, "$$NOW", "$analysis_started_at"]
                },
                "analysis_lease_expires_at": {
                    "$cond": [
                        available,
                        lease_deadline_expression(ANALYSIS_LEASE_MILLISECONDS),
                        "$analysis_lease_expires_at",
                    ]
                },
                "analysis_fence": {
                    "$cond": [
                        available,
                        {"$add": [{"$ifNull": ["$analysis_fence", 0]}, 1]},
                        "$analysis_fence",
                    ]
                },
            }
        }
    ]


async def _claim_analysis_lock(
    contract_id: str,
    oid: ObjectId | None = None,
    *,
    now: datetime | None = None,
    owner_id: str | None = None,
) -> AnalysisLease:
    """Atomically claim a lease in the analysis document and return its fence.

    Ownership, the fencing token and the result sections all live in the same
    MongoDB document.  Every result write is conditionally guarded by that
    document, so a run that lost its lease cannot overwrite newer results.

    ``now`` is accepted for backwards compatibility with older callers but is
    deliberately ignored: lease validity is always decided by MongoDB.
    """

    oid = oid or _object_id(contract_id)
    canonical_id = str(oid)

    try:
        state = await _contract_lock_state(oid, owner_id)
    except PyMongoError as exc:
        raise _database_unavailable("Failed to inspect the contract lock", exc) from exc

    if state == "missing":
        raise HTTPException(status_code=404, detail="Contract not found.")
    if state == "legacy":
        raise HTTPException(
            status_code=409,
            detail=(
                "This contract has a legacy in-progress lock without lease "
                "information. It cannot be recovered automatically; clear the "
                "stale analysis fields manually before retrying."
            ),
        )
    if state == "active":
        raise HTTPException(
            status_code=409,
            detail="This contract is already being analyzed.",
        )

    analysis = get_analysis_collection()
    run_id = uuid.uuid4().hex
    claim_update = _claim_update_pipeline(run_id)

    for _ in range(3):
        try:
            document = await analysis.find_one_and_update(
                {"contract_id": canonical_id},
                claim_update,
                upsert=True,
                return_document=ReturnDocument.AFTER,
            )
        except DuplicateKeyError:
            # A concurrent first claim inserted the document.  Retry against
            # the now-existing document; its pipeline decides if it is free.
            continue
        except PyMongoError as exc:
            raise _database_unavailable("Failed to claim the analysis lease", exc) from exc

        if document is not None:
            if document.get("analysis_run_id") != run_id:
                raise HTTPException(
                    status_code=409,
                    detail="This contract is already being analyzed.",
                )
            lease = AnalysisLease(
                oid=oid,
                contract_id=canonical_id,
                run_id=run_id,
                fence=int(document.get("analysis_fence") or 1),
                had_results=any(
                    isinstance(document.get(section), dict)
                    for section in _RESULT_SECTIONS
                ),
            )
            await _mirror_contract_lock(lease, document)
            return lease

        # A custom driver/cursor failure may return no document even after an
        # upsert.  Diagnose it instead of misreporting an ownership conflict.
        try:
            existing = await analysis.find_one(
                {"contract_id": canonical_id},
                {"_id": 1},
            )
            active = await analysis.find_one(
                {
                    "contract_id": canonical_id,
                    "$expr": active_lease_expression(),
                },
                {"_id": 1},
            )
        except PyMongoError as exc:
            raise _database_unavailable(
                "Failed to diagnose the analysis lease", exc
            ) from exc

        if active is not None:
            raise HTTPException(
                status_code=409,
                detail="This contract is already being analyzed.",
            )
        if existing is None:
            # The upsert did not create a document; retry the atomic claim.
            continue
        # The document is free/expired but another request won the atomic
        # update between our operation and this diagnostic.  Retry the claim.
        continue

    raise HTTPException(
        status_code=409,
        detail="This contract is already being analyzed.",
    )


async def _mirror_contract_lock(
    lease: AnalysisLease,
    lease_document: dict[str, Any],
) -> None:
    """Mirror lock/status fields to the contract for API compatibility.

    The analysis document remains authoritative; a mirror failure is logged but
    cannot grant or remove ownership.  Timestamps are copied from the
    server-generated values in the authoritative analysis document.
    """

    set_fields: dict[str, Any] = {
        "status": "in_progress",
        "analysis_run_id": lease.run_id,
        "analysis_fence": lease.fence,
    }
    started_at = lease_document.get("analysis_started_at")
    deadline = lease_document.get("analysis_lease_expires_at")
    if started_at is not None:
        set_fields["analysis_started_at"] = started_at
    if deadline is not None:
        set_fields["analysis_lease_expires_at"] = deadline

    try:
        await get_contracts_collection().update_one(
            {"_id": lease.oid},
            {"$set": set_fields},
        )
    except PyMongoError:
        logger.exception(
            "contract=%s run=%s could not mirror the analysis lock",
            lease.contract_id,
            lease.run_id,
        )


async def _renew_analysis_lock(lease: AnalysisLease) -> None:
    """Renew only this run's unexpired lease, stopping after ownership loss."""

    analysis = get_analysis_collection()
    contracts = get_contracts_collection()

    while True:
        await asyncio.sleep(ANALYSIS_LEASE_RENEW_INTERVAL)

        try:
            result = await analysis.update_one(
                {
                    "contract_id": lease.contract_id,
                    "analysis_run_id": lease.run_id,
                    "analysis_fence": lease.fence,
                    "$expr": active_lease_expression(),
                },
                [{"$set": {"analysis_lease_expires_at": lease_deadline_expression(ANALYSIS_LEASE_MILLISECONDS)}}],
            )
        except PyMongoError:
            logger.exception(
                "contract=%s run=%s could not renew the analysis lease",
                lease.contract_id,
                lease.run_id,
            )
            continue

        if result.matched_count == 0:
            logger.warning(
                "contract=%s run=%s lost the analysis lease; stopping renewal",
                lease.contract_id,
                lease.run_id,
            )
            return

        try:
            await contracts.update_one(
                {
                    "_id": lease.oid,
                    "analysis_run_id": lease.run_id,
                    "analysis_fence": lease.fence,
                },
                [{"$set": {"analysis_lease_expires_at": lease_deadline_expression(ANALYSIS_LEASE_MILLISECONDS)}}],
            )
        except PyMongoError:
            logger.exception(
                "contract=%s run=%s could not mirror the renewed lease",
                lease.contract_id,
                lease.run_id,
            )


def _failure_document(message: str, errors: dict[str, str] | None = None) -> dict[str, Any]:
    """Sanitized description of a failed run, stored next to the lease release."""

    return {
        "message": message,
        "errors": {str(key): str(value) for key, value in (errors or {}).items()},
        "occurred_at": datetime.now(timezone.utc),
    }


async def _release_analysis_lock(
    lease: AnalysisLease,
    status: str,
    failure: dict[str, Any] | None = None,
) -> bool:
    """Release only this run/fence; never clear a newer run's lock.

    The failure record (or its removal after a success) is written in the same
    atomic update that clears the lease.
    """

    update: dict[str, Any] = {
        "$unset": {
            "analysis_run_id": "",
            "analysis_started_at": "",
            "analysis_lease_expires_at": "",
        }
    }
    if failure is None:
        update["$unset"]["last_failure"] = ""
    else:
        update["$set"] = {"last_failure": failure}

    try:
        result = await get_analysis_collection().update_one(
            {
                "contract_id": lease.contract_id,
                "analysis_run_id": lease.run_id,
                "analysis_fence": lease.fence,
            },
            update,
        )
    except PyMongoError:
        logger.exception(
            "contract=%s run=%s failed to release the analysis lease",
            lease.contract_id,
            lease.run_id,
        )
        return False

    if result.matched_count == 0:
        logger.warning(
            "contract=%s run=%s no longer owns the analysis lock; not releasing it",
            lease.contract_id,
            lease.run_id,
        )
        return False

    try:
        await get_contracts_collection().update_one(
            {
                "_id": lease.oid,
                "analysis_run_id": lease.run_id,
                "analysis_fence": lease.fence,
            },
            {
                "$set": {"status": status},
                "$unset": {
                    "analysis_run_id": "",
                    "analysis_fence": "",
                    "analysis_started_at": "",
                    "analysis_lease_expires_at": "",
                },
            },
        )
    except PyMongoError:
        # The analysis result is already safely persisted/released.  This
        # mirror is best-effort and must not turn a successful request into a
        # failure.
        logger.exception(
            "contract=%s run=%s could not update the contract status mirror",
            lease.contract_id,
            lease.run_id,
        )

    return True


async def _mark_contract_status(lease: AnalysisLease, status: str) -> None:
    """Best-effort status mirror update while this run is still the owner."""

    try:
        await get_contracts_collection().update_one(
            {
                "_id": lease.oid,
                "analysis_run_id": lease.run_id,
                "analysis_fence": lease.fence,
            },
            {"$set": {"status": status}},
        )
    except PyMongoError:
        logger.exception(
            "contract=%s run=%s could not update the contract status",
            lease.contract_id,
            lease.run_id,
        )


def _analysis_update(
    lease: AnalysisLease,
    result: ContractAnalysis,
    requested: list[AnalysisType],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build the section merge and run metadata for the atomic save.

    Section results/errors are only touched when that section was requested.
    ``last_run`` is replaced as a whole, while top-level ``errors`` remains the
    outstanding per-section error map.
    """

    document = result.model_dump(mode="json")
    requested_values = [analysis_type.value for analysis_type in requested]
    requested_set = set(requested_values)

    run_errors = {
        section: str(message)
        for section, message in (document.get("errors") or {}).items()
        if section in requested_set
    }

    set_fields: dict[str, Any] = {
        "model": document["model"],
        "status": document["status"],
        "analyzed_at": document["analyzed_at"],
        "duration_seconds": document["duration_seconds"],
        "usage": document["usage"],
        "prompt_version": document.get("prompt_version"),
        "last_run": {
            "run_id": lease.run_id,
            "fence": lease.fence,
            "requested_sections": requested_values,
            "status": document["status"],
            "model": document["model"],
            "analyzed_at": document["analyzed_at"],
            "duration_seconds": document["duration_seconds"],
            "errors": run_errors,
            "usage": document["usage"],
            "prompt_version": document.get("prompt_version"),
        },
    }
    unset_fields: dict[str, str] = {}

    for analysis_type in requested:
        section = analysis_type.value
        value = document.get(section)
        if value is not None:
            set_fields[section] = value
            set_fields[f"section_updated_at.{section}"] = document["analyzed_at"]
            unset_fields[f"errors.{section}"] = ""
        else:
            set_fields[f"errors.{section}"] = run_errors.get(
                section, "Analysis did not return a usable result."
            )

    # Clause warnings only make sense when clauses were actually re-run.
    if AnalysisType.CLAUSES in requested and document.get("clauses") is not None:
        set_fields["warnings"] = document.get("warnings", [])

    return set_fields, unset_fields


async def _save_analysis(
    lease: AnalysisLease,
    result: ContractAnalysis,
    requested: list[AnalysisType],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Atomically persist results only while this run still owns the lease.

    The ownership check and the write are a single MongoDB operation.  There is
    no separate check-then-write window, so an expired run cannot overwrite a
    document after another run has taken over.  ``now`` is retained for
    backwards compatibility but ignored; MongoDB decides lease validity.
    """

    set_fields, unset_fields = _analysis_update(lease, result, requested)
    update: dict[str, Any] = {"$set": set_fields}
    if unset_fields:
        update["$unset"] = unset_fields

    try:
        document = await get_analysis_collection().find_one_and_update(
            {
                "contract_id": lease.contract_id,
                "analysis_run_id": lease.run_id,
                "analysis_fence": lease.fence,
                "$expr": active_lease_expression(),
            },
            update,
            return_document=ReturnDocument.AFTER,
        )
    except PyMongoError as exc:
        logger.exception(
            "contract=%s run=%s failed to persist analysis results",
            lease.contract_id,
            lease.run_id,
        )
        raise AnalysisPersistenceError(
            "The analysis results could not be saved."
        ) from exc

    if document is None:
        raise AnalysisLeaseLost(
            "The analysis lease was lost before the results could be saved."
        )

    return document


async def _load_contract_text(oid: ObjectId, owner_id: str | None) -> str:
    """Load the extracted text of a contract the caller owns."""

    try:
        contract = await get_contracts_collection().find_one(
            {"_id": oid, **owner_filter(owner_id)}, {"text_content": 1}
        )
    except PyMongoError as exc:
        raise _database_unavailable("Failed to load contract", exc) from exc

    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found.")

    text = contract.get("text_content")
    if not text:
        raise HTTPException(status_code=400, detail="Contract has no text content.")
    return text


async def _execute_run(
    lease: AnalysisLease,
    text: str,
    requested: list[AnalysisType],
    perspective: str | None,
) -> AnalysisPublic:
    """Run Gemini, persist this run's sections, and always release the lease.

    Failures are recorded (sanitized) in the same atomic update that releases the
    lease, so ``GET /analysis/{id}/status`` can explain what went wrong even when
    no HTTP client is waiting for the answer.
    """

    renewal_task = asyncio.create_task(_renew_analysis_lock(lease))
    release_status = "processed" if lease.had_results else "failed"
    failure: dict[str, Any] | None = None

    try:
        # Run Gemini (can take a while on the free tier: requests are paced).
        try:
            result = await analyze_contract(
                lease.contract_id, text, requested, perspective=perspective
            )
        except InvalidContractInput as exc:
            failure = _failure_document(str(exc))
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ContractAnalysisError as exc:
            failure = _failure_document(str(exc), exc.errors_by_analysis)
            raise HTTPException(
                status_code=502,
                detail={"message": str(exc), "errors": exc.errors_by_analysis},
            ) from exc

        # Persist this run's sections atomically.  If another run acquired
        # ownership (new run ID/fence, expired lease), this write is rejected
        # by MongoDB itself and returns no document.
        try:
            document = await _save_analysis(lease, result, requested)
        except AnalysisLeaseLost as exc:
            logger.warning(
                "contract=%s run=%s lost ownership before persistence; results discarded",
                lease.contract_id,
                lease.run_id,
            )
            raise HTTPException(
                status_code=409,
                detail=(
                    "This analysis lost its lease before the results could be "
                    "saved; the results were discarded."
                ),
            ) from exc
        except AnalysisPersistenceError as exc:
            failure = _failure_document("Analysis finished but could not be saved.")
            raise HTTPException(
                status_code=503,
                detail="Analysis finished but could not be saved.",
            ) from exc

        release_status = "processed"
        # Make the public status correct even if the final lock release has a
        # transient failure.  The lease fields are cleared below.
        await _mark_contract_status(lease, "processed")
        return AnalysisPublic.from_document(document)

    except asyncio.CancelledError:
        failure = failure or _failure_document("The analysis was interrupted.")
        raise
    except HTTPException:
        raise
    except Exception:
        failure = failure or _failure_document("An unexpected error occurred during analysis.")
        raise

    finally:
        # Cleanup must always attempt the conditional release, even when the
        # heartbeat task failed unexpectedly or is being cancelled.
        try:
            renewal_task.cancel()
            try:
                await renewal_task
            except asyncio.CancelledError:
                pass
            except Exception:  # heartbeat failure must not skip lock release
                logger.exception(
                    "contract=%s run=%s heartbeat task failed",
                    lease.contract_id,
                    lease.run_id,
                )
        finally:
            try:
                await _release_analysis_lock(lease, release_status, failure)
            except Exception:  # releases are best-effort; the lease expires
                logger.exception(
                    "contract=%s run=%s failed to release the analysis lock",
                    lease.contract_id,
                    lease.run_id,
                )


@router.post(
    "/analyze/{contract_id}",
    response_model=AnalysisPublic,
    dependencies=[Depends(limit_analysis)],
)
async def analyze(
    contract_id: str,
    types: list[AnalysisType] | None = Query(
        default=None,
        description="Which analyses to run. Default: all four. Each one costs 1 free-tier request.",
    ),
    perspective: str | None = Query(
        default=None,
        max_length=120,
        description='Assess risk for this party, e.g. "the Client".',
    ),
    owner_id: OwnerId = None,
):
    """Analyze a contract with Gemini and wait for the result.

    This call blocks until every requested analysis finishes, which can take
    minutes. Prefer ``POST /analysis/{contract_id}/jobs`` for anything long-running.
    """

    oid = _object_id(contract_id)
    canonical_id = str(oid)
    requested = list(dict.fromkeys(types or list(AnalysisType)))

    text = await _load_contract_text(oid, owner_id)

    try:
        lease = await _claim_analysis_lock(canonical_id, oid, owner_id=owner_id)
    except HTTPException:
        raise
    except PyMongoError as exc:
        raise _database_unavailable("Failed to claim the analysis lock", exc) from exc

    return await _execute_run(lease, text, requested, perspective)


async def _background_run(
    lease: AnalysisLease,
    text: str,
    requested: list[AnalysisType],
    perspective: str | None,
) -> None:
    """Run one analysis with nobody waiting; outcomes are persisted, not returned."""

    try:
        await _execute_run(lease, text, requested, perspective)
        logger.info("contract=%s run=%s background analysis finished", lease.contract_id, lease.run_id)
    except HTTPException as exc:
        logger.warning(
            "contract=%s run=%s background analysis ended with HTTP %s",
            lease.contract_id,
            lease.run_id,
            exc.status_code,
        )
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception(
            "contract=%s run=%s background analysis crashed",
            lease.contract_id,
            lease.run_id,
        )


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
    owner_id: OwnerId = None,
):
    """Start an analysis in the background and return immediately (202).

    Poll ``GET /analysis/{contract_id}/status`` for progress, then read the
    result from ``GET /analysis/{contract_id}``.
    """

    body = body or AnalysisJobRequest()
    oid = _object_id(contract_id)
    canonical_id = str(oid)
    requested = list(dict.fromkeys(body.types or list(AnalysisType)))

    if len(_background_tasks) >= get_settings().max_concurrent_jobs:
        raise HTTPException(
            status_code=503,
            detail="Too many analyses are running right now. Retry shortly.",
            headers={"Retry-After": "30"},
        )

    text = await _load_contract_text(oid, owner_id)

    try:
        lease = await _claim_analysis_lock(canonical_id, oid, owner_id=owner_id)
    except HTTPException:
        raise
    except PyMongoError as exc:
        raise _database_unavailable("Failed to claim the analysis lock", exc) from exc

    try:
        task = asyncio.create_task(
            _background_run(lease, text, requested, body.perspective),
            name=f"analysis-{canonical_id}-{lease.run_id}",
        )
    except BaseException:
        await _release_analysis_lock(lease, "processed" if lease.had_results else "failed")
        raise
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)

    status_url = f"/analysis/{canonical_id}/status"
    if response is not None:
        response.headers["Location"] = status_url
    return AnalysisJobAccepted(
        contract_id=canonical_id,
        requested_sections=requested,
        status_url=status_url,
        result_url=f"/analysis/{canonical_id}",
    )


async def shutdown_background_jobs(grace_period: float = 10.0) -> None:
    """Give running jobs a moment to finish, then cancel them (their leases are released)."""

    tasks = list(_background_tasks)
    if not tasks:
        return
    _, pending = await asyncio.wait(tasks, timeout=grace_period)
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


@router.get("/{contract_id}/status", response_model=AnalysisStatusPublic)
async def get_analysis_status(contract_id: str, owner_id: OwnerId = None):
    """Report whether an analysis is running, finished or failed."""

    oid = _object_id(contract_id)
    canonical_id = str(oid)

    try:
        contract = await get_contracts_collection().find_one(
            {"_id": oid, **owner_filter(owner_id)}, {"_id": 1}
        )
        if contract is None:
            raise HTTPException(status_code=404, detail="Contract not found.")

        analysis = get_analysis_collection()
        active = await find_active_analysis_lock(analysis, canonical_id)
        document = await analysis.find_one(
            {"contract_id": canonical_id},
            {"last_run": 1, "last_failure": 1},
        )
    except PyMongoError as exc:
        raise _database_unavailable("Failed to load analysis status", exc) from exc

    return AnalysisStatusPublic.from_document(
        canonical_id,
        document,
        in_progress=active is not None,
    )


@router.get("/{contract_id}", response_model=AnalysisPublic)
async def get_analysis(contract_id: str, owner_id: OwnerId = None):
    """Return the saved analysis for a contract using its canonical ID."""

    oid = _object_id(contract_id)
    canonical_id = str(oid)

    try:
        if owner_id:
            owned = await get_contracts_collection().find_one(
                {"_id": oid, **owner_filter(owner_id)}, {"_id": 1}
            )
            if owned is None:
                raise HTTPException(status_code=404, detail="Contract not found.")

        document = await get_analysis_collection().find_one(
            {"contract_id": canonical_id},
            {"_id": 0},
        )
    except PyMongoError as exc:
        raise _database_unavailable("Failed to load analysis", exc) from exc

    if document is None:
        raise HTTPException(
            status_code=404,
            detail="No analysis found for this contract.",
        )

    return AnalysisPublic.from_document(document)

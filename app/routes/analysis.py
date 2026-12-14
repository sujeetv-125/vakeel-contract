import asyncio
from dataclasses import dataclass
from datetime import datetime
import logging
from typing import Any
import uuid

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Query
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.database import get_analysis_collection, get_contracts_collection
from app.models import AnalysisPublic
from app.service.gemini_analyze import (
    ContractAnalysisError,
    InvalidContractInput,
    analyze_contract,
)
from app.service.schemas import AnalysisType, ContractAnalysis


router = APIRouter(
    prefix="/analysis",
    tags=["analysis"],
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

_LEASE_FIELD = "analysis_lease_expires_at"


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


def _object_id(contract_id: str) -> ObjectId:
    if not ObjectId.is_valid(contract_id):
        raise HTTPException(status_code=400, detail="Invalid contract ID.")
    return ObjectId(contract_id)


def _canonical_contract_id(contract_id: str) -> str:
    """Return the one canonical lowercase representation of a contract ID."""

    return str(_object_id(contract_id))


def _active_lease_expression(field: str = _LEASE_FIELD) -> dict[str, Any]:
    """MongoDB expression: a real date lease that has not expired yet."""

    reference = f"${field}"
    return {
        "$and": [
            {"$eq": [{"$type": reference}, "date"]},
            {"$gt": [reference, "$$NOW"]},
        ]
    }


def _expired_or_missing_lease_expression(
    field: str = _LEASE_FIELD,
) -> dict[str, Any]:
    """MongoDB expression: no lease, a null lease, or an expired date lease."""

    reference = f"${field}"
    return {
        "$or": [
            {"$eq": [{"$ifNull": [reference, None]}, None]},
            {
                "$and": [
                    {"$eq": [{"$type": reference}, "date"]},
                    {"$lte": [reference, "$$NOW"]},
                ]
            },
        ]
    }


def _legacy_lease_expression(field: str = _LEASE_FIELD) -> dict[str, Any]:
    """MongoDB expression: the lease is absent, null, or not a date."""

    reference = f"${field}"
    return {
        "$or": [
            {"$eq": [{"$ifNull": [reference, None]}, None]},
            {"$ne": [{"$type": reference}, "date"]},
        ]
    }


def _lease_deadline_expression() -> dict[str, Any]:
    """MongoDB aggregation expression for ``now + lease duration``."""

    return {"$add": ["$$NOW", ANALYSIS_LEASE_MILLISECONDS]}


async def _contract_lock_state(oid: ObjectId) -> str:
    """Classify the legacy lock mirror on the contract document server-side.

    The analysis document is authoritative for ownership.  This check keeps the
    old ``in_progress`` lock protection intact for records written by older
    versions and prevents an analysis from starting over a genuinely active
    legacy lease.  MongoDB evaluates the lease comparison with ``$$NOW``.
    """

    contracts = get_contracts_collection()
    contract = await contracts.find_one({"_id": oid}, {"_id": 1, "status": 1})
    if contract is None:
        return "missing"

    active = await contracts.find_one(
        {"_id": oid, "$expr": _active_lease_expression()},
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
                "$expr": _legacy_lease_expression(),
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

    available = _expired_or_missing_lease_expression()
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
                        _lease_deadline_expression(),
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
        state = await _contract_lock_state(oid)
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
                    "$expr": _active_lease_expression(),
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
                    "$expr": _active_lease_expression(),
                },
                [{"$set": {"analysis_lease_expires_at": _lease_deadline_expression()}}],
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
                [{"$set": {"analysis_lease_expires_at": _lease_deadline_expression()}}],
            )
        except PyMongoError:
            logger.exception(
                "contract=%s run=%s could not mirror the renewed lease",
                lease.contract_id,
                lease.run_id,
            )


async def _release_analysis_lock(lease: AnalysisLease, status: str) -> bool:
    """Release only this run/fence; never clear a newer run's lock."""

    try:
        result = await get_analysis_collection().update_one(
            {
                "contract_id": lease.contract_id,
                "analysis_run_id": lease.run_id,
                "analysis_fence": lease.fence,
            },
            {
                "$unset": {
                    "analysis_run_id": "",
                    "analysis_started_at": "",
                    "analysis_lease_expires_at": "",
                }
            },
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
                "$expr": _active_lease_expression(),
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


@router.post("/analyze/{contract_id}", response_model=AnalysisPublic)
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
):
    """Analyze an uploaded contract with Gemini and save the result."""

    oid = _object_id(contract_id)
    canonical_id = str(oid)
    requested = list(dict.fromkeys(types or list(AnalysisType)))

    # 1. Load the contract using the parsed ObjectId; the canonical string is
    #    used for every analysis collection key and log identifier.
    try:
        contract = await get_contracts_collection().find_one(
            {"_id": oid}, {"text_content": 1}
        )
    except PyMongoError as exc:
        raise _database_unavailable("Failed to load contract", exc) from exc

    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found.")

    text = contract.get("text_content")
    if not text:
        raise HTTPException(status_code=400, detail="Contract has no text content.")

    # 2. Claim an atomic, fenced lease in the analysis document.
    try:
        lease = await _claim_analysis_lock(canonical_id, oid)
    except HTTPException:
        raise
    except PyMongoError as exc:
        raise _database_unavailable("Failed to claim the analysis lock", exc) from exc

    renewal_task = asyncio.create_task(_renew_analysis_lock(lease))
    release_status = "failed"

    try:
        # 3. Run Gemini (can take a while on the free tier: requests are paced).
        try:
            result = await analyze_contract(
                canonical_id, text, requested, perspective=perspective
            )
        except InvalidContractInput as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        except ContractAnalysisError as exc:
            raise HTTPException(
                status_code=502,
                detail={"message": str(exc), "errors": exc.errors_by_analysis},
            )

        # 4. Persist this run's sections atomically.  If another run acquired
        #    ownership (new run ID/fence, expired lease), this write is rejected
        #    by MongoDB itself and returns no document.
        try:
            document = await _save_analysis(lease, result, requested)
        except AnalysisLeaseLost:
            logger.warning(
                "contract=%s run=%s lost ownership before persistence; results discarded",
                canonical_id,
                lease.run_id,
            )
            raise HTTPException(
                status_code=409,
                detail=(
                    "This analysis lost its lease before the results could be "
                    "saved; the results were discarded."
                ),
            )
        except AnalysisPersistenceError:
            raise HTTPException(
                status_code=503,
                detail="Analysis finished but could not be saved.",
            )

        release_status = "processed"
        # Make the public status correct even if the final lock release has a
        # transient failure.  The lease fields are cleared below.
        await _mark_contract_status(lease, "processed")
        return AnalysisPublic.from_document(document)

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
                    canonical_id,
                    lease.run_id,
                )
        finally:
            try:
                await _release_analysis_lock(lease, release_status)
            except Exception:  # releases are best-effort; the lease expires
                logger.exception(
                    "contract=%s run=%s failed to release the analysis lock",
                    canonical_id,
                    lease.run_id,
                )


@router.get("/{contract_id}", response_model=AnalysisPublic)
async def get_analysis(contract_id: str):
    """Return the saved analysis for a contract using its canonical ID."""

    canonical_id = _canonical_contract_id(contract_id)

    try:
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

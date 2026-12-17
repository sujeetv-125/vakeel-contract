"""MongoDB repository for the ``analysis`` collection and fenced leases."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import logging
from typing import Any
import uuid

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.database import (
    active_lease_expression,
    find_active_analysis_lock,
    get_analysis_collection,
    lease_deadline_expression,
    stale_lease_expression,
)
from app.repository import analysis_runs as analysis_runs_repo
from app.repository import contracts as contracts_repo
from app.service.errors import (
    AnalysisConflictError,
    AnalysisLeaseLost,
    AnalysisPersistenceError,
    ContractNotFoundError,
    DatabaseUnavailableError,
)
from app.service.schemas import AnalysisType, ContractAnalysis


logger = logging.getLogger(__name__)

ANALYSIS_LEASE_SECONDS = 120
ANALYSIS_LEASE_MILLISECONDS = ANALYSIS_LEASE_SECONDS * 1000

_RESULT_SECTIONS = tuple(analysis_type.value for analysis_type in AnalysisType)


@dataclass(frozen=True)
class AnalysisLease:
    """A fencing lease stored solely in the authoritative ``analysis`` document."""

    oid: ObjectId
    contract_id: str
    run_id: str
    fence: int
    # True when earlier results already exist, so a failed re-run keeps status "processed".
    had_results: bool = False


@dataclass(frozen=True)
class DeleteLock:
    """Short-lived exclusive fence acquired before deleting a contract and its analysis."""

    contract_id: str
    run_id: str
    fence: int


def has_analysis_results(document: dict[str, Any] | None) -> bool:
    """Return True only when ``document`` holds persisted analysis data (not a bare lease shell)."""

    if not isinstance(document, dict):
        return False
    if any(isinstance(document.get(section), dict) for section in _RESULT_SECTIONS):
        return True
    if document.get("status") is not None:
        return True
    if isinstance(document.get("last_run"), dict):
        return True
    return False


def _claim_update_pipeline(run_id: str) -> list[dict[str, Any]]:
    """Build an atomic, server-time (``$$NOW``) lease acquisition pipeline."""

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


async def _set_contract_status_best_effort(lease: AnalysisLease, status: str) -> None:
    """Mirror only the public ``status`` field onto ``contracts``."""

    try:
        await contracts_repo.set_status(lease.oid, status)
    except PyMongoError:
        logger.exception(
            "contract=%s run=%s could not update contract status mirror to %s",
            lease.contract_id,
            lease.run_id,
            status,
        )


async def claim_lease(
    oid: ObjectId,
    *,
    owner_id: str | None = None,
) -> AnalysisLease:
    """Atomically claim a fenced lease in ``analysis`` and set contract status."""

    canonical_id = str(oid)
    try:
        exists = await contracts_repo.exists_for_owner(oid, owner_id)
    except PyMongoError as exc:
        logger.error("Failed to verify contract before claiming lease: %s", exc.__class__.__name__)
        raise DatabaseUnavailableError("The analysis service is temporarily unavailable.") from exc

    if not exists:
        raise ContractNotFoundError("Contract not found.")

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
            continue
        except PyMongoError as exc:
            logger.error("Failed to claim the analysis lease: %s", exc.__class__.__name__)
            raise DatabaseUnavailableError("The analysis service is temporarily unavailable.") from exc

        if document is not None:
            if document.get("analysis_run_id") != run_id:
                raise AnalysisConflictError("This contract is already being analyzed.")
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
            await _set_contract_status_best_effort(lease, "in_progress")
            return lease

        try:
            active = await find_active_analysis_lock(analysis, canonical_id)
        except PyMongoError as exc:
            logger.error("Failed to diagnose the analysis lease: %s", exc.__class__.__name__)
            raise DatabaseUnavailableError("The analysis service is temporarily unavailable.") from exc

        if active is not None:
            raise AnalysisConflictError("This contract is already being analyzed.")

    raise AnalysisConflictError("This contract is already being analyzed.")


async def claim_delete_lock(contract_id: str) -> DeleteLock:
    """Atomically acquire an exclusive fence before deleting a contract.

    Prevents a concurrent ``claim_lease`` from starting an analysis between the
    active-lease check and document deletion (eliminating the TOCTOU window).
    """

    analysis = get_analysis_collection()
    run_id = f"delete-{uuid.uuid4().hex}"
    claim_update = _claim_update_pipeline(run_id)

    for _ in range(3):
        try:
            document = await analysis.find_one_and_update(
                {"contract_id": contract_id},
                claim_update,
                upsert=True,
                return_document=ReturnDocument.AFTER,
            )
        except DuplicateKeyError:
            continue

        if document is not None:
            if document.get("analysis_run_id") != run_id:
                raise AnalysisConflictError(
                    "This contract is being analyzed; try again when it finishes."
                )
            return DeleteLock(
                contract_id=contract_id,
                run_id=run_id,
                fence=int(document.get("analysis_fence") or 1),
            )

        active = await find_active_analysis_lock(analysis, contract_id)
        if active is not None:
            raise AnalysisConflictError(
                "This contract is being analyzed; try again when it finishes."
            )

    raise AnalysisConflictError(
        "This contract is being analyzed; try again when it finishes."
    )


async def delete_with_lock(lock: DeleteLock) -> bool:
    """Delete the analysis document only while holding the matching delete fence."""

    result = await get_analysis_collection().delete_one(
        {
            "contract_id": lock.contract_id,
            "analysis_run_id": lock.run_id,
            "analysis_fence": lock.fence,
        }
    )
    return result.deleted_count > 0


async def release_delete_lock(lock: DeleteLock) -> None:
    """Best-effort rollback of a delete fence if contract deletion itself fails."""

    try:
        await get_analysis_collection().update_one(
            {
                "contract_id": lock.contract_id,
                "analysis_run_id": lock.run_id,
                "analysis_fence": lock.fence,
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
            "contract=%s run=%s failed to roll back delete lock",
            lock.contract_id,
            lock.run_id,
        )


async def renew_lease_once(lease: AnalysisLease) -> bool:
    """Extend the authoritative lease in ``analysis``. Returns False if ownership was lost."""

    result = await get_analysis_collection().update_one(
        {
            "contract_id": lease.contract_id,
            "analysis_run_id": lease.run_id,
            "analysis_fence": lease.fence,
            "$expr": active_lease_expression(),
        },
        [
            {
                "$set": {
                    "analysis_lease_expires_at": lease_deadline_expression(
                        ANALYSIS_LEASE_MILLISECONDS
                    )
                }
            }
        ],
    )
    return result.matched_count > 0


def build_failure_document(
    message: str,
    errors: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Sanitized description of a failed run, stored atomically with lease release."""

    return {
        "message": message,
        "errors": {str(key): str(value) for key, value in (errors or {}).items()},
        "occurred_at": datetime.now(timezone.utc),
    }


async def release_lease(
    lease: AnalysisLease,
    status: str,
    failure: dict[str, Any] | None = None,
) -> bool:
    """Release only this run/fence in ``analysis`` and mirror ``status`` on ``contracts``."""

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

    await _set_contract_status_best_effort(lease, status)
    return True


def build_analysis_update(
    lease: AnalysisLease,
    result: ContractAnalysis,
    requested: list[AnalysisType],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build the section merge, per-section provenance, and run metadata."""

    document = result.model_dump(mode="json")
    requested_values = [analysis_type.value for analysis_type in requested]
    requested_set = set(requested_values)

    run_errors = {
        section: str(message)
        for section, message in (document.get("errors") or {}).items()
        if section in requested_set
    }

    engine_name = document.get("engine") or "gemini"
    engine_version = document.get("engine_version") or document.get("prompt_version")
    perspective = document.get("perspective")

    set_fields: dict[str, Any] = {
        "engine": engine_name,
        "engine_version": engine_version,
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
            "engine": engine_name,
            "engine_version": engine_version,
            "model": document["model"],
            "perspective": perspective,
            "analyzed_at": document["analyzed_at"],
            "duration_seconds": document["duration_seconds"],
            "errors": run_errors,
            "usage": document["usage"],
            "prompt_version": document.get("prompt_version"),
        },
    }
    # Preserve stored risk perspective when a later partial run does not re-run risks.
    if AnalysisType.RISKS in requested and document.get("risks") is not None:
        set_fields["perspective"] = perspective

    unset_fields: dict[str, str] = {}

    raw_section_meta = document.get("section_meta") or {}
    for analysis_type in requested:
        section = analysis_type.value
        value = document.get(section)
        if value is not None:
            set_fields[section] = value
            set_fields[f"section_updated_at.{section}"] = document["analyzed_at"]
            meta = raw_section_meta.get(section) or {
                "engine": engine_name,
                "model": document["model"],
                "version": engine_version,
                "analyzed_at": document["analyzed_at"],
                "perspective": perspective if analysis_type is AnalysisType.RISKS else None,
            }
            set_fields[f"section_meta.{section}"] = meta
            unset_fields[f"errors.{section}"] = ""
        else:
            set_fields[f"errors.{section}"] = run_errors.get(
                section, "Analysis did not return a usable result."
            )

    if AnalysisType.CLAUSES in requested and document.get("clauses") is not None:
        set_fields["warnings"] = document.get("warnings", [])
    elif document.get("warnings"):
        set_fields["warnings"] = document["warnings"]

    return set_fields, unset_fields


async def save_analysis(
    lease: AnalysisLease,
    result: ContractAnalysis,
    requested: list[AnalysisType],
) -> dict[str, Any]:
    """Atomically persist results only while this run still owns the lease."""

    set_fields, unset_fields = build_analysis_update(lease, result, requested)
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
        raise AnalysisPersistenceError("The analysis results could not be saved.") from exc

    if document is None:
        raise AnalysisLeaseLost(
            "The analysis lease was lost before the results could be saved."
        )
    await analysis_runs_repo.record_run(
        run_id=lease.run_id,
        fence=lease.fence,
        contract_id=lease.contract_id,
        result=result,
        requested=requested,
    )

    return document


async def has_active_lease(contract_id: str) -> bool:
    return (await find_active_analysis_lock(get_analysis_collection(), contract_id)) is not None


async def find_status_document(contract_id: str) -> dict[str, Any] | None:
    return await get_analysis_collection().find_one(
        {"contract_id": contract_id},
        {"last_run": 1, "last_failure": 1},
    )


async def find_analysis_document(contract_id: str) -> dict[str, Any] | None:
    return await get_analysis_collection().find_one(
        {"contract_id": contract_id},
        {"_id": 0},
    )


async def delete_by_contract_id(contract_id: str) -> None:
    await get_analysis_collection().delete_one({"contract_id": contract_id})

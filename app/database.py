from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from bson import ObjectId
from pymongo import ASCENDING, DESCENDING, AsyncMongoClient
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.errors import DuplicateKeyError, OperationFailure, PyMongoError

from app.config import get_settings


logger = logging.getLogger(__name__)

# Retained for backwards compatibility; the database name comes from MONGODB_DB.
DATABASE_NAME = "mydb"

client: AsyncMongoClient | None = None
db = None

contracts_collection: AsyncCollection | None = None
analysis_collection: AsyncCollection | None = None
analysis_runs_collection: AsyncCollection | None = None

ANALYSIS_INDEX_NAME = "analysis_contract_id_unique"
ANALYSIS_RUNS_RUN_ID_INDEX = "analysis_runs_run_id_unique"
ANALYSIS_RUNS_CONTRACT_TIME_INDEX = "analysis_runs_contract_analyzed_at"
CONTRACTS_CREATED_AT_INDEX = "contracts_created_at"
CONTRACTS_SHA256_INDEX = "contracts_sha256"
CONTRACTS_OWNER_CREATED_AT_INDEX = "contracts_owner_created_at"
CONTRACTS_OWNER_SHA256_INDEX = "contracts_owner_sha256"
LEGACY_FILENAME_INDEX_NAME = "filename_1"

LEASE_FIELD = "analysis_lease_expires_at"
_RESULT_SECTIONS = ("general", "clauses", "risks", "summary")


def active_lease_expression(field: str = LEASE_FIELD) -> dict[str, Any]:
    """MongoDB expression: a real date lease that has not expired yet."""

    reference = f"${field}"
    return {
        "$and": [
            {"$eq": [{"$type": reference}, "date"]},
            {"$gt": [reference, "$$NOW"]},
        ]
    }


def expired_lease_expression(field: str = LEASE_FIELD) -> dict[str, Any]:
    """MongoDB expression: a real date lease whose deadline has passed."""

    reference = f"${field}"
    return {
        "$and": [
            {"$eq": [{"$type": reference}, "date"]},
            {"$lte": [reference, "$$NOW"]},
        ]
    }


def stale_lease_expression(field: str = LEASE_FIELD) -> dict[str, Any]:
    """MongoDB expression: missing, null, or expired date lease."""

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


class AnalysisIndexError(RuntimeError):
    """Startup cannot safely continue without an unconditional unique index."""


@dataclass(frozen=True)
class IndexReport:
    unique_analysis_index: bool = False
    duplicate_contract_ids: list[str] = field(default_factory=list)
    dropped_filename_index: bool = False
    error: str | None = None


@dataclass(frozen=True)
class LockRecoveryReport:
    recovered: int = 0
    active_leases: int = 0


@dataclass(frozen=True)
class AnalysisIdIssue:
    document_id: str
    contract_id: str | None
    canonical_id: str | None
    reason: str


@dataclass(frozen=True)
class AnalysisContractIdReport:
    """Preflight report for legacy mixed-case or invalid analysis IDs."""

    canonical: int = 0
    non_canonical: list[AnalysisIdIssue] = field(default_factory=list)
    collisions: list[AnalysisIdIssue] = field(default_factory=list)
    missing_or_invalid: list[AnalysisIdIssue] = field(default_factory=list)
    normalized: list[AnalysisIdIssue] = field(default_factory=list)
    failed: list[AnalysisIdIssue] = field(default_factory=list)

    @property
    def safe_to_normalize(self) -> bool:
        return bool(self.non_canonical) and not self.collisions

    @property
    def needs_manual_review(self) -> bool:
        return bool(self.collisions or self.missing_or_invalid)


def lease_deadline_expression(lease_milliseconds: int) -> dict[str, Any]:
    """MongoDB aggregation expression for ``now + lease duration`` (server time)."""

    return {"$add": ["$$NOW", lease_milliseconds]}


def get_contracts_collection() -> AsyncCollection:
    if contracts_collection is None:
        raise RuntimeError("Database is not initialized.")
    return contracts_collection


def get_analysis_collection() -> AsyncCollection:
    if analysis_collection is None:
        raise RuntimeError("Database is not initialized.")
    return analysis_collection


def get_analysis_runs_collection() -> AsyncCollection:
    if analysis_runs_collection is None:
        raise RuntimeError("Database is not initialized.")
    return analysis_runs_collection


def get_analysis_runs_collection_optional() -> AsyncCollection | None:
    return analysis_runs_collection


async def ensure_analysis_runs_indexes(analysis_runs: AsyncCollection) -> None:
    """Create indexes for the immutable ``analysis_runs`` audit history collection."""

    await analysis_runs.create_index(
        [("run_id", ASCENDING)],
        unique=True,
        name=ANALYSIS_RUNS_RUN_ID_INDEX,
    )
    await analysis_runs.create_index(
        [("contract_id", ASCENDING), ("analyzed_at", DESCENDING)],
        name=ANALYSIS_RUNS_CONTRACT_TIME_INDEX,
    )


async def init_db() -> None:
    """Validate settings, connect to MongoDB and prepare indexes/locks."""

    global client, db, contracts_collection, analysis_collection, analysis_runs_collection

    settings = get_settings()

    mongo_client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(
        settings.mongodb_uri_value,
        serverSelectionTimeoutMS=5000,
        connectTimeoutMS=5000,
        socketTimeoutMS=30000,
        tz_aware=True,
    )

    try:
        await mongo_client.admin.command("ping")

        database = mongo_client[settings.mongodb_database]
        contracts = database["contracts"]
        analysis = database["analysis"]

        index_report = await ensure_indexes(contracts, analysis)
        if not index_report.unique_analysis_index:
            duplicates = ", ".join(index_report.duplicate_contract_ids) or "<unknown>"
            raise AnalysisIndexError(
                "Refusing to start: the analysis collection does not have an "
                "unconditional unique index on contract_id. Analysis upserts "
                "would be ambiguous. Inspect and manually resolve duplicate "
                f"analysis documents for: {duplicates}. No data was deleted or "
                "merged automatically."
            )

        analysis_runs = database["analysis_runs"]
        await ensure_analysis_runs_indexes(analysis_runs)

        id_report = await preflight_analysis_contract_ids(analysis)
        if id_report.non_canonical or id_report.missing_or_invalid:
            logger.warning(
                "Analysis contract ID preflight: non_canonical=%d collisions=%d "
                "missing_or_invalid=%d. New writes use canonical lowercase "
                "ObjectId strings. Run the documented migration before relying "
                "on analysis reads for legacy records.",
                len(id_report.non_canonical),
                len(id_report.collisions),
                len(id_report.missing_or_invalid),
            )

        recovery_report = await recover_stale_analysis_locks(contracts, analysis)

    except BaseException:
        await mongo_client.close()
        raise

    client = mongo_client
    db = database
    contracts_collection = contracts
    analysis_collection = analysis
    analysis_runs_collection = analysis_runs

    logger.info(
        "MongoDB connected: unique_analysis_index=%s duplicate_contract_ids=%d "
        "recovered_locks=%d active_leases=%d",
        index_report.unique_analysis_index,
        len(index_report.duplicate_contract_ids),
        recovery_report.recovered,
        recovery_report.active_leases,
    )


async def ping_db() -> bool:
    """Return True when MongoDB answers a ping (used by the readiness probe)."""

    if client is None:
        return False
    try:
        await client.admin.command("ping")
    except PyMongoError:
        return False
    return True


async def close_db() -> None:
    """Close the MongoDB client."""

    global client, db, contracts_collection, analysis_collection, analysis_runs_collection

    if client is not None:
        await client.close()

    client = None
    db = None
    contracts_collection = None
    analysis_collection = None
    analysis_runs_collection = None


def _single_field_index(info: dict[str, Any], column: str) -> bool:
    key = [tuple(part) for part in (info.get("key") or [])]
    return len(key) == 1 and key[0][0] == column


def _is_expected_legacy_filename_index(name: str, info: dict[str, Any]) -> bool:
    """Return True only for the exact obsolete default filename_1 index."""

    if name != LEGACY_FILENAME_INDEX_NAME:
        return False
    key = [tuple(part) for part in (info.get("key") or [])]
    if key != [("filename", 1)]:
        return False
    if info.get("unique") or info.get("sparse"):
        return False
    if "partialFilterExpression" in info or "collation" in info:
        return False
    if info.get("expireAfterSeconds") is not None or info.get("hidden"):
        return False
    if info.get("weights") or info.get("wildcardProjection"):
        return False
    return True


def _is_unconditional_unique_analysis_index(info: dict[str, Any]) -> bool:
    """A unique contract_id index that covers every analysis document."""

    if not _single_field_index(info, "contract_id"):
        return False
    if not info.get("unique"):
        return False
    if "partialFilterExpression" in info or info.get("sparse"):
        return False
    return True


async def _drop_index_if_exists(collection: AsyncCollection, name: str) -> None:
    """Drop an index, tolerating a concurrent startup that already dropped it."""

    try:
        await collection.drop_index(name)
    except OperationFailure as exc:
        if exc.code != 27:  # IndexNotFound
            raise


async def _find_duplicate_contract_ids(
    analysis: AsyncCollection,
    limit: int = 100,
) -> list[str]:
    """Return contract_id values that have more than one analysis document."""

    pipeline: list[dict[str, Any]] = [
        {"$group": {"_id": "$contract_id", "count": {"$sum": 1}}},
        {"$match": {"count": {"$gt": 1}}},
        {"$limit": limit},
    ]
    cursor = await analysis.aggregate(pipeline)
    rows = await cursor.to_list(length=limit)

    duplicates: list[str] = []
    for row in rows:
        value = row.get("_id")
        duplicates.append("<missing>" if value is None else str(value))
    return duplicates


def _canonical_object_id(value: Any) -> str | None:
    if not isinstance(value, str) or not ObjectId.is_valid(value):
        return None
    return str(ObjectId(value))


async def preflight_analysis_contract_ids(
    analysis: AsyncCollection,
) -> AnalysisContractIdReport:
    """Inspect existing analysis keys without changing any document."""

    canonical_count = 0
    non_canonical: list[AnalysisIdIssue] = []
    missing_or_invalid: list[AnalysisIdIssue] = []
    by_canonical: dict[str, list[AnalysisIdIssue]] = {}

    cursor = analysis.find({}, {"_id": 1, "contract_id": 1})
    async for document in cursor:
        document_id = str(document.get("_id"))
        raw_value = document.get("contract_id", None)
        canonical = _canonical_object_id(raw_value)

        if canonical is None:
            reason = "missing contract_id" if raw_value is None else "invalid ObjectId string"
            missing_or_invalid.append(
                AnalysisIdIssue(
                    document_id=document_id,
                    contract_id=None if raw_value is None else str(raw_value),
                    canonical_id=None,
                    reason=reason,
                )
            )
            continue

        issue = AnalysisIdIssue(
            document_id=document_id,
            contract_id=str(raw_value),
            canonical_id=canonical,
            reason="non-canonical ObjectId string" if raw_value != canonical else "canonical",
        )
        by_canonical.setdefault(canonical, []).append(issue)

        if raw_value == canonical:
            canonical_count += 1
        else:
            non_canonical.append(issue)

    collisions: list[AnalysisIdIssue] = []
    for canonical, issues in by_canonical.items():
        if len(issues) > 1:
            for issue in issues:
                collisions.append(
                    AnalysisIdIssue(
                        document_id=issue.document_id,
                        contract_id=issue.contract_id,
                        canonical_id=canonical,
                        reason="collision after canonicalization",
                    )
                )

    return AnalysisContractIdReport(
        canonical=canonical_count,
        non_canonical=non_canonical,
        collisions=collisions,
        missing_or_invalid=missing_or_invalid,
    )


async def normalize_analysis_contract_ids(
    analysis: AsyncCollection,
    *,
    apply: bool = False,
) -> AnalysisContractIdReport:
    """Normalize only safely unique mixed-case analysis IDs."""

    report = await preflight_analysis_contract_ids(analysis)
    if not apply:
        return report

    collision_targets = {
        issue.canonical_id for issue in report.collisions if issue.canonical_id
    }
    normalized: list[AnalysisIdIssue] = []
    failed: list[AnalysisIdIssue] = []

    for issue in report.non_canonical:
        if issue.canonical_id in collision_targets:
            continue
        try:
            result = await analysis.update_one(
                {
                    "_id": ObjectId(issue.document_id),
                    "contract_id": issue.contract_id,
                },
                {"$set": {"contract_id": issue.canonical_id}},
            )
            updated = result.modified_count == 1
        except DuplicateKeyError:
            updated = False
        except PyMongoError as exc:
            logger.exception("Failed to normalize analysis contract ID")
            failed.append(
                AnalysisIdIssue(
                    document_id=issue.document_id,
                    contract_id=issue.contract_id,
                    canonical_id=issue.canonical_id,
                    reason=f"database error: {exc.__class__.__name__}",
                )
            )
            continue

        if updated:
            normalized.append(issue)
        else:
            failed.append(
                AnalysisIdIssue(
                    document_id=issue.document_id,
                    contract_id=issue.contract_id,
                    canonical_id=issue.canonical_id,
                    reason="update did not apply safely (possible collision)",
                )
            )

    return AnalysisContractIdReport(
        canonical=report.canonical,
        non_canonical=report.non_canonical,
        collisions=report.collisions,
        missing_or_invalid=report.missing_or_invalid,
        normalized=normalized,
        failed=failed,
    )


async def ensure_indexes(
    contracts: AsyncCollection,
    analysis: AsyncCollection,
) -> IndexReport:
    """Create required indexes without risking unsafe analysis writes."""

    contract_indexes = await contracts.index_information()

    dropped_filename = False
    for name, info in contract_indexes.items():
        if _is_expected_legacy_filename_index(name, info):
            await _drop_index_if_exists(contracts, name)
            dropped_filename = True

    existing_owner_sha = contract_indexes.get(CONTRACTS_OWNER_SHA256_INDEX)
    if existing_owner_sha is not None and not existing_owner_sha.get("unique"):
        await _drop_index_if_exists(contracts, CONTRACTS_OWNER_SHA256_INDEX)

    await contracts.create_index(
        [("created_at", DESCENDING)],
        name=CONTRACTS_CREATED_AT_INDEX,
    )
    await contracts.create_index(
        [("sha256", ASCENDING)],
        name=CONTRACTS_SHA256_INDEX,
    )
    await contracts.create_index(
        [("owner_id", ASCENDING), ("created_at", DESCENDING)],
        name=CONTRACTS_OWNER_CREATED_AT_INDEX,
    )
    await contracts.create_index(
        [("owner_id", ASCENDING), ("sha256", ASCENDING)],
        unique=True,
        partialFilterExpression={"sha256": {"$type": "string"}},
        name=CONTRACTS_OWNER_SHA256_INDEX,
    )

    analysis_indexes = await analysis.index_information()
    if any(
        _is_unconditional_unique_analysis_index(info)
        for info in analysis_indexes.values()
    ):
        return IndexReport(
            unique_analysis_index=True,
            dropped_filename_index=dropped_filename,
        )

    duplicate_ids = await _find_duplicate_contract_ids(analysis)
    if duplicate_ids:
        logger.error(
            "Duplicate analysis documents found for contract_id(s): %s. "
            "The unique index %s on analysis.contract_id was NOT created. "
            "Back up the analysis collection, decide which document to keep for "
            "each contract_id, and remove or merge the duplicates manually. "
            "No documents were changed automatically.",
            ", ".join(duplicate_ids),
            ANALYSIS_INDEX_NAME,
        )
        return IndexReport(
            unique_analysis_index=False,
            duplicate_contract_ids=duplicate_ids,
            dropped_filename_index=dropped_filename,
            error="duplicate analysis documents",
        )

    for name, info in analysis_indexes.items():
        if name == "_id_" or name == ANALYSIS_INDEX_NAME:
            continue
        if (
            name == "contract_id_1"
            and _single_field_index(info, "contract_id")
            and not info.get("unique")
            and not info.get("sparse")
            and "partialFilterExpression" not in info
        ):
            await _drop_index_if_exists(analysis, name)

    try:
        await analysis.create_index(
            [("contract_id", ASCENDING)],
            unique=True,
            name=ANALYSIS_INDEX_NAME,
        )
    except DuplicateKeyError:
        duplicate_ids = await _find_duplicate_contract_ids(analysis)
        logger.error(
            "The unique index on analysis.contract_id could not be created "
            "because duplicate contract_id values appeared during startup: %s. "
            "No documents were changed automatically; resolve the duplicates and "
            "restart the application.",
            ", ".join(duplicate_ids) or "<unknown>",
        )
        return IndexReport(
            unique_analysis_index=False,
            duplicate_contract_ids=duplicate_ids,
            dropped_filename_index=dropped_filename,
            error="duplicate analysis documents appeared during index creation",
        )
    except OperationFailure as exc:
        refreshed = await analysis.index_information()
        if any(
            _is_unconditional_unique_analysis_index(info)
            for info in refreshed.values()
        ):
            return IndexReport(
                unique_analysis_index=True,
                dropped_filename_index=dropped_filename,
            )
        logger.error(
            "Could not create the mandatory unique analysis index: %s. "
            "No analysis writes may proceed under this state.",
            exc,
        )
        return IndexReport(
            unique_analysis_index=False,
            dropped_filename_index=dropped_filename,
            error=f"index creation failed: {exc.__class__.__name__}",
        )

    return IndexReport(
        unique_analysis_index=True,
        dropped_filename_index=dropped_filename,
    )


async def find_active_analysis_lock(
    analysis: AsyncCollection,
    contract_id: str,
) -> dict[str, Any] | None:
    return await analysis.find_one(
        {
            "contract_id": contract_id,
            "$expr": active_lease_expression(),
        },
        {
            "_id": 1,
            "analysis_run_id": 1,
            "analysis_fence": 1,
            "analysis_started_at": 1,
            "analysis_lease_expires_at": 1,
        },
    )


async def recover_stale_analysis_locks(
    contracts: AsyncCollection,
    analysis: AsyncCollection,
) -> LockRecoveryReport:
    """Recover expired leases in ``analysis`` (single source of truth) and repair ``contracts.status``.

    The fencing counter in ``analysis`` is preserved so any stalled process from
    an older run cannot write or release after recovery.
    """

    recovered = 0

    stale_cursor = analysis.find(
        {
            "analysis_run_id": {"$exists": True},
            "$expr": stale_lease_expression(),
        },
        {
            "_id": 1,
            "contract_id": 1,
            "analysis_run_id": 1,
            "analysis_fence": 1,
        },
    )
    async for document in stale_cursor:
        result = await analysis.update_one(
            {
                "_id": document["_id"],
                "analysis_run_id": document.get("analysis_run_id"),
                "analysis_fence": document.get("analysis_fence"),
                "$expr": stale_lease_expression(),
            },
            {
                "$unset": {
                    "analysis_run_id": "",
                    "analysis_started_at": "",
                    "analysis_lease_expires_at": "",
                }
            },
        )
        recovered += result.modified_count

    contract_cursor = contracts.find(
        {"status": "in_progress"},
        {"_id": 1},
    )
    async for document in contract_cursor:
        oid = document["_id"]
        canonical_id = str(oid)

        active = await find_active_analysis_lock(analysis, canonical_id)
        if active is not None:
            continue

        existing = await analysis.find_one(
            {"contract_id": canonical_id},
            {section: 1 for section in _RESULT_SECTIONS},
        )
        had_results = bool(
            existing
            and any(isinstance(existing.get(section), dict) for section in _RESULT_SECTIONS)
        )
        next_status = "processed" if had_results else "failed"
        result = await contracts.update_one(
            {"_id": oid, "status": "in_progress"},
            {"$set": {"status": next_status}},
        )
        recovered += result.modified_count

    active_leases = await analysis.count_documents(
        {
            "analysis_run_id": {"$exists": True},
            "$expr": active_lease_expression(),
        }
    )

    if recovered:
        logger.info("Recovered %d expired analysis lease(s).", recovered)

    return LockRecoveryReport(
        recovered=recovered,
        active_leases=active_leases,
    )

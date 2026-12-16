"""Append-only MongoDB repository for immutable ``analysis_runs`` audit snapshots."""

from __future__ import annotations

import logging
from typing import Any

from pymongo.errors import PyMongoError

from app.database import (
    get_analysis_runs_collection,
    get_analysis_runs_collection_optional,
)
from app.service.schemas import AnalysisType, ContractAnalysis


logger = logging.getLogger(__name__)

_SUMMARY_PROJECTION: dict[str, int] = {
    "_id": 0,
    "general": 0,
    "clauses": 0,
    "risks": 0,
    "summary": 0,
    "section_meta": 0,
}


async def record_run(
    *,
    run_id: str,
    fence: int,
    contract_id: str,
    result: ContractAnalysis,
    requested: list[AnalysisType],
) -> None:
    """Append an immutable run snapshot (best-effort after the authoritative write)."""

    collection = get_analysis_runs_collection_optional()
    if collection is None:
        return

    dumped = result.model_dump(mode="json")
    snapshot: dict[str, Any] = {
        "run_id": run_id,
        "fence": fence,
        "contract_id": contract_id,
        "requested_sections": [t.value for t in requested],
        "engine": dumped.get("engine") or "gemini",
        "engine_version": dumped.get("engine_version") or dumped.get("prompt_version"),
        "model": dumped["model"],
        "perspective": dumped.get("perspective"),
        "status": dumped["status"],
        # Store as native UTC datetime so MongoDB sorts chronologically.
        "analyzed_at": result.analyzed_at,
        "duration_seconds": dumped["duration_seconds"],
        "usage": dumped["usage"],
        "prompt_version": dumped.get("prompt_version"),
        "errors": dumped.get("errors") or {},
        "warnings": dumped.get("warnings") or [],
        "general": dumped.get("general"),
        "clauses": dumped.get("clauses"),
        "risks": dumped.get("risks"),
        "summary": dumped.get("summary"),
        "section_meta": dumped.get("section_meta") or {},
    }

    try:
        await collection.insert_one(snapshot)
    except PyMongoError:
        logger.exception(
            "contract=%s run=%s failed to append immutable analysis_runs snapshot",
            contract_id,
            run_id,
        )


async def list_runs(
    contract_id: str,
    *,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    collection = get_analysis_runs_collection()
    query = {"contract_id": contract_id}
    total = await collection.count_documents(query)
    cursor = (
        collection.find(query, _SUMMARY_PROJECTION)
        .sort([("analyzed_at", -1), ("_id", -1)])
        .skip(offset)
        .limit(limit)
    )
    documents = [doc async for doc in cursor]
    return documents, total


async def find_run(
    contract_id: str,
    run_id: str,
) -> dict[str, Any] | None:
    return await get_analysis_runs_collection().find_one(
        {"contract_id": contract_id, "run_id": run_id},
        {"_id": 0},
    )


async def delete_by_contract_id(contract_id: str) -> None:
    collection = get_analysis_runs_collection_optional()
    if collection is None:
        return
    await collection.delete_many({"contract_id": contract_id})

"""MongoDB repository for the ``contracts`` collection."""

from __future__ import annotations

from typing import Any

from bson import ObjectId

from app.database import get_contracts_collection
from app.security import owner_filter


INTERNAL_CONTRACT_PROJECTION: dict[str, int] = {
    "text_content": 0,
    "page_offsets": 0,
    "file_path": 0,
    "stored_filename": 0,
    "owner_id": 0,
}


async def find_by_hash(
    sha256: str,
    owner_id: str | None = None,
) -> dict[str, Any] | None:
    query = {"sha256": sha256, **owner_filter(owner_id)}
    return await get_contracts_collection().find_one(
        query,
        INTERNAL_CONTRACT_PROJECTION,
    )


async def insert_contract(document: dict[str, Any]) -> ObjectId:
    result = await get_contracts_collection().insert_one(document)
    return result.inserted_id


async def list_contracts(
    *,
    owner_id: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    query = owner_filter(owner_id)
    collection = get_contracts_collection()
    total = await collection.count_documents(query)
    cursor = (
        collection.find(query, INTERNAL_CONTRACT_PROJECTION)
        .sort([("created_at", -1), ("_id", -1)])
        .skip(offset)
        .limit(limit)
    )
    documents = [doc async for doc in cursor]
    return documents, total


async def find_public_by_id(
    oid: ObjectId,
    owner_id: str | None = None,
) -> dict[str, Any] | None:
    return await get_contracts_collection().find_one(
        {"_id": oid, **owner_filter(owner_id)},
        INTERNAL_CONTRACT_PROJECTION,
    )


async def find_content_by_id(
    oid: ObjectId,
    owner_id: str | None = None,
) -> dict[str, Any] | None:
    return await get_contracts_collection().find_one(
        {"_id": oid, **owner_filter(owner_id)},
        {"filename": 1, "text_content": 1, "page_offsets": 1},
    )


async def find_for_delete(
    oid: ObjectId,
    owner_id: str | None = None,
) -> dict[str, Any] | None:
    return await get_contracts_collection().find_one(
        {"_id": oid, **owner_filter(owner_id)},
        {"_id": 1, "file_path": 1},
    )


async def find_text_and_offsets(
    oid: ObjectId,
    owner_id: str | None = None,
) -> dict[str, Any] | None:
    return await get_contracts_collection().find_one(
        {"_id": oid, **owner_filter(owner_id)},
        {"text_content": 1, "page_offsets": 1},
    )


async def exists_for_owner(
    oid: ObjectId,
    owner_id: str | None = None,
) -> bool:
    doc = await get_contracts_collection().find_one(
        {"_id": oid, **owner_filter(owner_id)},
        {"_id": 1},
    )
    return doc is not None


async def set_status(oid: ObjectId, status: str) -> None:
    """Update only the public ``status`` mirror on the contract document."""

    await get_contracts_collection().update_one(
        {"_id": oid},
        {"$set": {"status": status}},
    )


async def delete_by_id(oid: ObjectId) -> None:
    await get_contracts_collection().delete_one({"_id": oid})

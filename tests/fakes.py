"""Small in-memory async MongoDB fakes used by the regression tests."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from app.service.engines.registry import EngineRegistry


MISSING = object()


def fake_registry(name: str = "gemini", version: str = "test") -> EngineRegistry:
    """Build a minimal EngineRegistry for direct route unit tests."""

    dummy_engine = SimpleNamespace(name=name, version=version)
    return EngineRegistry(engines={name: dummy_engine}, default_engine=name)  # type: ignore[dict-item]


def _normalized(value: Any) -> Any:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.timestamp()
    return value


def _field_value(document: dict, path: str) -> Any:
    current: Any = document
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return MISSING
        current = current[part]
    return current


def _mongo_type(value: Any) -> str:
    if value is MISSING:
        return "missing"
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, datetime):
        return "date"
    if isinstance(value, int):
        return "int" if -(2**31) <= value < 2**31 else "long"
    if isinstance(value, float):
        return "double"
    if isinstance(value, str):
        return "string"
    if isinstance(value, ObjectId):
        return "objectId"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _truthy(value: Any) -> bool:
    return not (value is MISSING or value is None or value is False or value == 0)


def _compare(op: str, left: Any, right: Any) -> bool:
    if left is MISSING or right is MISSING:
        if op == "$eq":
            return left is MISSING and right is MISSING
        if op == "$ne":
            return not (left is MISSING and right is MISSING)
        return False
    left_value = _normalized(left)
    right_value = _normalized(right)
    if op == "$eq":
        return left_value == right_value
    if op == "$ne":
        return left_value != right_value
    if op == "$gt":
        return left_value > right_value
    if op == "$gte":
        return left_value >= right_value
    if op == "$lt":
        return left_value < right_value
    if op == "$lte":
        return left_value <= right_value
    raise AssertionError(f"Unsupported comparison: {op}")


def _evaluate_expression(expression: Any, document: dict, now: datetime) -> Any:
    if isinstance(expression, str):
        if expression == "$$NOW":
            return now
        if expression.startswith("$"):
            return _field_value(document, expression[1:])
        return expression

    if isinstance(expression, list):
        return [_evaluate_expression(item, document, now) for item in expression]

    if isinstance(expression, dict):
        if expression and all(str(key).startswith("$") for key in expression):
            if len(expression) != 1:  # pragma: no cover - not used by the app
                raise AssertionError(f"Unsupported expression: {expression}")
            operand = next(iter(expression.values()))
            operator = next(iter(expression))

            if operator == "$literal":
                return deepcopy(operand)
            if operator == "$ifNull":
                first = _evaluate_expression(operand[0], document, now)
                if first is MISSING or first is None:
                    return _evaluate_expression(operand[1], document, now)
                return first
            if operator == "$type":
                return _mongo_type(_evaluate_expression(operand, document, now))
            if operator == "$add":
                values = [
                    _evaluate_expression(item, document, now) for item in operand
                ]
                if any(isinstance(item, datetime) for item in values):
                    base = next(item for item in values if isinstance(item, datetime))
                    offset = sum(
                        item for item in values if not isinstance(item, datetime)
                    )
                    return base + timedelta(milliseconds=offset)
                return sum(values)
            if operator == "$subtract":
                left, right = (
                    _evaluate_expression(item, document, now) for item in operand
                )
                if isinstance(left, datetime):
                    return left - timedelta(milliseconds=right)
                return left - right
            if operator in {"$eq", "$ne", "$gt", "$gte", "$lt", "$lte"}:
                left, right = (
                    _evaluate_expression(item, document, now) for item in operand
                )
                return _compare(operator, left, right)
            if operator == "$and":
                return all(
                    _truthy(_evaluate_expression(item, document, now))
                    for item in operand
                )
            if operator == "$or":
                return any(
                    _truthy(_evaluate_expression(item, document, now))
                    for item in operand
                )
            if operator == "$not":
                value = operand[0] if isinstance(operand, list) else operand
                return not _truthy(_evaluate_expression(value, document, now))
            if operator == "$cond":
                if isinstance(operand, list):
                    condition, when_true, when_false = operand
                else:  # pragma: no cover - the app uses the list form
                    condition = operand["if"]
                    when_true = operand["then"]
                    when_false = operand["else"]
                branch = (
                    when_true
                    if _truthy(_evaluate_expression(condition, document, now))
                    else when_false
                )
                return _evaluate_expression(branch, document, now)
            raise AssertionError(f"Unsupported test expression operator: {operator}")

        return {
            key: _evaluate_expression(value, document, now)
            for key, value in expression.items()
        }

    return expression


def _matches(document: dict, query: dict, now: datetime) -> bool:
    for key, condition in query.items():
        if key == "$or":
            if not any(_matches(document, part, now) for part in condition):
                return False
            continue
        if key == "$and":
            if not all(_matches(document, part, now) for part in condition):
                return False
            continue
        if key == "$expr":
            if not _truthy(_evaluate_expression(condition, document, now)):
                return False
            continue

        value = _field_value(document, key)

        if isinstance(condition, dict) and any(
            operand.startswith("$") for operand in condition
        ):
            for operand, expected in condition.items():
                if operand == "$lte":
                    if value is MISSING or not (
                        _normalized(value) <= _normalized(expected)
                    ):
                        return False
                elif operand == "$lt":
                    if value is MISSING or not (
                        _normalized(value) < _normalized(expected)
                    ):
                        return False
                elif operand == "$gt":
                    if value is MISSING or not (
                        _normalized(value) > _normalized(expected)
                    ):
                        return False
                elif operand == "$gte":
                    if value is MISSING or not (
                        _normalized(value) >= _normalized(expected)
                    ):
                        return False
                elif operand == "$ne":
                    if value is not MISSING and value == expected:
                        return False
                elif operand == "$exists":
                    if bool(expected) != (value is not MISSING):
                        return False
                elif operand == "$type":
                    if _mongo_type(value) != expected:
                        return False
                else:  # pragma: no cover - only the operators above are used
                    raise AssertionError(f"Unsupported test query operator: {operand}")
            continue

        if value is MISSING:
            if condition is None:
                continue
            return False
        if value != condition:
            return False
    return True


def _project(document: dict, projection: dict | None) -> dict:
    if not projection:
        return deepcopy(document)

    included = {
        key
        for key, value in projection.items()
        if value and key != "_id"
    }

    if included:
        result = {
            key: deepcopy(document[key])
            for key in included
            if key in document
        }
        if projection.get("_id") != 0 and "_id" in document:
            result["_id"] = document["_id"]
        return result

    result = deepcopy(document)
    for key, include in projection.items():
        if not include and key != "_id":
            result.pop(key, None)
    if projection.get("_id") == 0:
        result.pop("_id", None)
    return result


def _set_path(document: dict, path: str, value: Any) -> None:
    parts = path.split(".")
    target = document
    for part in parts[:-1]:
        child = target.get(part)
        if not isinstance(child, dict):
            child = {}
            target[part] = child
        target = child
    target[parts[-1]] = deepcopy(value)


def _unset_path(document: dict, path: str) -> None:
    parts = path.split(".")
    target = document
    for part in parts[:-1]:
        child = target.get(part)
        if not isinstance(child, dict):
            return
        target = child
    target.pop(parts[-1], None)


def _apply_pipeline(document: dict, pipeline: list[dict], now: datetime) -> None:
    for stage in pipeline:
        if len(stage) != 1:  # pragma: no cover - the app emits single stages
            raise AssertionError(f"Unsupported test pipeline stage: {stage}")
        operator, specification = next(iter(stage.items()))
        if operator in {"$set", "$addFields"}:
            values = {
                path: _evaluate_expression(expression, document, now)
                for path, expression in specification.items()
            }
            for path, value in values.items():
                if value is not MISSING:
                    _set_path(document, path, value)
        elif operator == "$unset":
            for path in specification:
                _unset_path(document, path)
        else:  # pragma: no cover - the app uses $set only
            raise AssertionError(f"Unsupported test pipeline operator: {operator}")


def _apply_update(document: dict, update: dict | list[dict], now: datetime) -> None:
    if isinstance(update, list):
        _apply_pipeline(document, update, now)
        return

    for key, value in (update.get("$set") or {}).items():
        _set_path(document, key, value)
    for key, value in (update.get("$inc") or {}).items():
        _set_path(document, key, (document.get(key) or 0) + value)
    for key in (update.get("$unset") or {}):
        _unset_path(document, key)


def _seed_document(query: dict) -> dict:
    """Mimic MongoDB's equality-field seed for an upsert."""

    seed: dict[str, Any] = {}
    for key, condition in query.items():
        if key.startswith("$"):
            continue
        if isinstance(condition, dict) and any(
            str(operand).startswith("$") for operand in condition
        ):
            continue
        seed[key] = deepcopy(condition)
    return seed


def _recorded_update(update: dict | list[dict]) -> dict:
    """Keep legacy dict inspection working when the app sends a pipeline."""

    if isinstance(update, list):
        return {"$pipeline": deepcopy(update)}
    return deepcopy(update)


class FakeUpdateResult:
    def __init__(
        self,
        matched_count: int,
        modified_count: int = 0,
        upserted_id: ObjectId | None = None,
    ):
        self.matched_count = matched_count
        self.modified_count = modified_count
        self.upserted_id = upserted_id


def _key_paths(info: dict) -> list[str]:
    return [str(part[0]) for part in (info.get("key") or [])]


def _check_unique(
    indexes: dict,
    document: dict,
    documents: list[dict],
    *,
    now: datetime,
    exclude: dict | None = None,
) -> None:
    for info in indexes.values():
        if not info.get("unique") or info.get("sparse"):
            continue
        partial = info.get("partialFilterExpression")
        if partial and not _matches(document, partial, now):
            continue
        paths = _key_paths(info)
        if not paths:
            continue
        values = [document.get(path, MISSING) for path in paths]
        for other in documents:
            if other is exclude:
                continue
            if partial and not _matches(other, partial, now):
                continue
            if all(
                other.get(path, MISSING) == value
                for path, value in zip(paths, values, strict=True)
            ):
                raise DuplicateKeyError("duplicate key")


class FakeDeleteResult:
    def __init__(self, deleted_count: int):
        self.deleted_count = deleted_count


class FakeInsertResult:
    def __init__(self, inserted_id: ObjectId):
        self.inserted_id = inserted_id


class FakeCursor:
    def __init__(self, documents: list[dict]):
        self._documents = list(documents)
        self._index = 0

    def sort(self, key, direction=-1):
        """Sort by one key, or by a list of ``(key, direction)`` pairs like PyMongo."""

        pairs = [(key, direction)] if isinstance(key, str) else list(key)
        for field_name, field_direction in reversed(pairs):
            self._documents.sort(
                key=lambda document, name=field_name: (
                    name in document,
                    _normalized(document.get(name)),
                ),
                reverse=field_direction == -1,
            )
        return self

    def skip(self, count: int):
        self._documents = self._documents[count:]
        return self

    def limit(self, count: int):
        if count:
            self._documents = self._documents[:count]
        return self

    def __aiter__(self):
        self._index = 0
        return self

    async def __anext__(self):
        if self._index >= len(self._documents):
            raise StopAsyncIteration
        document = self._documents[self._index]
        self._index += 1
        return document

    async def to_list(self, length=None):
        if length is None:
            return list(self._documents)
        return list(self._documents[:length])


class FakeCollection:
    def __init__(
        self,
        documents: list[dict] | None = None,
        index_information: dict | None = None,
        *,
        server_now: datetime | None = None,
    ):
        self.documents = [deepcopy(document) for document in (documents or [])]
        self.indexes = deepcopy(
            index_information or {"_id_": {"key": [("_id", 1)]}}
        )
        self.server_now = server_now
        self.update_calls: list[tuple[dict, dict, bool]] = []
        self.pipeline_update_calls: list[tuple[dict, list[dict], bool]] = []
        self.create_index_calls: list[tuple[Any, dict]] = []
        self.drop_index_calls: list[str] = []
        self.aggregate_calls: list[list[dict]] = []
        self._lock = asyncio.Lock()

    def _now(self) -> datetime:
        return self.server_now or datetime.now(timezone.utc)

    def _record_update(self, query: dict, update: dict | list[dict], upsert: bool):
        self.update_calls.append((deepcopy(query), _recorded_update(update), upsert))
        if isinstance(update, list):
            self.pipeline_update_calls.append(
                (deepcopy(query), deepcopy(update), upsert)
            )

    async def find_one(self, query: dict, projection: dict | None = None):
        async with self._lock:
            now = self._now()
            for document in self.documents:
                if _matches(document, query, now):
                    return _project(document, projection)
        return None

    def find(self, query: dict, projection: dict | None = None):
        now = self._now()
        matches = [
            _project(document, projection)
            for document in self.documents
            if _matches(document, query, now)
        ]
        return FakeCursor(matches)

    async def insert_one(self, document: dict):
        async with self._lock:
            now = self._now()
            stored = deepcopy(document)
            stored.setdefault("_id", ObjectId())
            _check_unique(self.indexes, stored, self.documents, now=now)
            self.documents.append(stored)
        return FakeInsertResult(stored["_id"])

    async def update_one(
        self,
        query: dict,
        update: dict | list[dict],
        upsert: bool = False,
    ):
        async with self._lock:
            now = self._now()
            self._record_update(query, update, upsert)

            for document in self.documents:
                if _matches(document, query, now):
                    before = deepcopy(document)
                    _apply_update(document, update, now)
                    try:
                        _check_unique(
                            self.indexes,
                            document,
                            self.documents,
                            now=now,
                            exclude=document,
                        )
                    except DuplicateKeyError:
                        document.clear()
                        document.update(before)
                        raise
                    return FakeUpdateResult(
                        1,
                        int(before != document),
                    )

            if not upsert:
                return FakeUpdateResult(0, 0)

            document = _seed_document(query)
            if isinstance(update, dict):
                document.update(
                    {
                        key: deepcopy(value)
                        for key, value in (update.get("$setOnInsert") or {}).items()
                    }
                )
            _apply_update(document, update, now)
            document.setdefault("_id", ObjectId())
            _check_unique(self.indexes, document, self.documents, now=now)
            self.documents.append(document)
            return FakeUpdateResult(0, 0, document["_id"])

    async def find_one_and_update(
        self,
        query: dict,
        update: dict | list[dict],
        *,
        upsert: bool = False,
        return_document: bool = False,
        **kwargs,
    ):
        async with self._lock:
            now = self._now()
            self._record_update(query, update, upsert)

            for document in self.documents:
                if _matches(document, query, now):
                    before = deepcopy(document)
                    _apply_update(document, update, now)
                    try:
                        _check_unique(
                            self.indexes,
                            document,
                            self.documents,
                            now=now,
                            exclude=document,
                        )
                    except DuplicateKeyError:
                        document.clear()
                        document.update(before)
                        raise
                    return deepcopy(document) if return_document else before

            if not upsert:
                return None

            document = _seed_document(query)
            if isinstance(update, dict):
                document.update(
                    {
                        key: deepcopy(value)
                        for key, value in (update.get("$setOnInsert") or {}).items()
                    }
                )
            _apply_update(document, update, now)
            document.setdefault("_id", ObjectId())
            _check_unique(self.indexes, document, self.documents, now=now)
            self.documents.append(document)
            return deepcopy(document) if return_document else None

    async def delete_one(self, query: dict):
        async with self._lock:
            now = self._now()
            for index, document in enumerate(self.documents):
                if _matches(document, query, now):
                    del self.documents[index]
                    return FakeDeleteResult(1)
        return FakeDeleteResult(0)

    async def delete_many(self, query: dict):
        async with self._lock:
            now = self._now()
            before = len(self.documents)
            self.documents = [
                document
                for document in self.documents
                if not _matches(document, query, now)
            ]
            return FakeDeleteResult(before - len(self.documents))

    async def count_documents(self, query: dict) -> int:
        async with self._lock:
            now = self._now()
            return sum(
                1 for document in self.documents if _matches(document, query, now)
            )

    async def aggregate(self, pipeline: list[dict]):
        self.aggregate_calls.append(deepcopy(pipeline))

        group = next(stage["$group"] for stage in pipeline if "$group" in stage)
        field = group["_id"].lstrip("$")

        counts: dict[Any, int] = {}
        for document in self.documents:
            value = document.get(field)
            counts[value] = counts.get(value, 0) + 1

        rows = [
            {"_id": key, "count": count}
            for key, count in counts.items()
        ]

        for stage in pipeline:
            if "$match" in stage:
                threshold = stage["$match"].get("count", {}).get("$gt")
                if threshold is not None:
                    rows = [row for row in rows if row["count"] > threshold]
            if "$limit" in stage:
                rows = rows[: stage["$limit"]]

        return FakeCursor(rows)

    async def index_information(self):
        return deepcopy(self.indexes)

    async def create_index(self, keys, **kwargs):
        name = kwargs.get("name") or "_".join(
            f"{key}_{direction}" for key, direction in keys
        )
        info: dict[str, Any] = {"key": [tuple(part) for part in keys]}
        if kwargs.get("unique"):
            info["unique"] = True
        if "partialFilterExpression" in kwargs:
            info["partialFilterExpression"] = deepcopy(
                kwargs["partialFilterExpression"]
            )
        self.indexes[name] = info
        self.create_index_calls.append((keys, dict(kwargs)))
        return name

    async def drop_index(self, name):
        self.drop_index_calls.append(name)
        self.indexes.pop(name, None)

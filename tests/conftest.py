"""Shared pytest fixtures: hermetic settings, fake MongoDB collections, ASGI client."""

from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from bson import ObjectId

import app.main as main_module
import app.ratelimit as ratelimit_module
import app.security as security_module
from app import database
from app.config import Settings, reset_settings_cache
from app.database import (
    ANALYSIS_INDEX_NAME,
    ANALYSIS_RUNS_RUN_ID_INDEX,
    CONTRACTS_OWNER_SHA256_INDEX,
)
from app.main import app as fastapi_app
from app.ratelimit import reset_rate_limits
from app.routes import analysis as analysis_routes
from app.service import analysis_service, contracts_service
from app.service.engines.registry import EngineRegistry
from tests.fakes import FakeCollection


API_KEY_A = "test-key-a-0123456789abcdef"
API_KEY_B = "test-key-b-0123456789abcdef"


@pytest.fixture(autouse=True)
def _hermetic_env(monkeypatch):
    """Prevent a developer's local .env or shell auth vars from leaking into tests."""

    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("MONGODB_URI", "mongodb://localhost:27017")
    monkeypatch.setenv("AUTH_ENABLED", "false")
    monkeypatch.delenv("API_KEYS", raising=False)
    reset_settings_cache()
    yield
    reset_settings_cache()


def build_settings(**overrides) -> Settings:
    values = {
        "MONGODB_URI": "mongodb://localhost:27017",
        "AUTH_ENABLED": False,
        "GEMINI_API_KEY": "test-gemini-key-0123456789",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture
def configure(monkeypatch):
    """Install a hermetic Settings object and EngineRegistry across the app."""

    def _configure(**overrides) -> Settings:
        settings = build_settings(**overrides)
        for module in (
            main_module,
            security_module,
            ratelimit_module,
            contracts_service,
            analysis_service,
            analysis_routes,
        ):
            monkeypatch.setattr(module, "get_settings", lambda: settings)
        fastapi_app.state.engine_registry = EngineRegistry.from_settings(settings)
        reset_rate_limits()
        analysis_service._reserved_jobs = 0
        return settings

    _configure()
    return _configure


@pytest.fixture
def db(monkeypatch):
    contracts = FakeCollection(
        index_information={
            "_id_": {"key": [("_id", 1)]},
            CONTRACTS_OWNER_SHA256_INDEX: {
                "key": [("owner_id", 1), ("sha256", 1)],
                "unique": True,
                "partialFilterExpression": {"sha256": {"$type": "string"}},
            },
        }
    )
    analysis = FakeCollection(
        index_information={
            "_id_": {"key": [("_id", 1)]},
            ANALYSIS_INDEX_NAME: {"key": [("contract_id", 1)], "unique": True},
        }
    )
    analysis_runs = FakeCollection(
        index_information={
            "_id_": {"key": [("_id", 1)]},
            ANALYSIS_RUNS_RUN_ID_INDEX: {"key": [("run_id", 1)], "unique": True},
        }
    )
    monkeypatch.setattr(database, "contracts_collection", contracts)
    monkeypatch.setattr(database, "analysis_collection", analysis)
    monkeypatch.setattr(database, "analysis_runs_collection", analysis_runs)
    return SimpleNamespace(
        contracts=contracts,
        analysis=analysis,
        analysis_runs=analysis_runs,
    )


@pytest.fixture
def upload_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(contracts_service, "UPLOAD_DIR", tmp_path)
    return tmp_path


@pytest_asyncio.fixture
async def client(configure, db, upload_dir):
    transport = httpx.ASGITransport(app=fastapi_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client
    await analysis_service.shutdown_background_jobs(grace_period=0)
    analysis_service._reserved_jobs = 0


def add_contract(
    db,
    *,
    owner_id=None,
    text="A sufficiently long contract body. " * 5,
    **extra,
) -> str:
    """Insert a contract document straight into the fake collection."""

    document = {
        "_id": ObjectId(),
        "filename": extra.pop("filename", "agreement.txt"),
        "size_bytes": len(text),
        "sha256": extra.pop("sha256", "a" * 64),
        "text_content": text,
        "status": extra.pop("status", "uploaded"),
        "created_at": extra.pop("created_at", None),
        **extra,
    }
    if document["created_at"] is None:
        document["created_at"] = datetime.now(timezone.utc)
    if owner_id:
        document["owner_id"] = owner_id
    db.contracts.documents.append(document)
    return str(document["_id"])

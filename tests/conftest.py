"""Shared pytest fixtures: hermetic settings, fake MongoDB collections, ASGI client."""

from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from bson import ObjectId

import app.ratelimit as ratelimit_module
import app.security as security_module
from app import database
from app.config import Settings
from app.database import ANALYSIS_INDEX_NAME
from app.main import app as fastapi_app
from app.ratelimit import reset_rate_limits
from app.routes import analysis as analysis_routes
from app.routes import contracts as contracts_routes
from app.service import gemini_analyze
from tests.fakes import FakeCollection


API_KEY_A = "test-key-a-0123456789abcdef"
API_KEY_B = "test-key-b-0123456789abcdef"


def build_settings(**overrides) -> Settings:
    values = {"MONGODB_URI": "mongodb://localhost:27017", "AUTH_ENABLED": False}
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture
def configure(monkeypatch):
    """Install a hermetic Settings object everywhere the app reads settings."""

    def _configure(**overrides) -> Settings:
        settings = build_settings(**overrides)
        for module in (
            security_module,
            ratelimit_module,
            contracts_routes,
            analysis_routes,
        ):
            monkeypatch.setattr(module, "get_settings", lambda: settings)
        reset_rate_limits()
        return settings

    _configure()  # sensible defaults: auth off, default limits
    return _configure


@pytest.fixture
def db(monkeypatch):
    contracts = FakeCollection()
    analysis = FakeCollection(
        index_information={
            "_id_": {"key": [("_id", 1)]},
            ANALYSIS_INDEX_NAME: {"key": [("contract_id", 1)], "unique": True},
        }
    )
    monkeypatch.setattr(database, "contracts_collection", contracts)
    monkeypatch.setattr(database, "analysis_collection", analysis)
    return SimpleNamespace(contracts=contracts, analysis=analysis)


@pytest.fixture
def upload_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(contracts_routes, "UPLOAD_DIR", tmp_path)
    return tmp_path


@pytest_asyncio.fixture
async def client(configure, db, upload_dir):
    transport = httpx.ASGITransport(app=fastapi_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client
    # Never leak background analysis tasks into the next test.
    await analysis_routes.shutdown_background_jobs(grace_period=0)


@pytest.fixture(autouse=True)
def _fresh_gemini_state():
    gemini_analyze.reset_client()
    yield
    gemini_analyze.reset_client()


def add_contract(db, *, owner_id=None, text="A sufficiently long contract body. " * 5, **extra) -> str:
    """Insert a contract document straight into the fake collection."""

    document = {
        "_id": ObjectId(),
        "filename": "agreement.txt",
        "size_bytes": len(text),
        "sha256": extra.pop("sha256", "a" * 64),
        "text_content": text,
        "status": "uploaded",
        "created_at": extra.pop("created_at", None),
        **extra,
    }
    if document["created_at"] is None:
        from datetime import datetime, timezone

        document["created_at"] = datetime.now(timezone.utc)
    if owner_id:
        document["owner_id"] = owner_id
    db.contracts.documents.append(document)
    return str(document["_id"])

import ast
import logging
from pathlib import Path
import re
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import Settings, get_settings, reset_settings_cache
from app.logging_config import configure_logging
from app.middleware import REQUEST_ID_HEADER, RequestIdFilter, RequestIdMiddleware, get_request_id


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class SettingsValidationTests(unittest.TestCase):
    def tearDown(self):
        reset_settings_cache()

    def _settings(self, **overrides):
        values = {
            "mongodb_uri": "mongodb://localhost:27017/test",
            **overrides,
        }
        return Settings(_env_file=None, **values)

    def test_valid_numeric_settings(self):
        settings = self._settings(
            gemini_rpm=0,
            gemini_tpm=1_000,
            gemini_max_retries=0,
            gemini_max_concurrency=1,
        )
        self.assertEqual(settings.gemini_rpm, 0)
        self.assertEqual(settings.gemini_tpm, 1_000)
        self.assertEqual(settings.gemini_max_retries, 0)
        self.assertEqual(settings.gemini_max_concurrency, 1)

    def test_invalid_rpm_is_rejected(self):
        with self.assertRaises(ValidationError):
            self._settings(gemini_rpm="five")

    def test_negative_rpm_is_rejected(self):
        with self.assertRaises(ValidationError):
            self._settings(gemini_rpm=-1)

    def test_invalid_timeout_is_rejected(self):
        with self.assertRaises(ValidationError):
            self._settings(gemini_timeout_seconds=0)

    def test_invalid_store_boolean_is_rejected(self):
        with self.assertRaises(ValidationError):
            self._settings(gemini_store="sometimes")

    def test_google_api_key_fallback(self):
        settings = self._settings(google_api_key="google-fallback")
        self.assertEqual(settings.gemini_api_key_value, "google-fallback")

    def test_settings_repr_does_not_expose_secrets(self):
        settings = self._settings(
            mongodb_uri="mongodb://user:password@localhost/test",
            gemini_api_key="secret-api-key",
        )
        rendered = repr(settings)
        self.assertNotIn("password", rendered)
        self.assertNotIn("secret-api-key", rendered)

    def test_cached_settings_singleton(self):
        import app.config as config_module

        real_settings = config_module.Settings
        with patch.object(
            config_module,
            "Settings",
            side_effect=lambda: real_settings(
                _env_file=None,
                mongodb_uri="mongodb://localhost:27017/cache-test",
                gemini_rpm=7,
            ),
        ) as factory:
            reset_settings_cache()
            first = get_settings()
            second = get_settings()

        factory.assert_called_once()
        self.assertIs(first, second)
        self.assertEqual(first.gemini_rpm, 7)

    def test_analysis_settings_are_derived_from_central_settings(self):
        from app.service import gemini_analyze

        config = Settings(
            _env_file=None,
            mongodb_uri="mongodb://localhost:27017/test",
            gemini_api_key="test-key",
            gemini_rpm=9,
            gemini_tpm=42_000,
            gemini_max_retries=1,
            gemini_timeout_seconds=12,
            gemini_model="test-model",
        )

        with patch.object(
            gemini_analyze,
            "get_app_settings",
            return_value=config,
        ):
            gemini_analyze.reset_settings()
            first = gemini_analyze.get_analysis_settings()
            second = gemini_analyze.get_analysis_settings()

        self.assertIs(first, second)
        self.assertEqual(first.rpm, 9)
        self.assertEqual(first.tpm, 42_000)
        self.assertEqual(first.max_retries, 1)
        self.assertEqual(first.timeout_seconds, 12)
        self.assertEqual(first.model, "test-model")
        self.assertEqual(first.api_key, "test-key")
        gemini_analyze.reset_settings()


class LoggingTests(unittest.TestCase):
    def test_info_logging_is_enabled_with_a_single_root_handler(self):
        configure_logging()
        root = logging.getLogger()
        app_logger = logging.getLogger("app.visibility.test")

        self.assertEqual(root.level, logging.INFO)
        self.assertEqual(len(root.handlers), 1)
        self.assertTrue(app_logger.isEnabledFor(logging.INFO))

        with self.assertLogs(app_logger, level="INFO") as captured:
            app_logger.info("visible")
        self.assertIn("visible", captured.output[0])

    def test_request_id_filter_uses_default_outside_requests(self):
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="message",
            args=(),
            exc_info=None,
        )
        self.assertTrue(RequestIdFilter().filter(record))
        self.assertEqual(record.request_id, "-")

    def test_uvicorn_loggers_are_not_overridden(self):
        configure_logging()
        # Uvicorn keeps ownership of its own loggers, so --log-level and
        # --no-access-log still work. Application loggers still reach the root
        # handler configured above.
        self.assertTrue(logging.getLogger("app").propagate)
        self.assertEqual(logging.getLogger("app").handlers, [])


class RequestIdMiddlewareTests(unittest.TestCase):
    def test_request_id_is_returned_and_available_in_route(self):
        app = FastAPI()
        app.add_middleware(RequestIdMiddleware)

        @app.get("/request-id")
        def request_id_route():
            return {"request_id": get_request_id()}

        with TestClient(app) as client:
            response = client.get("/request-id")
            second = client.get("/request-id")

        self.assertEqual(response.status_code, 200)
        self.assertIn(REQUEST_ID_HEADER, response.headers)
        request_id = response.headers[REQUEST_ID_HEADER]
        self.assertEqual(len(request_id), 32)
        self.assertEqual(response.json()["request_id"], request_id)
        self.assertNotEqual(second.headers[REQUEST_ID_HEADER], request_id)


class DependencyAndAsyncMigrationTests(unittest.TestCase):
    def test_pypdf2_is_removed_and_pypdf_kept(self):
        requirements = (PROJECT_ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("pypdf==", requirements)
        self.assertNotIn("PyPDF2", requirements)

        for path in (PROJECT_ROOT / "app").rglob("*.py"):
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("PyPDF2", source, msg=str(path))
            self.assertNotIn("pypdf2", source.lower(), msg=str(path))

    def test_native_async_pymongo_client_is_used(self):
        source = (PROJECT_ROOT / "app" / "database.py").read_text(encoding="utf-8")
        self.assertIn("AsyncMongoClient", source)
        self.assertIsNone(re.search(r"(?<!Async)\bMongoClient\b", source))
        self.assertNotIn("motor", source.lower())

    def test_database_print_calls_are_logger_calls(self):
        source = (PROJECT_ROOT / "app" / "database.py").read_text(encoding="utf-8")
        self.assertNotIn("print(", source)
        self.assertIn("logger.info", source)

    def test_async_collection_calls_are_awaited(self):
        async_methods = {
            "aggregate",
            "count_documents",
            "create_index",
            "delete_many",
            "delete_one",
            "drop_index",
            "find_one",
            "index_information",
            "insert_many",
            "insert_one",
            "replace_one",
            "update_many",
            "update_one",
        }

        failures = []
        for path in (PROJECT_ROOT / "app").rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            parents = {
                child: parent
                for parent in ast.walk(tree)
                for child in ast.iter_child_nodes(parent)
            }
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                if not isinstance(node.func, ast.Attribute):
                    continue
                if node.func.attr not in async_methods:
                    continue
                if not isinstance(parents.get(node), ast.Await):
                    failures.append(f"{path.name}:{node.lineno}: {node.func.attr}")

        self.assertEqual(failures, [], msg="Async MongoDB calls missing await: " + ", ".join(failures))

    def test_gitignore_has_required_patterns(self):
        patterns = set(
            line.strip()
            for line in (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        )
        required = {
            ".venv/",
            "venv/",
            ".env",
            ".env.*",
            "!.env.example",
            "__pycache__/",
            ".pytest_cache/",
            ".mypy_cache/",
            ".ruff_cache/",
            ".DS_Store",
            "uploads/",
            "data/",
        }
        self.assertTrue(required.issubset(patterns), required - patterns)


if __name__ == "__main__":
    unittest.main()

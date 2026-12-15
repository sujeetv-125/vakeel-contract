import json
import logging
from unittest.mock import MagicMock, patch

import pytest
from pypdf.errors import PdfReadError

from app.logging_config import JsonFormatter, configure_logging
from app.service import document_parser
from app.service.document_parser import DocumentParseError, detect_content_mismatch, extract_text


class TestContentSniffing:
    def write(self, tmp_path, name, content: bytes):
        path = tmp_path / name
        path.write_bytes(content)
        return path

    def test_real_pdf_header_passes(self, tmp_path):
        assert detect_content_mismatch(self.write(tmp_path, "a.pdf", b"%PDF-1.7\n..."), ".pdf") is None

    def test_pdf_header_may_follow_a_few_junk_bytes(self, tmp_path):
        assert detect_content_mismatch(self.write(tmp_path, "a.pdf", b"\xef\xbb\xbf%PDF-1.4"), ".pdf") is None

    def test_text_in_a_pdf_costume_is_flagged(self, tmp_path):
        assert "not a valid PDF" in detect_content_mismatch(self.write(tmp_path, "a.pdf", b"hello"), ".pdf")

    def test_binary_in_a_txt_costume_is_flagged(self, tmp_path):
        assert detect_content_mismatch(self.write(tmp_path, "a.txt", b"\x00\x01\x02"), ".txt")

    def test_plain_text_passes(self, tmp_path):
        assert detect_content_mismatch(self.write(tmp_path, "a.txt", b"plain words"), ".txt") is None


class TestPdfLimits:
    def pdf(self, tmp_path):
        path = tmp_path / "doc.pdf"
        path.write_bytes(b"%PDF-1.4 fake")
        return path

    def test_documents_over_the_page_cap_are_rejected_before_extraction(self, tmp_path):
        reader = MagicMock(is_encrypted=False, pages=[MagicMock()] * 51)
        with patch.object(document_parser, "PdfReader", return_value=reader):
            with pytest.raises(DocumentParseError, match="51 pages; the limit is 50"):
                extract_text(self.pdf(tmp_path), max_pages=50)
        reader.pages[0].extract_text.assert_not_called()

    def test_documents_at_the_cap_are_accepted(self, tmp_path):
        page = MagicMock()
        page.extract_text.return_value = "text"
        reader = MagicMock(is_encrypted=False, pages=[page] * 3)
        with patch.object(document_parser, "PdfReader", return_value=reader):
            assert extract_text(self.pdf(tmp_path), max_pages=3) == "text\n\ntext\n\ntext"

    def test_corrupt_pdfs_raise_a_clean_error(self, tmp_path):
        with patch.object(document_parser, "PdfReader", side_effect=PdfReadError("EOF marker not found")):
            with pytest.raises(DocumentParseError, match="corrupt") as raised:
                extract_text(self.pdf(tmp_path))
        assert "EOF marker" not in str(raised.value)

    def test_parse_errors_are_value_errors_for_backwards_compatibility(self):
        assert issubclass(DocumentParseError, ValueError)


class TestOperationalEndpoints:
    async def test_root_reports_the_version(self, client):
        from app import __version__

        assert (await client.get("/")).json()["version"] == __version__

    async def test_health_is_always_ok(self, client):
        assert (await client.get("/health")).json() == {"status": "ok"}

    async def test_ready_reflects_database_connectivity(self, client, monkeypatch):
        async def up():
            return True

        async def down():
            return False

        monkeypatch.setattr("app.main.ping_db", up)
        assert (await client.get("/ready")).json() == {"status": "ready"}
        monkeypatch.setattr("app.main.ping_db", down)
        assert (await client.get("/ready")).status_code == 503

    async def test_every_response_carries_a_request_id(self, client):
        response = await client.get("/health")
        assert response.headers.get("x-request-id")


class TestStructuredLogging:
    def test_json_formatter_emits_one_valid_object(self):
        record = logging.LogRecord("app.x", logging.WARNING, __file__, 1, "hello %s", ("world",), None)
        record.request_id = "abc123"
        payload = json.loads(JsonFormatter().format(record))
        assert payload["message"] == "hello world"
        assert payload["request_id"] == "abc123"
        assert payload["level"] == "WARNING"

    def test_exceptions_are_included(self):
        try:
            raise ValueError("bad")
        except ValueError:
            import sys

            record = logging.LogRecord("app.x", logging.ERROR, __file__, 1, "failed", (), sys.exc_info())
        assert "ValueError: bad" in json.loads(JsonFormatter().format(record))["exception"]

    def test_log_format_env_switches_the_console_formatter(self, monkeypatch):
        monkeypatch.setenv("LOG_FORMAT", "json")
        try:
            configure_logging()
            handler = logging.getLogger().handlers[0]
            assert isinstance(handler.formatter, JsonFormatter)
        finally:
            monkeypatch.delenv("LOG_FORMAT")
            configure_logging()
            assert not isinstance(logging.getLogger().handlers[0].formatter, JsonFormatter)

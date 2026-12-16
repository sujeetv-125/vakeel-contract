"""Tests for Step 5: Prometheus /metrics, SSE events, Markdown export, and JSON log extras."""

from __future__ import annotations

import json
import logging

from app.logging_config import JsonFormatter
from app.metrics import metrics_registry
from tests.conftest import add_contract


SAMPLE_CONTRACT = (
    "MASTER SERVICES AGREEMENT\n\n"
    "This Master Services Agreement is entered into on 15 January 2026 between "
    'Acme Technologies Pvt. Ltd. (the "Client") and Beta Digital Solutions LLP (the "Vendor") '
    "in Bengaluru, India.\n\n"
    "1. Payment Terms\n"
    "The Client shall pay INR 5,00,000 within 30 days of invoice receipt. Applicable GST shall be charged extra.\n\n"
    "2. Termination\n"
    "The Client may terminate this Agreement at any time at its sole discretion without cause or notice.\n\n"
    "3. Non-Compete\n"
    "The Vendor shall not compete in any competing business for 24 months after termination.\n"
)


class TestPrometheusMetrics:
    async def test_metrics_endpoint_exposes_http_and_analysis_counters(self, client, db):
        metrics_registry.reset()
        contract_id = add_contract(db, text=SAMPLE_CONTRACT)

        resp = await client.post(
            f"/analysis/analyze/{contract_id}",
            params={"engine": "rules"},
        )
        assert resp.status_code == 200

        scrape = await client.get("/metrics")
        assert scrape.status_code == 200
        assert "text/plain" in scrape.headers["content-type"]
        body = scrape.text

        assert "vakeel_http_requests_total" in body
        assert 'path="/analysis/analyze/{id}"' in body
        assert "vakeel_http_request_duration_seconds_bucket" in body
        assert (
            'vakeel_analysis_sections_total{engine="rules",section="risks",status="ok",fallback="false"} 1'
            in body
        )
        assert "vakeel_active_background_jobs 0" in body

    async def test_metrics_can_be_disabled_via_settings(self, client, configure):
        configure(METRICS_ENABLED=False)
        resp = await client.get("/metrics")
        assert resp.status_code == 404


class TestServerSentEventsAndExport:
    async def test_sse_events_streams_status_and_closes_on_terminal_state(
        self, client, db, configure
    ):
        configure(SSE_POLL_INTERVAL_SECONDS=0.01)
        contract_id = add_contract(db, text=SAMPLE_CONTRACT)

        # Idle stream emits initial status event and terminates cleanly.
        idle_resp = await client.get(f"/analysis/{contract_id}/events")
        assert idle_resp.status_code == 200
        assert "text/event-stream" in idle_resp.headers["content-type"]
        assert "event: status" in idle_resp.text
        assert '"state": "idle"' in idle_resp.text

        # Run analysis, then verify SSE emits succeeded state.
        await client.post(f"/analysis/analyze/{contract_id}", params={"engine": "rules"})
        done_resp = await client.get(f"/analysis/{contract_id}/events")
        assert done_resp.status_code == 200
        assert '"state": "succeeded"' in done_resp.text

    async def test_sse_unknown_contract_returns_404(self, client):
        resp = await client.get(f"/analysis/{'0' * 24}/events")
        assert resp.status_code == 404

    async def test_export_renders_markdown_brief_and_json_attachment(self, client, db):
        contract_id = add_contract(db, text=SAMPLE_CONTRACT, filename="bengaluru_msa.txt")

        # Exporting before analysis returns 404
        missing = await client.get(f"/analysis/{contract_id}/export")
        assert missing.status_code == 404

        await client.post(
            f"/analysis/analyze/{contract_id}",
            params={"engine": "rules", "perspective": "the Vendor"},
        )

        md_resp = await client.get(f"/analysis/{contract_id}/export?format=markdown")
        assert md_resp.status_code == 200
        assert "text/markdown" in md_resp.headers["content-type"]
        assert f"vakeel-review-{contract_id}.md" in md_resp.headers["content-disposition"]

        md = md_resp.text
        assert "# Contract Review Brief: bengaluru_msa.txt" in md
        assert "**Risk Perspective** | the Vendor" in md
        assert "## 2. Risk Assessment" in md
        assert "in.risk.post_termination_non_compete" in md
        assert "## 3. Extracted Clauses & Evidence" in md
        assert "INR 5,00,000" in md

        json_resp = await client.get(f"/analysis/{contract_id}/export?format=json")
        assert json_resp.status_code == 200
        assert "application/json" in json_resp.headers["content-type"]
        assert json_resp.json()["contract_id"] == contract_id


class TestStructuredJsonLoggingExtras:
    def test_json_formatter_includes_structured_extra_fields(self):
        formatter = JsonFormatter()
        record = logging.LogRecord(
            name="app.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="analysis completed",
            args=(),
            exc_info=None,
        )
        record.request_id = "req-123"
        record.contract_id = "64b000000000000000000001"
        record.engine = "hybrid"
        record.duration_ms = 42.5

        parsed = json.loads(formatter.format(record))
        assert parsed["request_id"] == "req-123"
        assert parsed["contract_id"] == "64b000000000000000000001"
        assert parsed["engine"] == "hybrid"
        assert parsed["duration_ms"] == 42.5

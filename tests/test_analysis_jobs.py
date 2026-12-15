import asyncio

from bson import ObjectId
import pytest

from app.repository import analysis as analysis_repo
from app.service import analysis_service
from app.service.errors import ContractAnalysisError, InvalidContractInput
from app.service.schemas import AnalysisType
from tests.conftest import add_contract
from tests.fakes import fake_registry
from tests.test_analysis_integrity import make_analysis, risk_result


async def drain():
    """Wait for every background analysis to finish."""
    tasks = list(analysis_service._background_tasks)
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.fixture
def gate(monkeypatch):
    """Replace analysis execution with a fake that blocks until opened."""

    class Gate:
        def __init__(self):
            self.event = asyncio.Event()
            self.calls = []
            self.error: BaseException | None = None

        async def fake(self, contract_id, text, requested, perspective=None, **kwargs):
            self.calls.append(
                {
                    "contract_id": contract_id,
                    "requested": list(requested),
                    "perspective": perspective,
                    "engine": kwargs.get("engine"),
                }
            )
            await self.event.wait()
            if self.error is not None:
                raise self.error
            return make_analysis(contract_id, risks=risk_result(contract_id))

    instance = Gate()
    monkeypatch.setattr(analysis_service, "analyze_contract", instance.fake)
    return instance


class TestJobLifecycle:
    async def test_job_returns_202_then_completes(self, client, db, gate):
        contract_id = add_contract(db)

        started = await client.post(
            f"/analysis/{contract_id}/jobs",
            json={"types": ["risks"], "perspective": "the Client"},
        )
        assert started.status_code == 202
        assert started.headers["location"] == f"/analysis/{contract_id}/status"
        assert started.json()["requested_sections"] == ["risks"]
        assert started.json()["result_url"] == f"/analysis/{contract_id}"

        running = (await client.get(f"/analysis/{contract_id}/status")).json()
        assert running["state"] == "in_progress"
        assert db.contracts.documents[0]["status"] == "in_progress"
        # Contracts document holds status only—no mirrored lease fields.
        assert "analysis_run_id" not in db.contracts.documents[0]
        assert "analysis_lease_expires_at" not in db.contracts.documents[0]

        await asyncio.sleep(0)
        assert len(gate.calls) == 1
        assert gate.calls[0]["contract_id"] == contract_id
        assert gate.calls[0]["requested"] == [AnalysisType.RISKS]
        assert gate.calls[0]["perspective"] == "the Client"
        assert gate.calls[0]["engine"].name == "gemini"

        gate.event.set()
        await drain()

        done = (await client.get(f"/analysis/{contract_id}/status")).json()
        assert done["state"] == "succeeded"
        assert done["failure"] is None
        assert done["last_run"]["requested_sections"] == ["risks"]
        assert db.contracts.documents[0]["status"] == "processed"

        result = (await client.get(f"/analysis/{contract_id}")).json()
        assert result["risks"]["overall_risk_level"] == "low"

    async def test_job_without_a_body_runs_every_analysis(self, client, db, gate):
        contract_id = add_contract(db)
        response = await client.post(f"/analysis/{contract_id}/jobs")
        assert response.status_code == 202
        assert len(response.json()["requested_sections"]) == 4
        gate.event.set()
        await drain()

    async def test_status_is_idle_before_any_analysis(self, client, db):
        contract_id = add_contract(db)
        status = (await client.get(f"/analysis/{contract_id}/status")).json()
        assert status["state"] == "idle"
        assert status["last_run"] is None

    async def test_unknown_contract_is_a_404(self, client, db, gate):
        assert (await client.post(f"/analysis/{'0' * 24}/jobs")).status_code == 404
        assert (await client.get(f"/analysis/{'0' * 24}/status")).status_code == 404
        assert (await client.post("/analysis/not-an-id/jobs")).status_code == 400

    async def test_invalid_perspective_is_rejected(self, client, db, gate):
        contract_id = add_contract(db)
        response = await client.post(f"/analysis/{contract_id}/jobs", json={"perspective": "x" * 121})
        assert response.status_code == 422

    async def test_contract_without_text_is_rejected_before_claiming_a_lease(self, client, db, gate):
        contract_id = add_contract(db, text="")
        assert (await client.post(f"/analysis/{contract_id}/jobs")).status_code == 400
        assert db.analysis.documents == []

    async def test_unconfigured_engine_returns_422_without_claiming_lease(self, client, db, configure):
        configure(GEMINI_API_KEY=None, GOOGLE_API_KEY=None, ANALYZER="gemini")
        contract_id = add_contract(db)
        response = await client.post(f"/analysis/{contract_id}/jobs")
        assert response.status_code == 422
        assert "not configured" in response.json()["detail"]
        assert db.analysis.documents == []


class TestJobFailures:
    async def test_execute_run_raises_domain_errors_never_http_exception(self, configure, db, gate):
        contract_id = add_contract(db)
        lease = await analysis_repo.claim_lease(ObjectId(contract_id))
        gate.error = ContractAnalysisError("provider down", {"risks": "unavailable"})
        gate.event.set()

        with pytest.raises(ContractAnalysisError, match="provider down"):
            await analysis_service.execute_run(
                lease,
                "Long enough contract text. " * 4,
                [AnalysisType.RISKS],
                None,
                fake_registry().resolve(),
            )
        assert "analysis_run_id" not in db.analysis.documents[0]

    async def test_failure_is_recorded_and_visible_in_status(self, client, db, gate):
        contract_id = add_contract(db)
        gate.error = ContractAnalysisError("All 1 analyses failed", {"risks": "The model request timed out."})

        await client.post(f"/analysis/{contract_id}/jobs", json={"types": ["risks"]})
        gate.event.set()
        await drain()

        status = (await client.get(f"/analysis/{contract_id}/status")).json()
        assert status["state"] == "failed"
        assert status["failure"]["message"] == "All 1 analyses failed"
        assert status["failure"]["errors"] == {"risks": "The model request timed out."}
        assert db.contracts.documents[0]["status"] == "failed"
        assert "analysis_run_id" not in db.analysis.documents[0]

    async def test_invalid_input_is_recorded(self, client, db, gate):
        contract_id = add_contract(db)
        gate.error = InvalidContractInput("Contract text is too short.")
        await client.post(f"/analysis/{contract_id}/jobs")
        gate.event.set()
        await drain()
        status = (await client.get(f"/analysis/{contract_id}/status")).json()
        assert status["state"] == "failed"
        assert "too short" in status["failure"]["message"]

    async def test_unexpected_crash_is_recorded_without_leaking_details(self, client, db, gate):
        contract_id = add_contract(db)
        gate.error = RuntimeError("secret connection string")
        await client.post(f"/analysis/{contract_id}/jobs")
        gate.event.set()
        await drain()
        status = (await client.get(f"/analysis/{contract_id}/status")).text
        assert "secret" not in status
        assert "unexpected error" in status

    async def test_a_later_success_clears_the_failure(self, client, db, gate):
        contract_id = add_contract(db)
        gate.error = ContractAnalysisError("boom", {"risks": "down"})
        await client.post(f"/analysis/{contract_id}/jobs")
        gate.event.set()
        await drain()
        assert (await client.get(f"/analysis/{contract_id}/status")).json()["state"] == "failed"

        gate.error = None
        await client.post(f"/analysis/{contract_id}/jobs")
        await drain()
        status = (await client.get(f"/analysis/{contract_id}/status")).json()
        assert status["state"] == "succeeded"
        assert status["failure"] is None
        assert "last_failure" not in db.analysis.documents[0]

    async def test_failed_rerun_keeps_old_results_and_processed_status(self, client, db, gate):
        contract_id = add_contract(db)
        await client.post(f"/analysis/{contract_id}/jobs")
        gate.event.set()
        await drain()
        assert (await client.get(f"/analysis/{contract_id}")).json()["risks"] is not None

        gate.error = ContractAnalysisError("boom", {"risks": "down"})
        await client.post(f"/analysis/{contract_id}/jobs")
        await drain()

        assert db.contracts.documents[0]["status"] == "processed"
        assert (await client.get(f"/analysis/{contract_id}")).json()["risks"] is not None
        assert (await client.get(f"/analysis/{contract_id}/status")).json()["state"] == "failed"


class TestConcurrencyControl:
    async def test_second_job_for_the_same_contract_conflicts(self, client, db, gate):
        contract_id = add_contract(db)
        assert (await client.post(f"/analysis/{contract_id}/jobs")).status_code == 202
        second = await client.post(f"/analysis/{contract_id}/jobs")
        assert second.status_code == 409
        assert (await client.post(f"/analysis/analyze/{contract_id}")).status_code == 409
        gate.event.set()
        await drain()

    async def test_server_wide_job_cap_returns_503(self, client, db, gate, configure):
        configure(MAX_CONCURRENT_JOBS=1)
        first, second = add_contract(db, sha256="1" * 64), add_contract(db, sha256="2" * 64)
        assert (await client.post(f"/analysis/{first}/jobs")).status_code == 202
        blocked = await client.post(f"/analysis/{second}/jobs")
        assert blocked.status_code == 503
        assert blocked.headers["retry-after"] == "30"
        assert db.analysis.documents[0]["contract_id"] == first
        assert len(db.analysis.documents) == 1
        gate.event.set()
        await drain()

        assert (await client.post(f"/analysis/{second}/jobs")).status_code == 202
        await drain()

    async def test_concurrent_job_requests_cannot_race_past_cap(
        self, client, db, gate, configure, monkeypatch
    ):
        configure(MAX_CONCURRENT_JOBS=1)
        first = add_contract(db, sha256="1" * 64)
        second = add_contract(db, sha256="2" * 64)

        original_load = analysis_service.load_contract_text

        async def slow_load(oid, owner_id):
            await asyncio.sleep(0.02)
            return await original_load(oid, owner_id)

        monkeypatch.setattr(analysis_service, "load_contract_text", slow_load)

        responses = await asyncio.gather(
            client.post(f"/analysis/{first}/jobs"),
            client.post(f"/analysis/{second}/jobs"),
        )
        statuses = sorted(response.status_code for response in responses)
        assert statuses == [202, 503]
        assert analysis_service._reserved_jobs == 0

        gate.event.set()
        await drain()


class TestShutdown:
    async def test_shutdown_cancels_running_jobs_and_releases_their_leases(self, client, db, gate):
        contract_id = add_contract(db)
        await client.post(f"/analysis/{contract_id}/jobs")
        await asyncio.sleep(0)
        assert (await client.get(f"/analysis/{contract_id}/status")).json()["state"] == "in_progress"

        await analysis_service.shutdown_background_jobs(grace_period=0.05)

        assert not analysis_service._background_tasks
        status = (await client.get(f"/analysis/{contract_id}/status")).json()
        assert status["state"] == "failed"
        assert status["failure"]["message"] == "The analysis was interrupted."
        assert "analysis_run_id" not in db.analysis.documents[0]

        gate.event.set()
        assert (await client.post(f"/analysis/{contract_id}/jobs")).status_code == 202
        await drain()

    async def test_shutdown_with_nothing_running_is_a_noop(self):
        await analysis_service.shutdown_background_jobs(grace_period=0.01)


class TestSynchronousEndpointStillWorks:
    async def test_blocking_endpoint_returns_the_analysis(self, client, db, gate):
        contract_id = add_contract(db)
        gate.event.set()
        response = await client.post(f"/analysis/analyze/{contract_id}?types=risks")
        assert response.status_code == 200
        assert response.json()["risks"]["overall_risk_level"] == "low"
        assert (await client.get(f"/analysis/{contract_id}/status")).json()["state"] == "succeeded"

    async def test_prompt_version_is_stored_with_the_run(self, client, db, gate):
        contract_id = add_contract(db)
        gate.event.set()
        await client.post(f"/analysis/analyze/{contract_id}?types=risks")
        assert "prompt_version" in db.analysis.documents[0]["last_run"]

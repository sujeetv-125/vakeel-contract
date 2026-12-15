import pytest

from app.config import ConfigurationError
from app.ratelimit import SlidingWindowRateLimiter
from app.security import owner_id_for_key
from tests.conftest import API_KEY_A, API_KEY_B, add_contract, build_settings


AUTH = {"AUTH_ENABLED": True, "API_KEYS": f"{API_KEY_A},{API_KEY_B}"}


class TestApiKeyAuthentication:
    async def test_missing_key_is_rejected(self, client, configure):
        configure(**AUTH)
        response = await client.get("/contracts/")
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "ApiKey"

    async def test_wrong_key_is_rejected(self, client, configure):
        configure(**AUTH)
        response = await client.get("/contracts/", headers={"X-API-Key": "nope-nope-nope-nope-nope"})
        assert response.status_code == 401

    async def test_valid_key_is_accepted(self, client, configure):
        configure(**AUTH)
        response = await client.get("/contracts/", headers={"X-API-Key": API_KEY_A})
        assert response.status_code == 200

    async def test_every_protected_route_requires_a_key(self, client, configure, db):
        configure(**AUTH)
        contract_id = add_contract(db)
        for method, path in [
            ("GET", "/contracts/"),
            ("GET", f"/contracts/{contract_id}"),
            ("DELETE", f"/contracts/{contract_id}"),
            ("GET", f"/analysis/{contract_id}"),
            ("GET", f"/analysis/{contract_id}/status"),
            ("POST", f"/analysis/{contract_id}/jobs"),
            ("POST", f"/analysis/analyze/{contract_id}"),
        ]:
            response = await client.request(method, path)
            assert response.status_code == 401, (method, path)

    async def test_health_probes_do_not_need_a_key(self, client, configure):
        configure(**AUTH)
        assert (await client.get("/health")).status_code == 200
        assert (await client.get("/")).status_code == 200


class TestOwnerIsolation:
    async def test_a_key_only_sees_its_own_contracts(self, client, configure, db):
        configure(**AUTH)
        mine = add_contract(db, owner_id=owner_id_for_key(API_KEY_A))
        theirs = add_contract(db, owner_id=owner_id_for_key(API_KEY_B))

        listing = await client.get("/contracts/", headers={"X-API-Key": API_KEY_A})
        assert [item["id"] for item in listing.json()["contracts"]] == [mine]
        assert listing.json()["total"] == 1

        assert (await client.get(f"/contracts/{mine}", headers={"X-API-Key": API_KEY_A})).status_code == 200
        assert (await client.get(f"/contracts/{theirs}", headers={"X-API-Key": API_KEY_A})).status_code == 404

    async def test_other_owners_cannot_delete_analyze_or_read_status(self, client, configure, db):
        configure(**AUTH)
        theirs = add_contract(db, owner_id=owner_id_for_key(API_KEY_B))
        headers = {"X-API-Key": API_KEY_A}

        assert (await client.delete(f"/contracts/{theirs}", headers=headers)).status_code == 404
        assert (await client.get(f"/analysis/{theirs}/status", headers=headers)).status_code == 404
        assert (await client.get(f"/analysis/{theirs}", headers=headers)).status_code == 404
        assert (await client.post(f"/analysis/{theirs}/jobs", headers=headers)).status_code == 404
        assert (await client.post(f"/analysis/analyze/{theirs}", headers=headers)).status_code == 404
        assert len(db.contracts.documents) == 1

    async def test_owner_id_never_appears_in_responses(self, client, configure, db):
        configure(**AUTH)
        add_contract(db, owner_id=owner_id_for_key(API_KEY_A))
        body = (await client.get("/contracts/", headers={"X-API-Key": API_KEY_A})).text
        assert "owner" not in body


class TestSecurityConfiguration:
    def test_auth_without_keys_refuses_to_start(self):
        with pytest.raises(ConfigurationError, match="API_KEYS"):
            build_settings(AUTH_ENABLED=True).validate_security_configuration()

    def test_short_keys_are_refused(self):
        with pytest.raises(ConfigurationError, match="at least"):
            build_settings(AUTH_ENABLED=True, API_KEYS="short").validate_security_configuration()

    def test_valid_keys_pass_and_are_trimmed(self):
        settings = build_settings(AUTH_ENABLED=True, API_KEYS=f" {API_KEY_A} , {API_KEY_B} ,")
        settings.validate_security_configuration()
        assert settings.api_key_values == (API_KEY_A, API_KEY_B)

    def test_auth_can_be_disabled_explicitly(self):
        build_settings(AUTH_ENABLED=False).validate_security_configuration()


class TestRateLimiter:
    def test_blocks_after_the_limit_and_reports_retry_after(self):
        limiter = SlidingWindowRateLimiter()
        assert limiter.check("k", 2, 60.0, now=100.0) == 0.0
        assert limiter.check("k", 2, 60.0, now=101.0) == 0.0
        retry = limiter.check("k", 2, 60.0, now=102.0)
        assert 57.0 < retry <= 58.0

    def test_window_slides(self):
        limiter = SlidingWindowRateLimiter()
        limiter.check("k", 1, 10.0, now=0.0)
        assert limiter.check("k", 1, 10.0, now=5.0) > 0
        assert limiter.check("k", 1, 10.0, now=10.5) == 0.0

    def test_keys_are_independent_and_zero_disables(self):
        limiter = SlidingWindowRateLimiter()
        assert limiter.check("a", 1, 60.0, now=0.0) == 0.0
        assert limiter.check("b", 1, 60.0, now=0.0) == 0.0
        for _ in range(50):
            assert limiter.check("c", 0, 60.0, now=0.0) == 0.0

    def test_idle_keys_are_evicted(self):
        limiter = SlidingWindowRateLimiter(max_keys=3)
        for index in range(4):
            limiter.check(f"k{index}", 1, 1.0, now=0.0)
        limiter.check("fresh", 1, 1.0, now=100.0)
        assert set(limiter._events) == {"fresh"}


class TestRateLimitingOverHttp:
    async def test_general_limit_returns_429_with_retry_after(self, client, configure):
        configure(RATE_LIMIT_PER_MINUTE=2)
        assert (await client.get("/contracts/")).status_code == 200
        assert (await client.get("/contracts/")).status_code == 200
        blocked = await client.get("/contracts/")
        assert blocked.status_code == 429
        assert int(blocked.headers["retry-after"]) >= 1

    async def test_limits_are_per_api_key(self, client, configure):
        configure(RATE_LIMIT_PER_MINUTE=1, **AUTH)
        a = {"X-API-Key": API_KEY_A}
        b = {"X-API-Key": API_KEY_B}
        assert (await client.get("/contracts/", headers=a)).status_code == 200
        assert (await client.get("/contracts/", headers=a)).status_code == 429
        assert (await client.get("/contracts/", headers=b)).status_code == 200

    async def test_analysis_runs_have_their_own_stricter_limit(self, client, configure, db):
        configure(ANALYSIS_RATE_LIMIT_PER_HOUR=1)
        missing = "0" * 24
        first = await client.post(f"/analysis/{missing}/jobs")
        assert first.status_code == 404  # allowed through the limiter, contract unknown
        second = await client.post(f"/analysis/{missing}/jobs")
        assert second.status_code == 429

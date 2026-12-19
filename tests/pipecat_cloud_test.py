"""Our call loop on Pipecat Cloud: the REST client, the capacity reading, the secret sync and the
ops routes, against their documented shapes (`own-loop-findings/2026-12-11/pipecat-docs/
pipecat-cloud-openapi.json`).

FAILS IF: anything asks Pipecat Cloud while the console says the loop runs on our own server; a
route is sent to the wrong path or without the private key; a full pool is read as room; a
rotated secret reaches the loop without the set being ready and the agent redeployed; a write
on the ops page runs without its step-up or leaves no audit row.
"""

from __future__ import annotations

import json
import tomllib
import uuid
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from apps.api.billing import own_stack_costs
from apps.api.billing.cost_attestations import attest_cost
from apps.api.core.errors import ProblemError
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.db.session import untenanted_session
from apps.api.engine import loop_health, pipecat
from apps.api.engine.pipecat_cloud import (
    PRIVATE_BASE,
    PipecatCloud,
    deployment,
    push_loop_secrets,
)
from apps.api.engine.vendor_http import EngineRejectedError
from apps.api.main import app
from apps.api.ops import engine_setup_routes
from apps.api.ops import pipecat_cloud_routes as routes
from apps.api.reliability import loop_reading
from apps.workers import pipecat_cloud_secrets
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.cost_floor_test import _inputs
from tests.own_loop_fakes import FakeCarrier, configured
from whyb_shared.config import Settings

AGENT = "whyb-voice-worker"
KEY = "pk_private_test_" + "x" * 24
SESSION = "0d6a2f9e-6d6e-4c37-9c0a-6f5a0b0c1d2e"
HOSTED: dict[str, Any] = {
    "voice_worker_runs_on": "pipecat_cloud",
    "voice_worker_stream_url": "wss://ap-south.api.pipecat.daily.co",
    "voice_worker_service_host": f"{AGENT}.org-1",
    "pipecat_cloud_private_key": KEY,
    "engine_actions_base_url": "https://api.example.test",
}


def _agent(**over: Any) -> dict[str, Any]:
    return {
        "name": AGENT,
        "region": "ap-south",
        "ready": True,
        "available": True,
        "autoScaling": {"minReplicas": 1, "maxReplicas": 10},
        "activeSessionCount": 0,
        "agentProfile": "agent-1x",
        "deployment": {"manifest": {"spec": {"envFromSecretNames": ["whyb-voice-worker-secrets"]}}},
        "currentRevision": {"phase": "Active", "readyReplicas": 1, "health": {"ready": True}},
        **over,
    }


def _sessions(total: int) -> dict[str, Any]:
    return {
        "total_count": total,
        "sessions": [
            {"sessionId": SESSION, "createdAt": "2026-12-11T10:00:00Z", "coldStart": False}
        ]
        if total
        else [],
    }


class Cloud:
    """Pipecat Cloud's private API as its spec describes it, answering from a table."""

    def __init__(self) -> None:
        self.asked: list[httpx.Request] = []
        self.answers: dict[str, Any] = {
            f"GET /v1/agents/{AGENT}": _agent(),
            f"GET /v1/agents/{AGENT}/sessions": _sessions(3),
            "GET /v1/secrets/whyb-voice-worker-secrets": {
                "region": "ap-south",
                "status": "ready",
                "secrets": [{"fieldName": "WORKER_API_TOKEN"}],
            },
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(request)
        assert request.headers["authorization"] == f"Bearer {KEY}"
        answer = self.answers.get(f"{request.method} {request.url.path}")
        if callable(answer):
            answer = answer(request)
        if isinstance(answer, httpx.Response):
            return answer
        if answer is None:
            return httpx.Response(404, json={"error": "Not found", "code": "404"})
        return httpx.Response(200, json=answer)

    def said(self, method: str, path: str) -> list[httpx.Request]:
        return [r for r in self.asked if (r.method, r.url.path) == (method, path)]


@pytest.fixture
def cloud(monkeypatch: pytest.MonkeyPatch) -> Iterator[Cloud]:
    fake = Cloud()
    real = httpx.AsyncClient

    def made(**kwargs: Any) -> httpx.AsyncClient:
        assert kwargs["base_url"] == PRIVATE_BASE
        return real(transport=httpx.MockTransport(fake), **kwargs)

    monkeypatch.setattr("apps.api.engine.pipecat_cloud.httpx.AsyncClient", made)
    yield fake


@pytest.fixture
def hosted(cloud: Cloud) -> Iterator[Cloud]:
    with configured(FakeCarrier(), engine="pipecat", **HOSTED):
        yield cloud


# --- the switch ----------------------------------------------------------------------------------


async def test_on_our_own_server_nothing_asks_pipecat_cloud(cloud: Cloud) -> None:
    with configured(
        FakeCarrier(), engine="pipecat", **{**HOSTED, "voice_worker_runs_on": "own_server"}
    ):
        with pytest.raises(ProblemError) as refused:
            PipecatCloud(get_settings())
        assert refused.value.code == "pipecat_cloud_not_in_use"
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as client:
            answer = await client.get(
                "/v1/ops/pipecat-cloud", headers={"Authorization": f"Bearer {await _admin()}"}
            )
        assert answer.status_code == 200, answer.text
        assert (answer.json()["runs_on"], answer.json()["connected"]) == ("own_server", False)
        assert await pipecat_cloud_secrets.push_pipecat_cloud_secrets({}, {}) == "own_server"
    assert cloud.asked == []


def test_the_deployment_is_read_from_the_console_or_refused() -> None:
    with configured(FakeCarrier(), **HOSTED):
        where = deployment(get_settings())
        assert (where.agent, where.organization, where.region) == (AGENT, "org-1", "ap-south")
    with (
        configured(
            FakeCarrier(), **{**HOSTED, "voice_worker_stream_url": "wss://loop.example.test"}
        ),
        pytest.raises(ProblemError) as refused,
    ):
        deployment(get_settings())
    assert refused.value.code == "pipecat_cloud_not_configured"


# --- the client ----------------------------------------------------------------------------------


async def test_each_route_goes_to_its_documented_path(hosted: Cloud) -> None:
    build = str(uuid.uuid4())
    hosted.answers.update(
        {
            "POST /v1/agents": _agent(),
            "GET /v1/agents": {"services": [{"name": AGENT, "region": "ap-south"}]},
            f"POST /v1/agents/{AGENT}": _agent(autoScaling={"minReplicas": 2, "maxReplicas": 12}),
            f"GET /v1/agents/{AGENT}/logs": {
                "total": {"value": 1, "relation": "eq"},
                "logs": [{"log": "dialled +919876543210 ok", "timestamp": "2026-12-11T10:00:00Z"}],
            },
            f"GET /v1/agents/{AGENT}/sessions/{SESSION}": {
                "sessionId": SESSION,
                "coldStart": True,
                "botStartSeconds": 9.5,
                "completionStatus": "WS_CONNECTION_CLOSED",
            },
            f"DELETE /v1/agents/{AGENT}/sessions/{SESSION}": {
                "status": "terminated",
                "session_id": SESSION,
            },
            "GET /v1/properties": {"properties": {"defaultRegion": "us-west"}},
            "PATCH /v1/properties": {"properties": {}},
            "GET /v1/regions": {
                "regions": [
                    {
                        "code": "ap-south",
                        "display_name": "Mumbai",
                        "supported_architectures": ["arm64"],
                    }
                ]
            },
            "PUT /v1/secrets/whyb-voice-worker-secrets": httpx.Response(202, json={"status": "OK"}),
            "GET /v1/secrets": {
                "sets": [
                    {
                        "name": "whyb-voice-worker-secrets",
                        "region": "ap-south",
                        "status": "ready",
                    }
                ]
            },
        }
    )
    cloud = PipecatCloud(get_settings())
    made = await cloud.create_service(
        name=AGENT,
        build_id=build,
        region="ap-south",
        secret_set="whyb-voice-worker-secrets",
        agent_profile="agent-1x",
        min_agents=1,
        max_agents=10,
    )
    assert made.secret_sets == ("whyb-voice-worker-secrets",)
    sent = json.loads(hosted.said("POST", "/v1/agents")[0].content)
    assert sent == {
        "serviceName": AGENT,
        "buildId": build,
        "region": "ap-south",
        "architecture": "arm64",
        "secretSet": "whyb-voice-worker-secrets",
        "agentProfile": "agent-1x",
        "autoScaling": {"minAgents": 1, "maxAgents": 10},
    }
    assert [a.name for a in await cloud.list_services()] == [AGENT]
    scaled = await cloud.update_service(AGENT, min_agents=2, max_agents=12)
    assert (scaled.min_agents, scaled.max_agents) == (2, 12)
    assert json.loads(hosted.said("POST", f"/v1/agents/{AGENT}")[0].content) == {
        "autoScaling": {"minAgents": 2, "maxAgents": 12}
    }
    total, lines = await cloud.get_logs(AGENT, limit=500)
    assert total == 1 and "9876543210" not in lines[0].text
    assert hosted.said("GET", f"/v1/agents/{AGENT}/logs")[0].url.params["limit"] == "200"
    one = await cloud.get_session(AGENT, SESSION)
    assert (one.cold_start, one.bot_start_seconds) == (True, 9.5)
    assert await cloud.stop_session(AGENT, SESSION) == "terminated"
    assert (await cloud.get_sessions(AGENT)).total == 3
    assert hosted.said("GET", f"/v1/agents/{AGENT}/sessions")[0].url.params["status"] == "active"
    assert await cloud.get_properties() == "us-west"
    await cloud.update_properties(default_region="ap-south")
    assert json.loads(hosted.said("PATCH", "/v1/properties")[0].content) == {
        "defaultRegion": "ap-south"
    }
    assert [(r.code, r.architectures) for r in await cloud.list_regions()] == [
        ("ap-south", ("arm64",))
    ]
    await cloud.upsert_secret_set("whyb-voice-worker-secrets", region="ap-south", values={"A": "b"})
    assert json.loads(hosted.said("PUT", "/v1/secrets/whyb-voice-worker-secrets")[0].content) == {
        "secrets": [{"secretKey": "A", "secretValue": "b"}],
        "region": "ap-south",
    }
    held = await cloud.get_secret_set("whyb-voice-worker-secrets")
    assert (held.status, held.keys) == ("ready", ("WORKER_API_TOKEN",))
    assert [s.name for s in await cloud.list_secret_sets()] == ["whyb-voice-worker-secrets"]


async def test_a_name_or_id_that_is_not_their_shape_is_never_sent(hosted: Cloud) -> None:
    cloud = PipecatCloud(get_settings())
    with pytest.raises(ProblemError):
        await cloud.get_service("../secrets")
    with pytest.raises(ProblemError):
        await cloud.stop_session(AGENT, "not-a-session")
    assert hosted.asked == []


async def test_their_refusal_and_their_throttle_are_ours(hosted: Cloud) -> None:
    hosted.answers[f"GET /v1/agents/{AGENT}"] = httpx.Response(
        404, json={"error": "Agent not found", "code": "404"}
    )
    with pytest.raises(EngineRejectedError) as absent:
        await PipecatCloud(get_settings()).get_service(AGENT)
    assert absent.value.object_absent
    for code in ("PCC-1002", "PCC-AGENT-AT-CAPACITY"):
        hosted.answers[f"GET /v1/agents/{AGENT}"] = httpx.Response(
            400, json={"error": "No.", "code": code}
        )
        with pytest.raises(EngineRejectedError) as named:
            await PipecatCloud(get_settings()).get_service(AGENT)
        assert named.value.vendor_code == code
    tries = iter([httpx.Response(429, json={"error": "Rate limit exceeded.", "code": "429"})])

    def throttled_once(_: httpx.Request) -> httpx.Response:
        return next(tries, httpx.Response(200, json=_agent()))

    hosted.answers[f"GET /v1/agents/{AGENT}"] = throttled_once
    assert (await PipecatCloud(get_settings()).get_service(AGENT)).available


async def test_no_key_saved_refuses_before_asking(cloud: Cloud) -> None:
    with (
        configured(FakeCarrier(), **{**HOSTED, "pipecat_cloud_private_key": None}),
        pytest.raises(ProblemError) as refused,
    ):
        PipecatCloud(get_settings())
    assert refused.value.code == "pipecat_cloud_key_missing"
    assert cloud.asked == []


# --- capacity ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "agent,active,standing,calls",
    [
        (_agent(), 3, "takes_calls", 3),
        (_agent(), 10, "full", 10),
        (_agent(available=False), 0, "down", 0),
    ],
)
async def test_the_loop_is_read_from_its_agent_and_its_active_sessions(
    hosted: Cloud, agent: dict[str, Any], active: int, standing: str, calls: int
) -> None:
    hosted.answers[f"GET /v1/agents/{AGENT}"] = agent
    hosted.answers[f"GET /v1/agents/{AGENT}/sessions"] = _sessions(active)
    await get_redis().delete(loop_reading.KEY)
    reading = await loop_health.take_reading(get_settings())
    assert (reading.standing, reading.calls) == (standing, calls)
    if standing != "down":
        assert reading.max_calls == 10


async def test_a_full_pool_stops_the_next_dial(hosted: Cloud) -> None:
    hosted.answers[f"GET /v1/agents/{AGENT}/sessions"] = _sessions(10)
    await get_redis().delete(loop_reading.KEY)
    pipecat.loop_reading = loop_health.loop_reading
    with pytest.raises(ProblemError) as busy:
        await pipecat._refuse_without_a_loop()
    assert busy.value.code == "carrier_lines_busy"


async def test_a_control_plane_we_cannot_read_does_not_stop_calls(hosted: Cloud) -> None:
    hosted.answers[f"GET /v1/agents/{AGENT}"] = httpx.Response(
        500, json={"error": "x", "code": "500"}
    )
    assert (await loop_health.read_loop_health(get_settings())).state == "hosted"
    assert (
        loop_health.standing_of(await loop_health.read_loop_health(get_settings())) == "takes_calls"
    )


# --- the secret ----------------------------------------------------------------------------------


async def test_a_secret_reaches_the_loop_only_once_ready_and_redeployed(hosted: Cloud) -> None:
    states = iter(["pending", "pending", "ready"])
    hosted.answers["PUT /v1/secrets/whyb-voice-worker-secrets"] = httpx.Response(
        202, json={"status": "OK"}
    )
    hosted.answers["GET /v1/secrets/whyb-voice-worker-secrets"] = lambda _: httpx.Response(
        200, json={"status": next(states), "secrets": []}
    )
    hosted.answers[f"POST /v1/agents/{AGENT}"] = _agent()
    waited: list[float] = []

    async def no_wait(seconds: float) -> None:
        waited.append(seconds)

    await push_loop_secrets(
        PipecatCloud(get_settings()), get_settings(), token="t" * 40, sleep=no_wait
    )
    written = json.loads(hosted.said("PUT", "/v1/secrets/whyb-voice-worker-secrets")[0].content)
    assert written == {
        "secrets": [
            {"secretKey": "WORKER_API_BASE_URL", "secretValue": "https://api.example.test"},
            {"secretKey": "WORKER_API_TOKEN", "secretValue": "t" * 40},
        ],
        "region": "ap-south",
    }
    assert len(waited) == 2
    assert json.loads(hosted.said("POST", f"/v1/agents/{AGENT}")[0].content) == {
        "forceRedeploy": True
    }


async def test_a_set_that_never_gets_ready_is_retried_and_a_failed_one_is_named(
    hosted: Cloud,
) -> None:
    hosted.answers["PUT /v1/secrets/whyb-voice-worker-secrets"] = httpx.Response(202, json={})

    async def no_wait(_: float) -> None:
        return None

    hosted.answers["GET /v1/secrets/whyb-voice-worker-secrets"] = {"status": "pending"}
    with pytest.raises(ProblemError) as pending:
        await push_loop_secrets(
            PipecatCloud(get_settings()), get_settings(), token="t" * 40, sleep=no_wait
        )
    assert (pending.value.code, pending.value.kind) == ("pipecat_cloud_secret_pending", "transient")
    hosted.answers["GET /v1/secrets/whyb-voice-worker-secrets"] = {
        "status": "failed",
        "errorMessage": "bad",
    }
    with pytest.raises(ProblemError) as failed:
        await push_loop_secrets(
            PipecatCloud(get_settings()), get_settings(), token="t" * 40, sleep=no_wait
        )
    assert failed.value.code == "pipecat_cloud_secret_failed"
    assert hosted.said("POST", f"/v1/agents/{AGENT}") == []


async def test_a_sync_that_gives_up_raises_the_alarm(
    hosted: Cloud, monkeypatch: pytest.MonkeyPatch
) -> None:
    hosted.answers["PUT /v1/secrets/whyb-voice-worker-secrets"] = httpx.Response(
        400, json={"error": "bad", "code": "400"}
    )
    raised: list[str] = []
    monkeypatch.setattr(pipecat_cloud_secrets, "alert", lambda _s, code, **_: raised.append(code))
    monkeypatch.setattr(pipecat_cloud_secrets, "job_try", lambda _ctx: 99)
    assert await pipecat_cloud_secrets.push_pipecat_cloud_secrets({}, {}) == "failed"
    assert raised == ["pipecat_cloud_secret_not_synced"]


@pytest.fixture
def syncing(hosted: Cloud, monkeypatch: pytest.MonkeyPatch) -> tuple[Cloud, list[str], list[str]]:
    """A set that takes the secret, the last try of the job, and what it raised and cleared."""
    hosted.answers["PUT /v1/secrets/whyb-voice-worker-secrets"] = httpx.Response(202, json={})
    hosted.answers["GET /v1/secrets/whyb-voice-worker-secrets"] = {"status": "ready"}
    raised: list[str] = []
    cleared: list[str] = []
    monkeypatch.setattr(pipecat_cloud_secrets, "alert", lambda _s, code, **_: raised.append(code))
    monkeypatch.setattr(
        pipecat_cloud_secrets, "resolve_alert", lambda _s, code, **_: cleared.append(code)
    )
    monkeypatch.setattr(pipecat_cloud_secrets, "job_try", lambda _ctx: 99)
    return hosted, raised, cleared


_MISSING = httpx.Response(404, json={"error": "Agent not found", "code": "404"})


async def test_a_secret_saved_before_the_agent_is_made_is_done_and_alarms_nobody(
    syncing: tuple[Cloud, list[str], list[str]],
) -> None:
    hosted, raised, cleared = syncing
    hosted.answers[f"POST /v1/agents/{AGENT}"] = _MISSING
    hosted.answers[f"GET /v1/agents/{AGENT}"] = _MISSING
    assert await pipecat_cloud_secrets.push_pipecat_cloud_secrets({}, {}) == "synced_no_agent"
    assert raised == []
    assert set(cleared) == {"pipecat_cloud_secret_not_synced", "pipecat_cloud_loop_not_restarted"}


@pytest.mark.parametrize("refusal", [_MISSING, httpx.Response(400, json={"error": "bad"})])
async def test_a_secret_written_for_a_loop_that_would_not_restart_says_so(
    syncing: tuple[Cloud, list[str], list[str]], refusal: httpx.Response
) -> None:
    """Their 404 also means a secret the agent names is missing: the agent is there."""
    hosted, raised, cleared = syncing
    hosted.answers[f"POST /v1/agents/{AGENT}"] = refusal
    hosted.answers[f"GET /v1/agents/{AGENT}"] = _agent()
    assert await pipecat_cloud_secrets.push_pipecat_cloud_secrets({}, {}) == "not_restarted"
    assert raised == ["pipecat_cloud_loop_not_restarted"]
    assert cleared == ["pipecat_cloud_secret_not_synced"]


async def test_the_set_up_page_says_what_pipecat_cloud_is_missing(
    hosted: Cloud, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def said() -> tuple[bool, str]:
        found = await engine_setup_routes._loop_health(get_settings())
        return found.ok, found.said

    hosted.answers[f"GET /v1/agents/{AGENT}"] = _MISSING
    ok, words = await said()
    assert not ok and "has not been created" in words and "private key" not in words
    health = await loop_health.read_loop_health(get_settings())
    assert health.state == "absent" and loop_health.standing_of(health) == "down"
    hosted.answers[f"GET /v1/agents/{AGENT}"] = httpx.Response(401, json={"error": "no"})
    assert "refused our private key" in (await said())[1]
    hosted.answers[f"GET /v1/agents/{AGENT}"] = httpx.Response(500, json={"error": "no"})
    assert (await said())[0] is False
    monkeypatch.setattr(get_settings(), "pipecat_cloud_private_key", "")
    assert "private key is not saved" in (await said())[1]


# --- money ---------------------------------------------------------------------------------------


def test_the_loops_hosting_is_an_attested_figure_or_named_as_missing() -> None:
    base = _inputs()
    assert own_stack_costs._loop_hosting(base) is None  # our own server: a monthly bill
    unread = replace(base, loop_hosted=True)
    part = own_stack_costs._loop_hosting(unread)
    assert part is not None and part.inr_per_min == 0 and part.published == "Not attested"
    assert "pipecat_cloud_session_usd_min" in unread.unattested
    read = replace(unread, loop_session_usd_min=Decimal("0.012"))
    part = own_stack_costs._loop_hosting(read)
    assert part is not None and part.inr_per_min == Decimal("0.012") * base.usd_inr
    assert "pipecat_cloud_session_usd_min" not in read.unattested
    assert own_stack_costs.warm_usd_per_day(2, Decimal("0.003")) == Decimal("8.640")
    assert own_stack_costs.warm_usd_per_day(2, None) is None


async def test_the_ops_page_prices_the_warm_instances_from_the_attested_minute(
    hosted: Cloud,
) -> None:
    hosted.answers[f"GET /v1/agents/{AGENT}"] = _agent(
        autoScaling={"minReplicas": 2, "maxReplicas": 10}
    )
    actor = uuid.UUID((await _admin()).removeprefix("dev:admin:"))
    async with untenanted_session() as session:
        # Never deleted (append-only), so each run attests at its own instant.
        await attest_cost(
            session,
            subject="pipecat_cloud_warm_usd_min",
            value=Decimal("0.003"),
            effective_from=datetime.now(UTC),
            source_note="pipecat-cloud-test",
            actor_id=actor,
        )
    token = await _admin()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as client:
        seen = await client.get("/v1/ops/pipecat-cloud", headers=_bearer(token))
    warm = seen.json()["warm_cost"]
    assert (warm["reserved_minutes_per_day"], warm["usd_per_day"]) == (2880, "8.64")


# --- the ops routes ------------------------------------------------------------------------------


async def _admin() -> str:
    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Pipecat Cloud', 'superadmin', now(), now())"
            ),
            {"id": admin_id},
        )
    return f"dev:admin:{admin_id}"


def _bearer(token: str, confirm: str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if confirm:
        headers["X-Confirm-Action"] = confirm
    return headers


async def _audited(started: datetime) -> dict[str, int]:
    async with untenanted_session() as session:
        rows = await session.execute(
            text(
                "SELECT action, count(*) FROM audit_log "
                "WHERE action LIKE 'platform.pipecat_cloud%' AND at >= :t GROUP BY action"
            ),
            {"t": started},
        )
        return {action: int(n) for action, n in rows.all()}


async def test_the_ops_page_reads_and_writes_behind_step_up_and_audits(hosted: Cloud) -> None:
    hosted.answers[f"POST /v1/agents/{AGENT}"] = _agent()
    hosted.answers[f"DELETE /v1/agents/{AGENT}/sessions/{SESSION}"] = {"status": "terminated"}
    hosted.answers["GET /v1/regions"] = {
        "regions": [
            {"code": "ap-south", "display_name": "Mumbai", "supported_architectures": ["arm64"]}
        ]
    }
    hosted.answers["GET /v1/properties"] = {"properties": {"defaultRegion": "us-west"}}
    hosted.answers["PATCH /v1/properties"] = {"properties": {}}
    hosted.answers["GET /v1/agents"] = {"services": [{"name": AGENT}]}
    hosted.answers["GET /v1/secrets"] = {"sets": []}
    hosted.answers[f"GET /v1/agents/{AGENT}/logs"] = {
        "logs": [{"log": f"call 9876543210 {'x' * 400} failed=speaking"}],
        "total": {"value": 1},
    }
    token = await _admin()
    started = datetime.now(UTC)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as client:
        seen = await client.get("/v1/ops/pipecat-cloud", headers=_bearer(token))
        account = await client.get("/v1/ops/pipecat-cloud/account", headers=_bearer(token))
        logs = await client.get("/v1/ops/pipecat-cloud/logs", headers=_bearer(token))
        bare = await client.put(
            "/v1/ops/pipecat-cloud/scaling",
            json={"min_agents": 1, "max_agents": 5},
            headers=_bearer(token),
        )
        upside = await client.put(
            "/v1/ops/pipecat-cloud/scaling",
            json={"min_agents": 6, "max_agents": 5},
            headers=_bearer(token, routes.SCALING_CONFIRMATION),
        )
        scaled = await client.put(
            "/v1/ops/pipecat-cloud/scaling",
            json={"min_agents": 1, "max_agents": 5},
            headers=_bearer(token, routes.SCALING_CONFIRMATION),
        )
        region = await client.put(
            "/v1/ops/pipecat-cloud/account/default-region",
            headers=_bearer(token, routes.DEFAULT_REGION_CONFIRMATION),
        )
        stopped = await client.delete(
            f"/v1/ops/pipecat-cloud/sessions/{SESSION}",
            headers=_bearer(token, routes.stop_confirmation(SESSION)),
        )
        synced = await client.post(
            "/v1/ops/pipecat-cloud/secrets/sync",
            headers=_bearer(token, routes.SECRET_SYNC_CONFIRMATION),
        )
    assert seen.status_code == 200, seen.text
    body = seen.json()
    assert (body["active_total"], body["agent"]["max_agents"], body["secret_set"]["status"]) == (
        3,
        10,
        "ready",
    )
    assert body["warm_cost"]["reserved_minutes_per_day"] == 1440
    assert (
        account.json()["our_region_offered"] is True
        and account.json()["default_region"] == "us-west"
    )
    assert "9876543210" not in logs.text
    assert "failed=speaking" in logs.text, "a line keeps what it says after its ids"
    asked = [r.url.params["status"] for r in hosted.said("GET", f"/v1/agents/{AGENT}/sessions")]
    assert sorted(set(asked)) == ["active", "ended"] and len(body["ended"]) == len(body["active"])
    assert bare.status_code >= 400 and upside.status_code == 422
    assert scaled.status_code == 200, scaled.text
    assert region.status_code == 200 and stopped.json()["status"] == "terminated"
    assert synced.json() == {"queued": True}
    assert await _audited(started) == {
        "platform.pipecat_cloud_scaling_set_requested": 1,
        "platform.pipecat_cloud_scaling_set": 1,
        "platform.pipecat_cloud_default_region_set_requested": 1,
        "platform.pipecat_cloud_default_region_set": 1,
        "platform.pipecat_cloud_session_stopped_requested": 1,
        "platform.pipecat_cloud_session_stopped": 1,
        "platform.pipecat_cloud_secret_synced": 1,
    }
    async with untenanted_session() as session:
        queued = await session.execute(
            text(
                "SELECT count(*) FROM outbox_messages "
                "WHERE job = 'push_pipecat_cloud_secrets' AND created_at >= :t"
            ),
            {"t": started},
        )
        assert queued.scalar_one() == 1


async def test_an_agent_not_made_yet_is_offered_to_be_made(hosted: Cloud) -> None:
    del hosted.answers[f"GET /v1/agents/{AGENT}"]
    token = await _admin()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as client:
        seen = await client.get("/v1/ops/pipecat-cloud", headers=_bearer(token))
    assert seen.status_code == 200, seen.text
    assert seen.json()["connected"] is True and seen.json()["agent"] is None


async def test_a_client_session_cannot_reach_the_routes(hosted: Cloud) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as client:
        refused = await client.get(
            "/v1/ops/pipecat-cloud", headers=_bearer(f"dev:client:{uuid.uuid4()}")
        )
    assert refused.status_code in (401, 403)
    assert hosted.asked == []


def test_the_deploy_file_names_the_secret_set_the_console_rewrites() -> None:
    """`pipecat cloud deploy` reads the secret set named in `pcc-deploy.toml`; a rotation writes
    the one the console names. Apart, a rotated secret never reaches the deployed loop."""
    deploy = tomllib.loads(Path("apps/voice-worker/pcc-deploy.toml").read_text(encoding="utf-8"))
    assert deploy["secret_set"] == Settings.model_fields["pipecat_cloud_env_set"].default

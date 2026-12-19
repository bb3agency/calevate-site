"""Getting the next engine ready, and trying it with one agent, before any switch (D-1097).

1. An engine nobody has switched to can have its voices read and put on offer: a switch needs
   them on offer first, so acting only on the engine in use would make every switch impossible.
2. Every step that is not ready names what fixes it, so the set-up page has something to show.
3. One agent is moved and moved back while the selection, and every other agent, stays put.
4. The address that carries our callback secret is shown only to a confirmed operator.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from apps.api.agents.hosted_voices import offered_hosted_voices
from apps.api.core.settings import get_settings
from apps.api.db.session import admin_session, untenanted_session
from apps.api.engine import on_engine, sarvam_voices
from apps.api.main import app
from apps.api.ops import engine_setup_routes as setup
from apps.api.ops import engine_switch
from apps.api.ops.secret_probes import ProbeOutcome, ProbeResult
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.agent_lifecycle_test import _tenant
from tests.engine_switch_test import (  # noqa: F401  (pytest fixtures)
    Account,
    NamedEngine,
    _all_on,
    _select,
    account,
    engines,
)

BASE = "/v1/ops/engine-setup"


async def _operator() -> dict[str, str]:
    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Ops', 'superadmin', now(), now())"
            ),
            {"id": admin_id},
        )
    return {"Authorization": f"Bearer dev:admin:{admin_id}"}


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://api")


@pytest_asyncio.fixture
async def own_loop_voices() -> AsyncIterator[None]:
    """The voices our own loop lists, taken out again: the catalogue is every test's."""
    yield
    async with admin_session() as session:
        await session.execute(
            text("DELETE FROM platform_voice_catalog WHERE voice_id = ANY(:ids)"),
            {"ids": [f"engine:{voice_id}" for voice_id in sarvam_voices.catalogue()]},
        )


async def test_the_next_engines_voices_are_put_on_offer_before_it_is_selected(
    own_loop_voices: None,
) -> None:
    assert get_settings().engine != "pipecat"
    headers = await _operator()
    async with _client() as http:
        read = await http.post(f"{BASE}/pipecat/voices/refresh", headers=headers)
        assert read.status_code == 200, read.text
        telugu = next(v for v in read.json()["voices"] if v["language"] == "te-IN")
        assert telugu["offered"] is False

        put = await http.put(
            f"{BASE}/pipecat/voices",
            headers=headers,
            json={"voice_id": telugu["voice_id"], "offered": True},
        )
        assert put.status_code == 200, put.text
        assert put.json()["offered"] == 1

    async with untenanted_session() as session:
        with on_engine("pipecat"):
            offered = {row.voice_id for row in await offered_hosted_voices(session, tenant_id=None)}
        ready = await engine_switch.readiness(session, "pipecat")
    assert telugu["voice_id"] in offered
    assert next(check for check in ready.checks if check.code == "voices").ok


async def test_a_client_reaches_none_of_it() -> None:
    _tenant_id, _agent_id, token = await _tenant()
    headers = {"Authorization": f"Bearer {token}"}
    async with _client() as http:
        for method, path in (
            ("GET", "/pipecat/voices"),
            ("POST", "/pipecat/answer-address"),
            ("POST", "/pipecat/check"),
            ("GET", "/pipecat/agents"),
        ):
            answer = await http.request(method, f"{BASE}{path}", headers=headers)
            assert answer.status_code in {401, 403}, path


async def test_every_step_names_what_fixes_it(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = get_settings()
    async with untenanted_session() as session:
        for engine, chosen in (("bolna", "plivo"), ("pipecat", "plivo"), ("pipecat", "exotel")):
            monkeypatch.setattr(cfg, "carrier", chosen)
            ready = await engine_switch.readiness(session, engine)  # type: ignore[arg-type]
            for check in ready.checks:
                assert check.credentials or check.settings or check.panel, (engine, check.code)
                for name in (*check.credentials, *check.settings):
                    assert name in type(cfg).model_fields, name
            assert any(check.gives_address for check in ready.checks) == (chosen == "exotel")


async def test_check_now_asks_every_account_a_call_runs_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = get_settings()
    monkeypatch.setattr(cfg, "sarvam_voice_api_key", "a-sarvam-key")
    monkeypatch.setattr(cfg, "gemini_api_key", "a-google-key")
    for unset in ("cartesia_api_key", "plivo_auth_token", "bolna_api_key"):
        monkeypatch.setattr(cfg, unset, None)
    outcomes: dict[str, ProbeOutcome] = {
        "sarvam_voice_api_key": "accepted",
        "gemini_api_key": "rejected",
    }

    async def probe(key: str, candidate: str) -> ProbeResult:
        return ProbeResult(outcomes[key], 200, "", True, None)

    async def loop(_cfg: object) -> setup.SetupProbeOut:
        return setup.SetupProbeOut(label="Our call loop", ok=True, said="It is running.")

    monkeypatch.setattr(setup, "probe_credential", probe)
    monkeypatch.setattr(setup, "_loop_health", loop)
    headers = await _operator()
    async with _client() as http:
        for engine in ("pipecat", "bolna"):
            answer = await http.post(f"{BASE}/{engine}/check", headers=headers)
            assert answer.status_code == 200, answer.text
            said = {row["label"]: (row["ok"], row["said"]) for row in answer.json()["results"]}
            assert said["Sarvam, hearing and Clear voices"] == (True, "It answered.")
            assert said["Google, the answers"] == (
                False,
                "It refused our key. Save a new one above.",
            )
            assert said["Cartesia, Studio voices"] == (False, "Its key is not saved.")


async def test_the_answer_address_is_shown_only_when_confirmed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = await _operator()
    path = f"{BASE}/pipecat/answer-address"
    confirmed = {**headers, "X-Confirm-Action": setup.answer_address_confirmation("pipecat")}
    monkeypatch.setattr(get_settings(), "carrier", "exotel")
    async with _client() as http:
        assert (await http.post(path, headers=headers)).status_code >= 400
        shown = await http.post(path, headers=confirmed)
        assert shown.status_code == 200, shown.text
        assert "/hooks/v1/carrier/exotel/answer?callback_key=" in shown.json()["address"]
        connect = shown.json()["hand_over_address"]
        assert "/hooks/v1/carrier/exotel/hand-over?callback_key=" in connect
        monkeypatch.setattr(get_settings(), "carrier", "plivo")
        assert (await http.post(path, headers=confirmed)).status_code >= 400


async def test_one_agent_tries_the_next_engine_and_comes_back(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def ready(_session: Any, engine: str) -> engine_switch.EngineReadiness:
        return engine_switch.EngineReadiness(engine=engine, label=engine, checks=())  # type: ignore[arg-type]

    async def no_run(_session: Any) -> None:
        return None

    monkeypatch.setattr(engine_switch, "readiness", ready)
    monkeypatch.setattr(engine_switch, "latest_run", no_run)
    _select(monkeypatch, "bolna")
    headers = await _operator()
    who = {"tenant_id": str(account.tenant_id), "agent_id": str(account.agent_id)}

    async def move(to: str) -> None:
        confirm = {**headers, "X-Confirm-Action": setup.move_one_confirmation(to)}
        async with _client() as http:
            answer = await http.post(f"{BASE}/{to}/agents", headers=confirm, json=who)
        assert answer.status_code == 200 and answer.json() == {"moved": True}, answer.text

    await move("pipecat")
    assert get_settings().engine == "bolna"
    assert _all_on(await account.refs(), "pipecat")
    assert (await account.dial()).startswith("pipecat:"), "its calls must run where it is tried"
    trying = await engine_switch.agents_on("pipecat")
    assert account.agent_id in {agent.agent_id for agent in trying}
    # What "Open" beside it on that list leads to: what it is told, on the engine it is tried on.
    async with _client() as http:
        told = await http.get(
            f"/v1/admin/tenants/{account.tenant_id}/agents/{account.agent_id}/prompt/layers",
            headers=headers,
        )
    assert told.status_code == 200, told.text
    assert {"agent", "line", "campaign"} <= {one["kind"] for one in told.json()["holders"]}

    await move("bolna")
    assert _all_on(await account.refs(), "bolna")
    assert account.agent_id not in {a.agent_id for a in await engine_switch.agents_on("pipecat")}


async def test_no_agent_is_tried_while_a_switch_is_moving_agents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Running:
        status = "running"

    async def open_run(_session: Any) -> Running:
        return Running()

    monkeypatch.setattr(engine_switch, "latest_run", open_run)
    headers = {
        **await _operator(),
        "X-Confirm-Action": setup.move_one_confirmation("pipecat"),
    }
    async with _client() as http:
        answer = await http.post(
            f"{BASE}/pipecat/agents",
            headers=headers,
            json={"tenant_id": str(UUID(int=1)), "agent_id": str(UUID(int=2))},
        )
    assert answer.status_code == 409 and "engine_switch_open" in answer.json()["type"]


async def test_no_real_client_is_sent_to_the_test_engine(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The fake holds every credential and has no voices to price, so it reads as ready wherever
    its readiness is asked: the switch and the one-agent move refuse it by name."""

    async def ready(_session: Any, engine: str) -> engine_switch.EngineReadiness:
        return engine_switch.EngineReadiness(engine=engine, label=engine, checks=())  # type: ignore[arg-type]

    async def no_run(_session: Any) -> None:
        return None

    monkeypatch.setattr(engine_switch, "readiness", ready)
    monkeypatch.setattr(engine_switch, "latest_run", no_run)
    _select(monkeypatch, "bolna")
    headers = await _operator()
    before = await account.refs()
    async with _client() as http:
        switched = await http.post(
            "/v1/ops/engine-switch",
            headers={**headers, "X-Confirm-Action": "switch_engine:fake"},
            json={"to": "fake", "reason": "trying the double"},
        )
        moved = await http.post(
            f"{BASE}/fake/agents",
            headers={**headers, "X-Confirm-Action": setup.move_one_confirmation("fake")},
            json={"tenant_id": str(account.tenant_id), "agent_id": str(account.agent_id)},
        )
    for answer in (switched, moved):
        assert answer.status_code == 422, answer.text
        assert "engine_not_switchable" in answer.json()["type"]
    assert get_settings().engine == "bolna"
    assert await account.refs() == before


@pytest.mark.parametrize("engine", ["bolna", "pipecat"])
async def test_an_engine_on_our_own_line_is_not_priced_without_the_line(
    monkeypatch: pytest.MonkeyPatch, engine: str
) -> None:
    """A call a person takes over runs on our line after the agent leaves, and is metered with
    no cost at all while the line has no price."""
    attested: set[str] = {"studio", "byok_llm_voice"}

    async def prices(_session: Any, *, engine: str, at: Any) -> dict[str, object]:
        del engine, at
        return dict.fromkeys(attested, object())

    monkeypatch.setattr(engine_switch, "attested_minute_prices", prices)

    async def step() -> engine_switch.Check:
        async with untenanted_session() as session:
            ready = await engine_switch.readiness(session, engine)  # type: ignore[arg-type]
        return next(check for check in ready.checks if check.code == "price")

    asked = await step()
    assert not asked.ok and "phone line" in (asked.missing or "")
    attested.add("carrier")
    assert (await step()).ok

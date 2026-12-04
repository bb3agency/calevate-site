"""What a screen says about an agent is about the engine the agent works on (D-1097).

While agents are being moved, or one is being tried, the engine in use is not every agent's. The
account here works on `pipecat` with another one selected, so anything still asked of the engine
in use answers for the wrong one.
"""

from __future__ import annotations

from typing import Any

import pytest
import pytest_asyncio
from apps.api.agents import call_handling, publishing, roster, script_builder, service
from apps.api.agents.transfer_providers.registry import PLATFORM_CANNOT_TRANSFER
from apps.api.agents.where_it_works import engine_of_agent, engines_of_account
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import get_engine, on_engine, outage
from apps.api.engine.hosted_platform import hosted_agent_limits
from apps.api.ops import routes as ops_routes
from calevate_shared.call_script import CallScript
from sqlalchemy import text
from tests.agent_lifecycle_test import _tenant
from tests.engine_setup_routes_test import _client, _operator
from tests.engine_switch_test import (  # noqa: F401 - pytest fixtures
    Account,
    NamedEngine,
    _select,
    account,
    engines,
)


@pytest_asyncio.fixture
async def moved(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> Account:
    await account.move("pipecat")
    _select(monkeypatch, "bolna")
    return account


async def _owner(account: Account) -> dict[str, str]:  # noqa: F811
    async with tenant_session(account.tenant_id) as session:
        user, slug = (
            await session.execute(
                text(
                    "SELECT m.user_id, o.slug FROM memberships m JOIN organizations o "
                    "ON o.id = m.tenant_id WHERE m.role = 'owner'"
                )
            )
        ).one()
    return {"Authorization": f"Bearer dev:client:{user}", "X-Org-Slug": str(slug)}


async def _get(path: str, headers: dict[str, str]) -> dict[str, Any]:
    async with _client() as http:
        answer = await http.get(path, headers=headers)
    assert answer.status_code == 200, answer.text
    return dict(answer.json())


async def test_the_settings_a_call_ignores_are_its_own_engines(moved: Account) -> None:
    """Bolna takes no filler line and no emotion; our own loop does."""
    headers = await _owner(moved)
    agent = f"/v1/agents/{moved.agent_id}"
    handling = await _get(f"{agent}/call-handling", headers)
    assert "filler_lines" not in handling["bounds"]["not_followed"]
    voice = await _get(f"{agent}/voice-tuning", headers)
    assert "emotion" not in voice["options"]["not_followed"]
    admin = f"/v1/admin/tenants/{moved.tenant_id}/agents/{moved.agent_id}"
    turns = await _get(f"{admin}/turn-detection", await _operator())
    assert turns["modes"], "our loop has turn detection modes, and Bolna none"
    assert (
        "emotion"
        not in (await _get(f"{admin}/voice-tuning", await _operator()))["options"]["not_followed"]
    )


async def test_the_pause_and_the_mode_are_those_of_the_engine_it_is_published_on(
    moved: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The timer's own pause is ThinnestAI's; on our loop there is one pause for every mode."""
    cfg = get_settings()
    monkeypatch.setattr(cfg, "engine", "thinnest")
    monkeypatch.setattr(cfg, "thinnest_timer_turn_silence_ms", 777)
    monkeypatch.setattr(cfg, "thinnest_turn_silence_ms", 555)
    with on_engine("pipecat"):
        assert call_handling.platform_turn_silence_ms("timer") == 555
    assert call_handling.platform_turn_silence_ms("timer") == 777
    async with tenant_session(moved.tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET turn_detection = 'timer' WHERE id = :a"),
            {"a": moved.agent_id},
        )
        held = await call_handling.read_agent_call_handling(session, moved.agent_id)
    assert (held.engine, held.turn_silence.ms) == ("pipecat", 555)


async def test_the_hand_over_note_is_about_its_own_engine(
    moved: Account,
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    here = engines["bolna"]
    monkeypatch.setattr(
        here, "capabilities", here.capabilities.model_copy(update={"in_call_handoff": False})
    )
    path = f"/v1/agents/{moved.agent_id}/handoff"
    headers = await _owner(moved)
    assert (await _get(path, headers))["unavailable_reason"] != PLATFORM_CANNOT_TRANSFER
    await moved.move("bolna")
    assert (await _get(path, headers))["unavailable_reason"] == PLATFORM_CANNOT_TRANSFER


async def test_facts_and_limits_are_its_own_engines(
    moved: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ThinnestAI keeps facts in its knowledge and caps the instructions; our loop does neither."""
    monkeypatch.setattr(get_settings(), "engine", "thinnest")
    headers = await _owner(moved)
    facts = await _get(f"/v1/agents/{moved.agent_id}/known-facts", headers)
    assert facts["applies"] is False
    async with tenant_session(moved.tenant_id) as session:
        assert await engine_of_agent(session, agent_id=moved.agent_id) == "pipecat"
        shown = await script_builder.compiled_preview(
            session, moved.agent_id, CallScript(opening_line="Namaste.")
        )
        size = await script_builder.job_size(
            session, kind="campaign", tenant_id=moved.tenant_id, job_id=moved.campaign_id
        )
        listed = await roster.agent_by_id(session, moved.agent_id)
    assert shown.instructions_limit is None
    assert size is not None and size.limit is None
    assert listed is not None and listed.greeting_budget is None


async def test_an_opening_is_measured_against_its_own_engines_room(
    moved: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ThinnestAI speaks so many characters first and no more; our loop has no such limit."""
    monkeypatch.setattr(get_settings(), "engine", "thinnest")
    limit = hosted_agent_limits(get_engine()).call_opening_chars
    assert limit is not None
    line = "Namaste. " * limit
    async with tenant_session(moved.tenant_id) as session:
        await service.refuse_campaign_opening_over_limit(
            session,
            tenant_id=moved.tenant_id,
            campaign_id=moved.campaign_id,
            opening_line=line,
        )
        await session.execute(
            text("UPDATE campaigns SET opening_b = :o WHERE id = :c"),
            {"o": line, "c": moved.campaign_id},
        )
        await publishing._refuse_where_first_words_have_no_room(
            session,
            tenant_id=moved.tenant_id,
            agents=(await session.execute(text(publishing._ACCOUNT_AGENTS_SQL))).all(),
            ai=True,
            recording=True,
            turned_on=("ai_disclosure_enabled",),
        )


async def test_calls_are_paused_only_for_the_clients_of_the_engine_that_stopped(
    moved: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(outage, "alert", lambda *_a, **_kw: None)
    _tenant_id, _agent, _token = await _tenant()
    with on_engine("pipecat"):
        await outage.note_dial_failure()
        await outage.note_dial_failure()
        assert await outage.hold_is_on()
    async with tenant_session(moved.tenant_id) as session:
        assert await engines_of_account(session) == ("pipecat",)
    said = await _get("/v1/phone-service", await _owner(moved))
    assert said["state"] == "not_answering" and said["since"] is not None
    with on_engine("pipecat"):
        await outage._lift()
    with on_engine("bolna"):
        await outage.note_dial_failure()
        await outage.note_dial_failure()
    assert (await _get("/v1/phone-service", await _owner(moved)))["state"] == "answering"


async def test_the_drift_totals_count_every_engine_the_sweep_reads(
    moved: Account,
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def live(names: tuple[str, ...]) -> int:
        monkeypatch.setattr(
            ops_routes, "engines_holding_credentials", lambda: [engines[n] for n in names]
        )
        async with untenanted_session() as session:
            found = await ops_routes._platform_out(session, load_shed_mode="normal")
        return found.engine_drift.live_agents

    assert await live(("bolna", "pipecat")) == await live(("bolna",)) + await live(("pipecat",))
    assert await live(("pipecat",)) >= 3, "its own, its line's and its campaign's"

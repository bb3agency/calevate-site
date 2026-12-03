"""An agent that remembers its callers, where the engine keeps no memory (D-1098): what each
call is told about the person's earlier ones, and every reason it is told nothing."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from apps.api.agents.prompt_anatomy import caller_memory_of
from apps.api.compliance.caller_memory import CALLER_MEMORY_ATTESTATION_VERSION
from apps.api.core.settings import get_settings
from apps.api.crm.caller_lookup import EARLIER_CALL_CHARS, caller_variables, earlier_calls
from apps.api.db.session import tenant_session
from apps.api.engine.hosted_platform import hosted_agent_limits, remembers_callers
from apps.api.engine.own_stack import call_variables
from apps.api.engine.voice_records import HeldAgent
from apps.api.engine.voice_sessions import call_prompt
from apps.api.worker.engine_lookups import _bolna_body, lookup_answer
from calevate_shared.engine import (
    EARLIER_CALLS_LINE,
    EARLIER_CALLS_VARIABLE,
    ENGINE_MEMORY_RULE,
    THIS_CALL_HEADER,
    AgentConfig,
    CallContext,
    compose_engine_prompt,
)
from sqlalchemy import text
from tests.remembered_callers_test import _call, _phone, _tenant

pytestmark = pytest.mark.rls


async def _said(
    tenant_id: uuid.UUID,
    agent_id: uuid.UUID,
    phone: str,
    summary: str,
    *,
    days_ago: int = 0,
    direction: str = "inbound",
) -> None:
    call_id = await _call(tenant_id, agent_id, phone=phone, direction=direction)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE calls SET summary = :s, started_at = :at, created_at = :at WHERE id = :id"
            ),
            {"s": summary, "at": datetime.now(UTC) - timedelta(days=days_ago), "id": call_id},
        )


async def _told(tenant_id: uuid.UUID, agent_id: uuid.UUID, phone: str) -> str:
    async with tenant_session(tenant_id) as session:
        return await earlier_calls(session, agent_id=agent_id, phone_e164=phone)


async def test_the_newest_calls_come_first_dated_redacted_and_short(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "caller_memory_calls_recalled", 2)
    tenant_id, agent_id, _ = await _tenant()
    phone = _phone()
    await _said(tenant_id, agent_id, phone, "Asked about seeds.", days_ago=9)
    await _said(tenant_id, agent_id, phone, "Wants cotton seed.", days_ago=3, direction="outbound")
    await _said(tenant_id, agent_id, phone, f"Call back on {phone}. " + "long " * 200, days_ago=1)
    told = await _told(tenant_id, agent_id, phone)
    newest, older = told.split("; ", 1)
    assert "Wants cotton seed." in older and "Asked about seeds." not in told
    assert str(datetime.now(UTC).year) in newest or str(datetime.now(UTC).year - 1) in newest
    assert phone not in told and phone[-10:] not in told
    assert len(newest) < EARLIER_CALL_CHARS + 20


async def test_it_is_told_nothing_past_the_owners_period_or_of_anybody_else() -> None:
    tenant_id, agent_id, _ = await _tenant()
    phone, other = _phone(), _phone()
    await _said(tenant_id, agent_id, phone, "Too long ago.", days_ago=200)
    await _said(tenant_id, agent_id, other, "Somebody else's call.")
    assert await _told(tenant_id, agent_id, phone) == ""
    stranger, stranger_agent, _ = await _tenant()
    assert await _told(stranger, stranger_agent, other) == ""
    # Not across accounts even when the agent's id is known.
    assert await _told(stranger, agent_id, other) == ""


@pytest.mark.parametrize("off", ["switch", "statement"])
async def test_the_switch_and_the_statement_count_from_the_next_call(off: str) -> None:
    tenant_id, agent_id, _ = await _tenant()
    phone = _phone()
    await _said(tenant_id, agent_id, phone, "Wants cotton seed.")
    assert "cotton" in await _told(tenant_id, agent_id, phone)
    async with tenant_session(tenant_id) as session:
        if off == "switch":
            await session.execute(
                text("UPDATE agents SET caller_memory_enabled = false WHERE id = :a"),
                {"a": agent_id},
            )
        else:
            await session.execute(
                text(
                    "UPDATE organizations SET caller_memory_attestation_version = :v WHERE id = :t"
                ),
                {"v": CALLER_MEMORY_ATTESTATION_VERSION - 1, "t": tenant_id},
            )
    assert await _told(tenant_id, agent_id, phone) == ""


async def test_only_an_engine_without_its_own_memory_is_told() -> None:
    tenant_id, agent_id, _ = await _tenant()
    phone = _phone()
    await _said(tenant_id, agent_id, phone, "Wants {{cotton}} seed.")
    async with tenant_session(tenant_id) as session:
        kept = await caller_variables(session, agent_id=agent_id, phone_e164=phone)
        ours = await caller_variables(session, agent_id=agent_id, phone_e164=phone, recall=True)
    assert EARLIER_CALLS_VARIABLE not in kept
    assert "cotton" in ours[EARLIER_CALLS_VARIABLE]

    async def asked(engine: str) -> dict[str, str]:
        return await lookup_answer(
            engine,
            f"{engine}:a",
            tenant_id=tenant_id,
            agent_id=agent_id,
            caller_e164=phone,
            call_id=None,
        )

    assert EARLIER_CALLS_VARIABLE not in await asked("thinnest")
    body = json.loads(bytes(_bolna_body(await asked("bolna")).body))
    assert "cotton" in body[EARLIER_CALLS_VARIABLE]
    assert json.loads(bytes(_bolna_body({}).body))[EARLIER_CALLS_VARIABLE] == ""


def _config(**changes: Any) -> AgentConfig:
    values: dict[str, Any] = {
        "tenant_id": str(uuid.uuid4()),
        "agent_id": str(uuid.uuid4()),
        "name": "Varsha",
        "direction": "both",
        "language_primary": "te-IN",
        "system_prompt": "Help with seeds.",
        "opening_line": "Hello, Varsha here.",
        "engine_voice_id": "sarvam-v3-priya",
        "caller_memory_enabled": True,
    }
    return AgentConfig(**{**values, **changes})


def test_the_prompt_reads_the_earlier_calls_and_the_rule_for_using_them() -> None:
    remembering = _config(caller_memory_from_our_calls=True)
    prompt = compose_engine_prompt(remembering)
    assert ENGINE_MEMORY_RULE in prompt
    assert prompt.index(THIS_CALL_HEADER) < prompt.index(EARLIER_CALLS_LINE)
    assert caller_memory_of(remembering) == "from_our_calls"
    forgetful = _config(caller_memory_from_our_calls=True, caller_memory_enabled=False)
    assert EARLIER_CALLS_LINE not in compose_engine_prompt(forgetful)
    assert caller_memory_of(forgetful) == "off"
    assert EARLIER_CALLS_LINE not in compose_engine_prompt(_config(caller_memory_in_engine=True))


def test_a_dial_fills_the_line_whole_and_blank_when_they_never_spoke() -> None:
    long = "3 Dec 2026: " + "asked about the price " * 12
    filled = call_variables("+919876543210", CallContext(earlier_calls=long), opening="")
    assert filled[EARLIER_CALLS_VARIABLE] == long
    assert call_variables("+919876543210", CallContext(), opening="")[EARLIER_CALLS_VARIABLE] == ""


def test_every_engine_that_takes_calls_remembers_callers_one_way() -> None:
    for engine in ("thinnest", "bolna", "pipecat"):
        limits = hosted_agent_limits(engine)
        assert limits.remembers_callers is not limits.recalls_our_calls
        assert remembers_callers(engine)
    assert remembers_callers("fake")


def test_our_own_loop_carries_it_on_the_session() -> None:
    held = HeldAgent(
        ref="pipecat:agent",
        config=_config(caller_memory_from_our_calls=True),
        override=None,
        forward=None,
        tools=(),
        updated_at=datetime.now(UTC),
    )
    assert EARLIER_CALLS_LINE in call_prompt(held)

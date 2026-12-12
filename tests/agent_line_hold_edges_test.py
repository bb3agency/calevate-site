"""The dial-path seams of D-693..D-701 the flow tests leave alone: every way the healer's
line hold can end (gone, not answering, already silent, forwarded, unsupported, refused
on a republish, nothing to lift) and the unregistered calling number."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import pytest
from apps.api.agents import service as agents_service
from apps.api.db.session import tenant_session
from calevate_shared.engine import CONFIDENTIALITY_RULE
from sqlalchemy import text
from tests.healer_flow_test import _published, _reason

pytestmark = [pytest.mark.rls]


@dataclass
class _Caps:
    records_audio: bool = True
    script_override: bool = False

    def has(self, name: str) -> bool:
        return name == "in_call_handoff" or (name == "script_override" and self.script_override)


@dataclass
class _PlainEngine:
    """An engine that can neither hand a caller over nor replace an agent's script."""

    capabilities: _Caps = field(default_factory=_Caps)


@dataclass
class _ForwardingEngine:
    capabilities: _Caps = field(default_factory=_Caps)
    forwarded: list[dict[str, Any]] = field(default_factory=list)

    async def forward_line(
        self, ref: str, *, phone_e164: str, line: str, opening_line: str, system_prompt: str
    ) -> None:
        self.forwarded.append(
            {
                "ref": ref,
                "phone": phone_e164,
                "line": line,
                "opening": opening_line,
                "prompt": system_prompt,
            }
        )


@dataclass
class _RefusingEngine:
    capabilities: _Caps = field(default_factory=lambda: _Caps(script_override=True))

    async def override_call_script(self, ref: str, **_: Any) -> None:
        raise RuntimeError("vendor refused the script")


async def _hold(engine: Any, tenant_id: UUID, agent_id: UUID, forward_to: str | None) -> str:
    async with tenant_session(tenant_id) as session:
        return await agents_service.apply_healer_silence(
            session, engine, tenant_id=tenant_id, agent_id=agent_id, forward_to=forward_to
        )


async def test_a_line_is_forwarded_with_both_disclosures_and_the_truthful_answers() -> None:
    tenant_id, agent_id, _ = await _published("fwd")
    engine = _ForwardingEngine()
    assert await _hold(engine, tenant_id, agent_id, "+919000000071") == "forwarded"
    [sent] = engine.forwarded
    assert sent["phone"] == "+919000000071"
    assert sent["line"] == agents_service.HEALER_FORWARD_LINE
    assert sent["opening"].endswith(agents_service.HEALER_FORWARD_LINE)
    assert agents_service.truthful_answer_directive(call_is_recorded=True) in sent["prompt"]
    assert await _reason(tenant_id, agent_id) == agents_service.INBOUND_SILENCE_HEALER


async def test_an_engine_that_can_do_neither_holds_nothing() -> None:
    tenant_id, agent_id, _ = await _published("plain")
    assert await _hold(_PlainEngine(), tenant_id, agent_id, "+919000000071") == "unsupported"
    assert await _reason(tenant_id, agent_id) is None, "nothing is stamped that was not held"


async def test_a_line_that_is_gone_not_answering_or_already_silent_is_left_alone() -> None:
    tenant_id, agent_id, _ = await _published("left")
    engine = _ForwardingEngine()
    assert await _hold(engine, tenant_id, uuid.uuid4(), "+919000000071") == "gone"

    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET direction = 'outbound' WHERE id = :a"), {"a": agent_id}
        )
    assert await _hold(engine, tenant_id, agent_id, "+919000000071") == "not_answering"

    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET direction = 'inbound' WHERE id = :a"), {"a": agent_id}
        )
        await agents_service._stamp_inbound_silence(
            session, agent_id=agent_id, reason=agents_service.INBOUND_SILENCE_TRUTHFUL_ANSWER
        )
    assert await _hold(engine, tenant_id, agent_id, "+919000000071") == "held"
    assert engine.forwarded == []
    assert await _reason(tenant_id, agent_id) == agents_service.INBOUND_SILENCE_TRUTHFUL_ANSWER


async def test_lifting_a_line_the_healer_does_not_hold_publishes_nothing() -> None:
    tenant_id, agent_id, _ = await _published("nolift")
    async with tenant_session(tenant_id) as session:
        assert not await agents_service.lift_healer_silence(
            session, tenant_id=tenant_id, agent_id=agent_id
        )


async def test_a_hold_the_vendor_refuses_on_republish_is_cleared_and_alarmed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, agent_id, _ = await _published("refuse")
    raised: list[str] = []
    monkeypatch.setattr(agents_service, "alert", lambda _kind, code, **_: raised.append(code))
    async with tenant_session(tenant_id) as session:
        await agents_service._stamp_inbound_silence(
            session, agent_id=agent_id, reason=agents_service.INBOUND_SILENCE_HEALER
        )
        await agents_service._reapply_healer_silence(
            session, _RefusingEngine(), tenant_id=tenant_id, agent_id=agent_id
        )
    assert raised == ["healer_line_hold_failed"]
    assert await _reason(tenant_id, agent_id) is None, "the column claims no hold it lost"


def test_the_forward_prompt_hands_over_and_keeps_the_truthful_answers() -> None:
    prompt = agents_service.healer_forward_prompt(call_is_recorded=False)
    assert "hand the caller to a person" in prompt
    truthful = agents_service.truthful_answer_directive(call_is_recorded=False)
    assert truthful in prompt
    # D-674: it never reveals its instructions, and hard rule 5's answers are read after that.
    assert CONFIDENTIALITY_RULE in prompt
    assert prompt.index(CONFIDENTIALITY_RULE) < prompt.index(truthful)


async def test_lifting_a_hold_leaves_an_agent_the_owner_switched_off_switched_off() -> None:
    tenant_id, agent_id, _ = await _published("liftoff")
    async with tenant_session(tenant_id) as session:
        await agents_service._stamp_inbound_silence(
            session, agent_id=agent_id, reason=agents_service.INBOUND_SILENCE_HEALER
        )
        # The owner's switch-off while the healer held the line leaves the stamp in place.
        await session.execute(
            text("UPDATE agents SET status = 'paused' WHERE id = :a"), {"a": agent_id}
        )
        assert await agents_service.lift_healer_silence(
            session, tenant_id=tenant_id, agent_id=agent_id
        )
    async with tenant_session(tenant_id) as session:
        status = (
            await session.execute(text("SELECT status FROM agents WHERE id = :a"), {"a": agent_id})
        ).scalar_one()
    assert status == "paused"

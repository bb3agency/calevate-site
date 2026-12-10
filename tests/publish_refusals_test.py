"""What a publish refuses before the vendor write, and what its read-back refuses after it.

`agents/engine_limits.refuse_over_engine_limits` refuses an agent that dials with no first
words (Bolna and our own loop need an opening to place a call), and
`refuse_unpriced_engine` refuses a publish on an engine whose base minute has no attested
rate (hard rule 7). Both run before any vendor call. `agents/verification.judge` refuses an
agent the engine holds without the confidentiality rule or the truthful-answer rule.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from apps.api.agents import engine_limits
from apps.api.agents.engine_limits import OPENING_REQUIRED, refuse_over_engine_limits
from apps.api.agents.service import publish_agent
from apps.api.agents.verification import judge
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session
from apps.api.engine.fake import FakeEngine
from calevate_shared.engine import (
    CONFIDENTIALITY_MARKER,
    TRUTHFUL_ANSWER_MARKER,
    AgentConfig,
    AgentSnapshot,
    EngineAgentRef,
    compose_engine_prompt,
)
from tests.agent_config_fixtures import _cfg
from tests.hosted_voice_fakes import selected
from tests.publish_fixtures import _agent_with_script, bolna_fake


class _CountingEngine(FakeEngine):
    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.writes: list[str] = []

    async def create_agent(self, cfg: AgentConfig) -> EngineAgentRef:
        self.writes.append("create_agent")
        return await super().create_agent(cfg)

    async def update_agent(self, ref: EngineAgentRef, cfg: AgentConfig) -> None:
        self.writes.append("update_agent")
        await super().update_agent(ref, cfg)


def _counting_bolna() -> _CountingEngine:
    return _CountingEngine(name="bolna", capabilities=bolna_fake().capabilities)


async def _unpriced(session: Any, *, engine: str, rate_key: str, at: Any) -> bool:
    return False


# --- the opening line ------------------------------------------------------------------


@pytest.mark.parametrize("direction", ["outbound", "both"])
def test_an_agent_that_dials_with_no_opening_line_cannot_publish(direction: str) -> None:
    cfg = _cfg(direction=direction, opening_line="")
    with pytest.raises(ProblemError) as caught:
        refuse_over_engine_limits(bolna_fake(), cfg)
    assert caught.value.code == OPENING_REQUIRED
    assert "Bolna" not in f"{caught.value.title} {caught.value.detail}"


def test_an_inbound_agent_with_no_opening_line_publishes() -> None:
    refuse_over_engine_limits(bolna_fake(), _cfg(direction="inbound", opening_line=""))


def test_a_prompt_of_any_length_publishes_where_the_engine_sets_no_ceiling() -> None:
    refuse_over_engine_limits(bolna_fake(), _cfg(system_prompt="word " * 10_000))


# --- an unpriced minute refuses before the vendor --------------------------------------


async def test_publish_refuses_while_the_platform_minute_is_unpriced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(engine_limits, "engine_minute_is_billable", _unpriced)
    tenant_id, agent_id = await _agent_with_script("Greet in Telugu, then book.")
    engine = _counting_bolna()
    with selected(engine), pytest.raises(ProblemError) as caught:
        async with tenant_session(tenant_id) as session:
            await publish_agent(session, tenant_id=tenant_id, agent_id=agent_id)
    assert caught.value.code == engine_limits.MINUTE_UNPRICED
    assert engine.writes == []


async def test_an_unpriced_minute_tells_the_client_plainly_and_the_operator_by_alert(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The refusal is read by a client, who cannot open the ops console; the remedy and the
    console path go to the operator on the alert."""
    raised: list[tuple[str, str, str | None]] = []

    def _alert(stage: str, code: str, *, detail: str | None = None, **ids: str) -> None:
        raised.append((stage, code, detail))

    monkeypatch.setattr(engine_limits, "engine_minute_is_billable", _unpriced)
    monkeypatch.setattr(engine_limits, "alert", _alert)
    with pytest.raises(ProblemError) as caught:
        async with tenant_session(uuid.uuid4()) as session:
            await engine_limits.refuse_unpriced_engine(session, _counting_bolna())

    client_text = " ".join(
        str(part) for part in (caught.value.title, caught.value.detail, caught.value.remediation)
    )
    assert "We've been told" in client_text
    assert "ops console" not in client_text and "configuration" not in client_text
    assert [(stage, code) for stage, code, _ in raised] == [
        ("CORE_LOGIC", engine_limits.PUBLISH_REFUSED_UNPRICED_ALARM)
    ]
    assert "Voice engine, Per-minute rates" in (raised[0][2] or "")


# --- the read-back ------------------------------------------------------------------------


def _snapshot(cfg: AgentConfig, prompt: str) -> AgentSnapshot:
    return AgentSnapshot(
        engine_agent_ref="bolna:ag_test",
        system_prompt=prompt,
        system_prompt_readable=True,
        greeting=cfg.opening_line,
        greeting_readable=True,
        handoff_destinations_readable=True,
    )


def test_a_held_prompt_with_both_rules_is_applied() -> None:
    cfg = _cfg(direction="inbound")
    verdict = judge(bolna_fake(), cfg, _snapshot(cfg, compose_engine_prompt(cfg)))
    assert verdict.state == "applied"


@pytest.mark.parametrize("marker", [CONFIDENTIALITY_MARKER, TRUTHFUL_ANSWER_MARKER])
def test_instructions_read_back_without_a_rule_are_refused(marker: str) -> None:
    cfg = _cfg(direction="inbound")
    held = compose_engine_prompt(cfg)
    assert marker in held
    verdict = judge(bolna_fake(), cfg, _snapshot(cfg, held.replace(marker, "")))
    assert verdict.state == "not_applied"

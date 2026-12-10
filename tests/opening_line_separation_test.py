"""The opening notices and the opening line are separate things (D-708).

The two switches decide only whether the AI disclosure and the recording notice are said
BEFORE the agent's opening line. They never remove, add or replace the opening line, which
is the greeting in the agent's script. What a caller hears first is therefore
[AI notice if on] + [recording notice if on] + opening line; with both off, the opening
line alone. The truthful answer to a caller who asks is untouched by any of it.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from apps.api.agents.engine_limits import (
    OPENING_REQUIRED,
    refuse_over_engine_limits,
)
from apps.api.agents.roster import agent_out
from apps.api.agents.verification import judge
from apps.api.compliance.disclosure import AI_DISCLOSURE_TEMPLATES
from apps.api.core.errors import ProblemError
from apps.api.engine.bolna import wire_text
from apps.api.engine.fake import FakeEngine
from apps.api.engine.hosted_platform import engine_greeting
from calevate_shared.call_script import CallScript, compile_call_script, opening_line_of
from calevate_shared.engine import (
    TRUTHFUL_ANSWER_MARKER,
    AgentConfig,
    AgentSnapshot,
    CallContext,
    compose_engine_prompt,
    compose_first_utterance,
    join_first_words,
)
from calevate_shared.engine_scope import vendor_id
from calevate_shared.spoken_guard import opens_with_greeting
from tests.agent_config_fixtures import _cfg
from tests.engine_subjects.bolna import BolnaDouble, over
from tests.publish_fixtures import bolna_fake
from tests.studio_voice_tuning_test import bolna_keys  # noqa: F401  (fixture)

NOTICES = "Idi Sunrise Clinic AI assistant. Ee call record avutundi."
GREETING = "Namaskaram! Sunrise Clinic, meeku ela sahayam cheyagalanu?"


def _script(opening: str = GREETING) -> str:
    return compile_call_script(CallScript(opening_line=opening))


def _config(*, notices: str = NOTICES, opening: str = GREETING, **kw: Any) -> AgentConfig:
    base: dict[str, Any] = {
        "tenant_id": str(uuid.uuid4()),
        "agent_id": str(uuid.uuid4()),
        "name": "Sunrise Clinic receptionist",
        "direction": "both",
        "system_prompt": _script(opening),
        "opening_line": notices,
    }
    return AgentConfig(**{**base, **kw})


# --- reading the opening line out of a script -----------------------------------------


def test_the_opening_line_is_read_back_from_the_compiled_script() -> None:
    assert opening_line_of(_script()) == GREETING
    assert opening_line_of(_script("")) == ""
    assert opening_line_of(None) == ""
    # A free-text script without the section has no opening line of its own.
    assert opening_line_of("[IDENTITY] You are the receptionist.") == ""


def test_the_opening_section_ends_at_the_next_section_wherever_it_sits() -> None:
    body = (
        "[IDENTITY] Receptionist.\n[T0 FACTS]\nOpen 9 to 6.\n[OPENING]\nHello there.\n[FAQ]\nQ: x"
    )
    assert opening_line_of(body) == "Hello there."


# --- what a caller hears first --------------------------------------------------------


@pytest.mark.parametrize(
    ("notices", "opening", "expected"),
    [
        (NOTICES, GREETING, f"{GREETING} {NOTICES}"),
        ("", GREETING, GREETING),  # both switches off: the greeting still opens the call
        (NOTICES, "", NOTICES),
        ("", "", ""),
    ],
)
def test_first_words_are_the_opening_line_then_the_notices(
    notices: str, opening: str, expected: str
) -> None:
    """Where the agent does not introduce itself (D-865 is `opening_introduction_test`)."""
    assert join_first_words(notices, opening, ai_notice="", language="te-IN") == expected
    assert compose_first_utterance(_config(notices=notices, opening=opening)) == expected


def test_switching_both_notices_off_never_touches_the_truthful_answer() -> None:
    prompt = compose_engine_prompt(_config(notices=""))
    assert TRUTHFUL_ANSWER_MARKER in prompt


def test_the_notice_templates_carry_no_greeting_word() -> None:
    """A greeting word in a notice made it read as the greeting and doubled the hello."""
    for template in AI_DISCLOSURE_TEMPLATES.values():
        assert not opens_with_greeting(template), template
        assert any(ai in template for ai in ("AI assistant", "ఏఐ అసిస్టెంట్", "एआई असिस्टेंट")), template


# --- Bolna: one greeting field holds the whole first words ---------------------------


def _bolna_cfg(**kw: Any) -> AgentConfig:
    return _cfg(
        engine_voice_id="sarvam-v3-priya",
        webhook_url="https://hooks.calevate.example/hooks/v1/engine/bolna",
        **kw,
    )


async def _created_greeting(cfg: AgentConfig) -> str:
    vendor = BolnaDouble()
    ref = await over(vendor).create_agent(cfg)
    return wire_text(str(vendor.agents[vendor_id(ref)]["agent_welcome_message"]))


@pytest.mark.usefixtures("bolna_keys")
async def test_the_engine_greeting_is_the_opening_line_then_the_notices() -> None:
    cfg = _bolna_cfg(system_prompt=_script(), opening_line=NOTICES)
    assert await _created_greeting(cfg) == f"{GREETING} {NOTICES}"


@pytest.mark.usefixtures("bolna_keys")
async def test_with_both_notices_off_the_engine_still_greets_with_the_opening_line() -> None:
    cfg = _bolna_cfg(system_prompt=_script(), opening_line="")
    assert await _created_greeting(cfg) == GREETING


@pytest.mark.usefixtures("bolna_keys")
async def test_an_outbound_call_fills_the_opening_lines_variables() -> None:
    held = "Namaskaram {{lead_name}}, Sunrise Clinic nundi call chestunnanu."

    async def dial(ctx: CallContext) -> str:
        vendor = BolnaDouble()
        engine = over(vendor)
        ref = await engine.create_agent(_bolna_cfg(system_prompt=_script(held), opening_line=""))
        await engine.start_outbound_call(
            ref,
            "+919876543210",
            ctx.model_copy(
                update={
                    "call_id": "0199a0b0-0000-7000-8000-0000000000aa",
                    "from_e164": "+918035739222",
                }
            ),
        )
        (body,) = vendor.sent("POST", "/call")
        return str(body["user_data"]["first_words"])

    assert await dial(CallContext(lead_name="Asha")) == (
        "Namaskaram Asha, Sunrise Clinic nundi call chestunnanu."
    )
    # Unfilled: the braces are never spoken and the gap they leave is closed.
    assert await dial(CallContext()) == "Namaskaram, Sunrise Clinic nundi call chestunnanu."


# --- the publish limits measure what the engine will speak ----------------------------


def test_an_outbound_agent_with_notices_off_but_an_opening_line_publishes() -> None:
    refuse_over_engine_limits(bolna_fake(), _config(notices="", direction="outbound"))


def test_the_refusal_asks_for_an_opening_line_not_for_a_notice() -> None:
    with pytest.raises(ProblemError) as caught:
        refuse_over_engine_limits(
            bolna_fake(), _config(notices="", opening="", direction="outbound")
        )
    problem = caught.value
    assert problem.code == OPENING_REQUIRED
    text = f"{problem.title} {problem.detail} {problem.remediation}"
    assert "opening line" in (problem.remediation or "")
    assert "Switch on" not in text and "switched off" not in text


def test_an_engine_whose_model_greets_holds_the_notices_alone() -> None:
    """The owned runtime speaks the notices and the model then greets from [OPENING]."""
    cfg = _config()
    words = {"notices": cfg.opening_line, "first_words": compose_first_utterance(cfg)}
    assert engine_greeting(FakeEngine(), **words) == NOTICES
    assert engine_greeting(bolna_fake(), **words) == f"{GREETING} {NOTICES}"


# --- the read-back compares against the same first words ------------------------------


def _snapshot(cfg: AgentConfig, greeting: str) -> AgentSnapshot:
    return AgentSnapshot(
        engine_agent_ref="ag_1",
        system_prompt=compose_engine_prompt(cfg),
        system_prompt_readable=True,
        greeting=greeting,
        greeting_readable=True,
    )


def test_an_engine_still_holding_only_the_notices_is_not_applied() -> None:
    cfg = _config()
    engine = bolna_fake()
    assert judge(engine, cfg, _snapshot(cfg, f"{GREETING} {NOTICES}")).disclosure_applied is True
    assert judge(engine, cfg, _snapshot(cfg, NOTICES)).disclosure_applied is False


def test_with_both_notices_off_the_engine_must_hold_the_opening_line() -> None:
    cfg = _config(notices="")
    engine = bolna_fake()
    assert judge(engine, cfg, _snapshot(cfg, GREETING)).disclosure_applied is True
    assert judge(engine, cfg, _snapshot(cfg, "")).disclosure_applied is False


# --- the client is shown both halves --------------------------------------------------


def test_the_roster_serves_the_notices_the_opening_line_and_the_first_words() -> None:
    row = (
        uuid.uuid4(),  # 0 id
        "Receptionist",
        "inbound",
        "draft",
        "te-IN",
        NOTICES,  # 5 legacy bundle
        "fake",
        None,
        None,  # 8 extraction fields
        "Idi Sunrise Clinic AI assistant.",  # 9
        False,  # 10 AI notice off
        "Ee call record avutundi.",  # 11
        False,  # 12 recording notice off
        None,  # 13 archived_at
        0,  # 14 numbers
        None,  # 15 agent model
        None,  # 16 account model
        "I keep a short note.",  # 17
        False,  # 18 memory off
        None,  # 19 engine voice
        None,  # 20 engine model
        _script(),  # 21 applied script body
        None,  # 22 extra reply languages
        0,  # 23 extraction schema version
        None,  # 24 caller-memory statement version accepted
        False,  # 25 caller follows along on a screen
        "Sunrise Clinic",  # 26 business name
        "support",  # 27 purpose
    )
    out = agent_out(row)
    assert out.opening_line == ""
    assert out.script_opening_line == GREETING
    assert out.first_words == GREETING

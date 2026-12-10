"""D-1026: a placed call tells the model the words it actually opened with.

One engine agent serves every dial of a campaign or line and quotes one greeting, while a dial
may open with the campaign's second opening or a name check instead. The dial sends its own
first words as THIS CALL's "Said first", and START OF THE CALL says those replace the quote.
"""

from __future__ import annotations

import pytest
from calevate_shared.engine import (
    SAID_FIRST_LINE,
    SAID_FIRST_RULE,
    START_OF_CALL_HEADER,
    THIS_CALL_HEADER,
    AgentConfig,
    CallContext,
    compose_engine_prompt,
    said_first_values,
)
from tests.agent_config_fixtures import _cfg as _base_cfg
from tests.engine_subjects.bolna import BolnaDouble, over
from tests.studio_voice_tuning_test import bolna_keys  # noqa: F401  (fixture)

SECOND = "Namaskaram Asha garu, a quick call about the offer you asked for. Is now a good time?"


async def _dial(ctx: CallContext) -> dict[str, str]:
    """The values one Bolna dial filled, from an agent greeting with its own words."""
    vendor = BolnaDouble()
    engine = over(vendor)
    ref = await engine.create_agent(
        _base_cfg(
            opening_line="Namaskaram, Sunrise nunchi.",
            engine_voice_id="sarvam-v3-priya",
            webhook_url="https://hooks.calevate.example/hooks/v1/engine/bolna",
        )
    )
    await engine.start_outbound_call(
        ref,
        "+919876543210",
        ctx.model_copy(
            update={"call_id": "0199a0b0-0000-7000-8000-0000000000aa", "from_e164": "+918035739222"}
        ),
    )
    (body,) = vendor.sent("POST", "/call")
    values: dict[str, str] = body["user_data"]
    return values


@pytest.mark.usefixtures("bolna_keys")
async def test_a_dial_with_its_own_first_words_sends_them_as_said_first() -> None:
    values = await _dial(CallContext(lead_name="Asha", opening=SECOND))
    assert values["first_words"] == SECOND
    assert values["said"] == SECOND
    assert not values.get("said_2")


@pytest.mark.usefixtures("bolna_keys")
async def test_a_dial_on_the_agents_own_greeting_sends_no_said_first() -> None:
    values = await _dial(CallContext())
    assert not values.get("said") and not values.get("said_2")


def test_a_long_opening_is_split_on_a_word_across_the_two_values() -> None:
    opening = " ".join(["the east facing two bedroom flat you asked about"] * 6)
    values = said_first_values(opening)
    assert all(len(v) <= 150 for v in values.values())
    assert opening.startswith(f"{values['said']} {values['said_2']}")
    assert opening[len(values["said"])] == " ", "cut mid-word"


def _cfg(**kw: object) -> AgentConfig:
    return AgentConfig(
        tenant_id="t",
        agent_id="a",
        name="Sunrise",
        system_prompt="[OPENING]\nNamaskaram, Sunrise nunchi. Is now a good time?",
        opening_line="Idi AI assistant.",
        **kw,  # type: ignore[arg-type]
    )


def test_an_agent_that_places_calls_reads_said_first_beside_its_quoted_greeting() -> None:
    for cfg in (
        _cfg(direction="outbound"),
        _cfg(direction="inbound", places_call_backs=True),
    ):
        prompt = compose_engine_prompt(cfg)
        start = prompt[prompt.index(START_OF_CALL_HEADER) :]
        quoted_end = start.index('".') + 2
        assert start[quoted_end:].startswith(SAID_FIRST_RULE), cfg.direction
        assert SAID_FIRST_LINE in prompt[prompt.rindex(THIS_CALL_HEADER) :]


def test_an_answering_agent_that_places_no_calls_reads_neither() -> None:
    prompt = compose_engine_prompt(_cfg(direction="inbound"))
    assert SAID_FIRST_RULE not in prompt and SAID_FIRST_LINE not in prompt

"""D-1027: a campaign sets only its script language; every other call setting is its agent's."""

from __future__ import annotations

from decimal import Decimal

import pytest
from apps.api.campaigns.settings import apply_overrides, clean_overrides
from apps.api.core.errors import ProblemError

#: What a campaign saved before D-1027 could hold.
STORED = {
    "language_primary": "hi-IN",
    "speaking_speed": "1.3",
    "max_call_duration_s": 300,
    "nudge_after_seconds": 5,
}


def test_a_stored_speed_or_call_setting_no_longer_reaches_the_campaigns_calls() -> None:
    agent = {
        "language_primary": "te-IN",
        "voice_tuning": (Decimal("0.9"), None, None, None, None),
        "max_call_duration_s": 900,
        "call_settings": None,
    }
    row = apply_overrides(agent, STORED)
    assert row["language_primary"] == "hi-IN"
    assert row["voice_tuning"] == agent["voice_tuning"]
    assert row["max_call_duration_s"] == 900
    assert row["call_settings"] is None
    assert row["campaign_overrides"] == {"language_primary": "hi-IN"}


@pytest.mark.parametrize("key", ["speaking_speed", "max_call_duration_s", "nudge_after_seconds"])
def test_a_save_of_a_call_setting_on_a_campaign_is_refused(key: str) -> None:
    with pytest.raises(ProblemError) as refused:
        clean_overrides({key: STORED[key]})
    assert refused.value.code == "campaign_setting_invalid"


async def test_a_campaign_in_its_own_language_keeps_the_step_examples_written_in_it() -> None:
    """The compile keeps only the step examples in the call's languages, so it must read the
    campaign's language: compiled with the agent's, a Hindi campaign on a Telugu agent lost
    its Hindi examples and carried Telugu ones its calls never speak."""
    import json

    from apps.api.agents.service import campaign_agent_row
    from apps.api.db.session import tenant_session
    from calevate_shared.call_script import CallScript, ConversationStage, StepExamples
    from sqlalchemy import text
    from tests.campaign_controls_test import _account, _campaign

    hindi, telugu = (
        "Namaste ji, aapka order kal aayega.",
        "Namaskaram andi, mee order repu vastundi.",
    )
    stage = ConversationStage(
        id="s",
        name="Order",
        instruction="Tell them when their order arrives.",
        examples={
            "hi-IN": StepExamples(turns=[hindi, "Haan ji.", "Dhanyavaad."]),
            "te-IN": StepExamples(turns=[telugu, "Avunu andi.", "Dhanyavaadalu."]),
        },
    )
    account = await _account()
    campaign_id = await _campaign(account)
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text(
                "UPDATE agents SET language_primary = 'te-IN', languages_extra = '{}' WHERE id = :a"
            ),
            {"a": account.agent_id},
        )
        await session.execute(
            text(
                "UPDATE campaigns SET script = CAST(:s AS jsonb), "
                "settings_overrides = CAST(:o AS jsonb) WHERE id = :c"
            ),
            {
                "s": CallScript(schema_version=2, stages=[stage]).model_dump_json(),
                "o": json.dumps({"language_primary": "hi-IN"}),
                "c": campaign_id,
            },
        )
        row = await campaign_agent_row(
            session, tenant_id=account.tenant_id, campaign_id=campaign_id
        )
    assert row["language_primary"] == "hi-IN"
    assert hindi in row["prompt"]
    assert telugu not in row["prompt"]


def test_a_campaign_main_language_is_one_of_the_offered_tags() -> None:
    """The picker offers `client_language_tags()` (BCP-47 tags, `hi-IN`). The main language
    was checked against the speech stack's ids (`hindi`) instead, so every tag the picker
    offered was refused and an id no engine reads was stored."""
    assert clean_overrides({"language_primary": "hi-IN"}) == {"language_primary": "hi-IN"}
    for refused in ("hindi", "ta-IN"):
        with pytest.raises(ProblemError) as caught:
            clean_overrides({"language_primary": refused})
        assert caught.value.code == "campaign_setting_invalid"


async def test_a_campaign_whose_own_language_is_not_offered_is_not_published() -> None:
    """The publish gate read the agent's main language only; a campaign speaks its own."""
    import json

    from apps.api.agents.service import _campaign_holder, _campaign_publishable
    from apps.api.db.session import tenant_session
    from calevate_shared.call_script import CallScript
    from sqlalchemy import text
    from tests.campaign_controls_test import _account, _campaign

    account = await _account()
    campaign_id = await _campaign(account)
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text(
                "UPDATE campaigns SET script = CAST(:s AS jsonb), "
                "settings_overrides = CAST(:o AS jsonb) WHERE id = :c"
            ),
            {
                "s": CallScript(opening_line="Namaste.").model_dump_json(),
                # Stored around the save check: a staged language not offered to this account.
                "o": json.dumps({"language_primary": "ta-IN"}),
                "c": campaign_id,
            },
        )
        holder = await _campaign_holder(session, campaign_id)
        with pytest.raises(ProblemError) as caught:
            await _campaign_publishable(session, tenant_id=account.tenant_id, holder=holder)
    assert caught.value.code == "agent_language_not_offered"

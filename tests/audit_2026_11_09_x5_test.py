"""A dial refused before it was placed is proven not placed (audit 9 Nov 2026, lane X5).

X5-01: a dial the adapter refused BEFORE it asked the vendor to ring (the agent or its
calling version could not be read, or it had no opening line) raised a code
`DIAL_NOT_PLACED_CODES` did not hold. `dispatch_call` then read it as "the phone may have
rung": the campaign contact was finished for good with an escalation, and the intent row
stayed `queued`, holding an outbound line, for a call nobody placed. A throttled agent read
was also reworded as a missing agent, which sent the owner to republish.
"""

from __future__ import annotations

import httpx
import pytest
from apps.api.agents.service import dial_was_not_placed
from apps.api.campaigns import service as campaigns
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session
from apps.api.engine.capabilities import DIAL_PRECONDITION_FAILED
from apps.api.engine.fake import FakeEngine
from apps.workers import campaign_dispatch
from apps.workers.campaign_dispatch import _refused_on_our_side
from calevate_shared.engine import CallContext
from sqlalchemy import text
from tests.agent_config_fixtures import _cfg
from tests.dispatch_budget_test import (
    _contacts,
    _daytime,  # noqa: F401  (autouse: the dial runs inside calling hours)
    _dlt_rows,
    _launched_campaign,
    _settle_what_this_module_started,  # noqa: F401  (autouse: leaves no running campaign)
    _tenant,
)
from tests.engine_subjects.bolna import BolnaDouble, over
from tests.studio_voice_tuning_test import bolna_keys  # noqa: F401  (fixture)

TO = "+919876543210"
#: Bolna's routes the dial reads before it asks for the call.
VERSIONS = "/v2/agent/{agent_id}/versions"
AGENT = "/v2/agent/{agent_id}"


def _throttled() -> httpx.Response:
    # A wait past the ladder's ceiling, so the ladder stops at once rather than sleeping.
    return httpx.Response(429, headers={"Retry-After": "60"}, json={"message": "Slow down."})


async def _refusal(answers: dict[str, httpx.Response], *, opening: str = "") -> ProblemError:
    """A Bolna dial of an agent with `opening` as its first words, the routes in `answers`
    answering as given; the refusal it raised."""
    vendor = BolnaDouble()
    engine = over(vendor)
    ref = await engine.create_agent(
        _cfg(
            opening_line=opening,
            system_prompt="You are the receptionist.",
            engine_voice_id="sarvam-v3-priya",
            webhook_url="https://hooks.calevate.example/hooks/v1/engine/bolna",
        )
    )
    for route, answer in answers.items():
        vendor.next_answers[route] = [answer]
    ctx = CallContext(call_id="0199a0b0-0000-7000-8000-0000000000aa", from_e164="+918035739222")
    with pytest.raises(ProblemError) as raised:
        await engine.start_outbound_call(ref, TO, ctx)
    assert vendor.sent("POST", "/call") == [], "nothing may be dialled"
    return raised.value


@pytest.mark.usefixtures("bolna_keys")
@pytest.mark.parametrize(
    "answers",
    [
        {VERSIONS: httpx.Response(503, json={"message": "x"})},
        {VERSIONS: httpx.Response(502, json={"message": "x"})},
        {AGENT: httpx.Response(503, json={"message": "x"})},
        {},
    ],
    ids=["versions-unavailable", "versions-bad-gateway", "agent-unavailable", "no-opening"],
)
async def test_a_dial_whose_opening_could_not_be_read_is_proven_not_placed(
    answers: dict[str, httpx.Response],
) -> None:
    refusal = await _refusal(answers)
    assert refusal.code == DIAL_PRECONDITION_FAILED
    assert dial_was_not_placed(refusal), refusal.detail
    assert _refused_on_our_side(refusal)
    assert "missing" not in (refusal.detail or "")
    assert "Publish" not in (refusal.remediation or "")


@pytest.mark.usefixtures("bolna_keys")
async def test_a_throttled_agent_read_stays_a_throttle() -> None:
    refusal = await _refusal({VERSIONS: _throttled()}, opening="Hello.")
    assert refusal.code == "engine_rate_limited"
    assert dial_was_not_placed(refusal)


class _UnbuildableDialEngine(FakeEngine):
    """An adapter's own refusal of a dial it could not build, raised where it is."""

    async def start_outbound_call(self, ref: str, to: str, ctx: CallContext) -> str:
        raise ProblemError(
            kind="business_rule",
            code=DIAL_PRECONDITION_FAILED,
            title="This call could not be placed",
            detail="The agent could not be read, so nobody was called.",
            remediation="Try again in a minute.",
        )


async def test_a_campaign_contact_whose_dial_was_never_built_keeps_its_place(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, agent_id = await _tenant()
    number_id, template_id = await _dlt_rows(tenant_id, agent_id)
    campaign_id = await _launched_campaign(
        tenant_id, agent_id, number_id, template_id, name="Unbuilt", phones=("9876690001",)
    )
    monkeypatch.setattr("apps.api.agents.service.get_engine", lambda: _UnbuildableDialEngine())

    result = await campaign_dispatch._dispatch_for_campaign(
        tenant_id, campaign_id, 3, campaigns.DEFAULT_RETRY_POLICY
    )

    assert result["dialled"] == 0 and result["exhausted"] == 0, result
    assert await _contacts(tenant_id, campaign_id) == [("pending", 0)]
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(text("SELECT status FROM calls WHERE direction = 'outbound'"))
        ).all()
    assert [str(r[0]) for r in rows] == ["failed"], "the intent row must not hold a line"

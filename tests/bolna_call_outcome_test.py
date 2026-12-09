"""What a Bolna call came to, as the call row, the campaign and a recall read it (D-1097).

Bolna's statuses and ends are `post-call/termination-reasons.md` and `api-reference/errors.md`
in `bolna-findings/snapshots/2026-12-02/pages/docs/`; Bolna itself is
`tests/engine_subjects/bolna.BolnaDouble`.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from apps.api.db.session import tenant_session
from apps.api.engine.vendor_http import EngineRejectedError
from apps.workers import pipeline
from calevate_shared.engine import RecallOutcome
from calevate_shared.engine_scope import named_handle
from sqlalchemy import text
from tests.engine_subjects.bolna import BolnaDouble, completed_call, over
from tests.smoke_pipeline_test import _seed_tenant


def _read(execution: str = "e-1", **changes: Any) -> Any:
    return over(BolnaDouble())._snapshot(
        completed_call(execution, agent="a-1", to="+919876543210", frm=None, **changes)
    )


async def test_a_voicemail_that_dropped_the_line_first_is_filed_as_a_voicemail() -> None:
    """`call-disconnected` comes before the end. Filed as `completed`, the row kept it: the
    upsert lets only `completed` replace an ended status."""
    execution = str(uuid.uuid4())
    tenant_id, agent_id = await _seed_tenant(f"bolna_{uuid.uuid4().hex[:10]}")
    dropped = _read(
        execution,
        status="call-disconnected",
        termination_reason=None,
        conversation_duration=None,
    )
    ended = _read(execution, termination_reason="voicemail_reached", conversation_duration=0)
    call_id = await pipeline._upsert_call(tenant_id, agent_id, dropped, None)
    assert await pipeline._upsert_call(tenant_id, agent_id, ended, None) == call_id
    async with tenant_session(tenant_id) as session:
        status = await session.scalar(
            text("SELECT status FROM calls WHERE id = :id"), {"id": call_id}
        )
    assert status == "voicemail"


@pytest.mark.parametrize(
    ("reason", "not_placed"),
    [
        ("concurrency_limit_reached", "refused"),
        ("rate_limited", "refused"),
        ("platform_error", "refused"),
        ("provider_error", "refused"),
        ("canceled_via_api", "refused"),
        ("insufficient_balance", "refused"),
        # Placed, and the network or the person did not take it: an attempt of theirs.
        ("network_error", None),
        ("number_unreachable", None),
        ("busy", None),
    ],
)
def test_a_call_bolna_never_dialed_spends_none_of_the_persons_attempts(
    reason: str, not_placed: str | None
) -> None:
    """`campaign_dispatch.resolve_campaign_contact` gives the attempt back for `refused`, and
    pacing counts only calls with no `not_placed_reason`."""
    snapshot = _read(
        status="failed",
        termination_reason=reason,
        conversation_duration=0,
        telephony_data=_UNRUNG_LINE,
    )
    assert snapshot.not_placed_reason == not_placed


#: The phone company's part of a dial that never reached a phone.
_UNRUNG_LINE = {"to_number": "+919876543210", "provider": "plivo", "call_type": "outbound"}


@pytest.mark.parametrize("rang", [{"ring_duration": 14}, {"duration": "21"}])
@pytest.mark.parametrize("reason", ["platform_error", "provider_error", "canceled_via_api"])
def test_a_call_that_rang_before_failing_spends_the_persons_attempt(
    reason: str, rang: dict[str, Any]
) -> None:
    """FAILS IF: a dial the phone company reports ringing or on the line, which then failed
    before any conversation, is filed as never placed. Its attempt would be given back and
    pacing would not count it, so the same person could be rung again past their limit."""
    snapshot = _read(
        status="error",
        termination_reason=reason,
        conversation_duration=0,
        telephony_data={**_UNRUNG_LINE, **rang},
    )
    assert snapshot.not_placed_reason is None


def test_an_account_refusal_is_never_placed_whatever_the_line_reports() -> None:
    snapshot = _read(
        status="failed",
        termination_reason="insufficient_balance",
        conversation_duration=0,
        telephony_data={**_UNRUNG_LINE, "duration": "3"},
    )
    assert snapshot.not_placed_reason == "refused"


def _held(double: BolnaDouble, status: str) -> str:
    execution = str(uuid.uuid4())
    double.executions[execution] = completed_call(
        execution, agent="a-1", to="+919876543210", frm=None, status=status
    )
    return execution


@pytest.mark.parametrize(
    ("status", "outcome", "stop_sent"),
    [
        ("queued", RecallOutcome.PREVENTED, True),
        ("initiated", RecallOutcome.ALREADY_RUNNING, False),
        ("ringing", RecallOutcome.ALREADY_RUNNING, False),
        ("in-progress", RecallOutcome.ALREADY_RUNNING, False),
        ("no-answer", RecallOutcome.ALREADY_RUNNING, False),
        # "Manually stopped via API" (`errors.md`) and "stopped mid-execution"
        # (`get_execution.md`) disagree on whether it rang, so it is not read as prevented.
        ("stopped", RecallOutcome.UNKNOWN, False),
        ("balance-low", RecallOutcome.UNKNOWN, False),
    ],
)
async def test_a_recall_sends_a_stop_only_for_a_dial_still_waiting(
    status: str, outcome: RecallOutcome, stop_sent: bool
) -> None:
    """Bolna's stop is for "a queued or scheduled call" (`calls/stop_call.md`); asked of a dial
    already ringing it is refused, and the DNC recall reported that number as undetermined."""
    double = BolnaDouble()
    execution = _held(double, status)
    assert await over(double).end_call(named_handle("bolna", execution)) is outcome
    assert bool(double.sent("POST", f"/call/{execution}/stop")) is stop_sent


@pytest.mark.parametrize(
    ("after", "outcome"),
    [
        ("initiated", RecallOutcome.ALREADY_RUNNING),
        ("ringing", RecallOutcome.ALREADY_RUNNING),
        ("failed", RecallOutcome.UNKNOWN),
        ("queued", None),
    ],
)
async def test_a_dial_that_began_between_the_read_and_the_stop_is_told_as_rung(
    after: str, outcome: RecallOutcome | None
) -> None:
    """FAILS IF: Bolna's 400 to a stop on a dial that had just started ringing reaches the
    recall as an error, which files the dial as one the platform refused to stop rather than
    one already running. A dial still waiting after the refusal was not stopped and raises."""
    double = BolnaDouble()
    execution = _held(double, "queued")

    def racing(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/stop"):
            double.executions[execution]["status"] = after
            return httpx.Response(400, json={"error": 400, "message": "unexpected error"})
        return double(request)

    engine = over(racing)
    handle = named_handle("bolna", execution)
    if outcome is None:
        with pytest.raises(EngineRejectedError):
            await engine.end_call(handle)
    else:
        assert await engine.end_call(handle) is outcome

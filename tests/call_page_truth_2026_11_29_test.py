"""What the 29 Nov 2026 set-up call left on its call page.

A set-up call reached its campaign's goal (every step done) and the caller asked to be called
back in two days, which the agent booked. The page headed the call "Call-back booked". The
call page now leads with the goal (`apps/web/src/lib/callReview.verdictLead`); the stored tag
stays the call back, because decision 6 (a promise made to a caller outranks every reading)
files the call under it and the call log's call-back filter reads that tag.
"""

from __future__ import annotations

from apps.api.crm.outcomes import CallFacts, derive_outcome


def _facts(**over: object) -> CallFacts:
    base: dict[str, object] = {
        "status": "completed",
        "duration_s": 355,
        "caller_turns": 30,
        "callback_booked": True,
        "handoff_outcome": None,
        "hint": "answered",
        "callback_requested": True,
        "out_of_scope": False,
        "next_step_due": True,
        "next_step_by": "business",
    }
    base.update(over)
    return CallFacts(**base)  # type: ignore[arg-type]


def test_a_booked_call_back_still_files_the_call_whatever_the_reading() -> None:
    for hint in ("answered", "needs_you", None):
        assert derive_outcome(_facts(hint=hint)) == "call_back_booked"


def test_without_the_booking_the_same_call_reads_as_before() -> None:
    assert derive_outcome(_facts(callback_booked=False)) == "needs_you"
    nothing_left = _facts(callback_booked=False, callback_requested=False, next_step_due=False)
    assert derive_outcome(nothing_left) == "answered"

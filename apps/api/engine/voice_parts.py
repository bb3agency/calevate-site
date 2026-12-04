"""One call our loop had more than once (D-1098).

A caller put through to a person who does not pick up comes back to the agent, on a new audio
stream and perhaps on another process of the loop. So does one whose stream broke (D-1104). Each
time on the line is a PART, reported on its own clock. Here the parts are one call again: one
transcript on the call's clock, one count of what was spent. Nothing downstream knows there was a
break.
"""

from __future__ import annotations

from collections.abc import Sequence

from calevate_shared.voice_session import CallReport, CallSpend, ReportedTurn
from pydantic import BaseModel, ConfigDict

#: What `CallReport` holds at the most.
_MOST: int = 2000


class CallPart(BaseModel):
    """A part that is over: when it began on the call's clock, how long our loop was on it, and
    what the loop said about it, which may come after the next part has begun."""

    model_config = ConfigDict(extra="ignore")

    began_ms: int
    seconds: float
    report: CallReport | None = None
    #: The stream broke. Otherwise the part ended with a transfer nobody picked up.
    dropped: bool = False
    #: `report` is the loop's last word on the part, and not only what it had said when it was lost.
    reported: bool = True


def on_the_calls_clock(report: CallReport, began_ms: int) -> CallReport:
    if not began_ms:
        return report
    turns = [
        turn.model_copy(
            update={
                "start_ms": turn.start_ms + began_ms,
                "end_ms": None if turn.end_ms is None else turn.end_ms + began_ms,
            }
        )
        for turn in report.turns
    ]
    timings = [
        timing.model_copy(
            update={
                "caller_stopped_ms": None
                if timing.caller_stopped_ms is None
                else timing.caller_stopped_ms + began_ms
            }
        )
        for timing in report.timings
    ]
    return report.model_copy(update={"turns": turns, "timings": timings})


def one_report(reports: Sequence[CallReport]) -> CallReport:
    """Reports of one call, each on the call's clock, as the one report of it. How the call ended
    is how its last part ended."""
    ordered = sorted(reports, key=lambda report: report.ended_at)
    last = ordered[-1]
    if len(ordered) == 1:
        return last
    timings = [timing for report in ordered for timing in report.timings]
    return last.model_copy(
        update={
            "answered_at": min(report.answered_at for report in ordered),
            "turns": sorted(
                (turn for report in ordered for turn in report.turns),
                key=lambda turn: turn.start_ms,
            )[:_MOST],
            "timings": [
                timing.model_copy(update={"turn": number})
                for number, timing in enumerate(timings[:_MOST])
            ],
            "spend": CallSpend(
                **{
                    name: sum(getattr(report.spend, name) for report in ordered)
                    for name in CallSpend.model_fields
                }
            ),
            "interruptions": sum(report.interruptions for report in ordered),
            "failed_provider": next(
                (report.failed_provider for report in ordered if report.failed_provider), ""
            ),
            "recorded": any(report.recorded for report in ordered),
        }
    )


def earlier_report(parts: Sequence[CallPart]) -> CallReport | None:
    told = [on_the_calls_clock(p.report, p.began_ms) for p in parts if p.report is not None]
    return one_report(told) if told else None


def earlier_turns(parts: Sequence[CallPart]) -> list[ReportedTurn]:
    told = earlier_report(parts)
    return told.turns if told is not None else []


__all__ = [
    "CallPart",
    "earlier_report",
    "earlier_turns",
    "on_the_calls_clock",
    "one_report",
]

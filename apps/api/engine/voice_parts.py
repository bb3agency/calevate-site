"""One call our loop had more than once (D-1098).

A caller put through to a person who does not pick up comes back to the agent, on a new audio
stream and perhaps on another process of the loop. So does one whose stream broke (D-1122). Each
time on the line is a PART, reported on its own clock. Here the parts are one call again: one
transcript on the call's clock, one count of what was spent. Nothing downstream knows there was a
break.
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict
from whyb_shared.speech_stops import summed
from whyb_shared.voice_session import CallReport, CallSpend, ServiceTiming

#: What `CallReport` holds at the most.
_MOST: int = 2000
_MOST_TOOL_RUNS: int = 200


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
    #: It ran on Pipecat Cloud (`CallFacts.on_cloud`).
    on_cloud: bool = False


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
    runs = [run.model_copy(update={"at_ms": run.at_ms + began_ms}) for run in report.tool_runs]
    return report.model_copy(update={"turns": turns, "tool_runs": runs, "timings": timings})


def _summed(spends: Sequence[CallSpend]) -> CallSpend:
    return CallSpend(
        **{name: sum(getattr(spend, name) for spend in spends) for name in CallSpend.model_fields}
    )


def _service_timings(reports: Sequence[CallReport]) -> list[ServiceTiming]:
    """One figure per provider and measure across the parts. The parts' measurements are gone,
    so the call's own percentiles cannot be taken again: the median is the parts' medians
    weighted by how many each measured, which lies between the parts' own; the p90 is the
    highest part's, which the call's cannot exceed (a tenth or less of each part is above it),
    so a slow provider is never shown quicker than it was."""
    grouped: dict[tuple[str, str], list[ServiceTiming]] = {}
    for report in reports:
        for timing in report.service_timings:
            grouped.setdefault((timing.part, timing.measure), []).append(timing)
    merged = []
    for (_part, _measure), timings in sorted(grouped.items()):
        count = sum(timing.count for timing in timings)
        merged.append(
            timings[0].model_copy(
                update={
                    "count": count,
                    "median_ms": round(sum(t.median_ms * t.count for t in timings) / count),
                    "p90_ms": max(t.p90_ms for t in timings),
                    "max_ms": max(t.max_ms for t in timings),
                }
            )
        )
    return merged


def _any(said: Sequence[bool | None]) -> bool | None:
    """True when a part says so; None while a part that could not say leaves it open."""
    if any(said):
        return True
    return None if None in said else False


def one_report(reports: Sequence[CallReport]) -> CallReport:
    """Reports of one call, each on the call's clock, as the one report of it. How the call ended
    is how its last part ended."""
    ordered = sorted(reports, key=lambda report: report.ended_at)
    last = ordered[-1]
    if len(ordered) == 1:
        return last
    timings = [timing for report in ordered for timing in report.timings]
    # The provider that failed first, with the reason that part gave for it: a category from
    # another part would describe a failure of something else.
    failed = next((report for report in ordered if report.failed_provider), None)
    counted = [report.service_spend for report in ordered if report.service_spend is not None]
    sides = [report.side_spend for report in ordered if report.side_spend is not None]
    return last.model_copy(
        update={
            "answered_at": min(report.answered_at for report in ordered),
            "turns": sorted(
                (turn for report in ordered for turn in report.turns),
                key=lambda turn: turn.start_ms,
            )[:_MOST],
            "tool_runs": sorted(
                (run for report in ordered for run in report.tool_runs),
                key=lambda run: run.at_ms,
            )[:_MOST_TOOL_RUNS],
            "timings": [
                timing.model_copy(update={"turn": number})
                for number, timing in enumerate(timings[:_MOST])
            ],
            "spend": _summed([report.spend for report in ordered]),
            "first_word": next((r.first_word for r in ordered if r.first_word), None),
            "interruptions": sum(report.interruptions for report in ordered),
            "failed_provider": failed.failed_provider if failed else "",
            "failure_category": failed.failure_category if failed else "",
            "recorded": any(report.recorded for report in ordered),
            "stand_in_why": next(
                (report.stand_in_why for report in ordered if report.stand_in_why), ""
            ),
            "agent_spoke": _any([report.agent_spoke for report in ordered]),
            "could_look_up": _any([report.could_look_up for report in ordered]),
            "service_timings": _service_timings(ordered),
            # Over the parts whose providers counted anything; each part is checked against its
            # own count when it reports (`worker/voice_service`), so the sum is for reading.
            "service_spend": _summed(counted) if counted else None,
            "side_spend": _summed(sides) if sides else None,
            # Decided once, when the line was answered; a part after a hand-over has no check.
            "answered_by": next(
                (report.answered_by for report in ordered if report.answered_by), ""
            ),
            "keypad_entries": sum(report.keypad_entries for report in ordered),
            "speech_stops": summed(stop for report in ordered for stop in report.speech_stops),
            "second_answers_asked": sum(report.second_answers_asked for report in ordered),
            "second_answers_said": sum(report.second_answers_said for report in ordered),
            "second_requests": sum(report.second_requests for report in ordered),
            "second_requests_won": sum(report.second_requests_won for report in ordered),
            "second_model": next(
                (report.second_model for report in reversed(ordered) if report.second_model), ""
            ),
            "fillers": list(dict.fromkeys(f for report in ordered for f in report.fillers))[:20],
        }
    )


def earlier_report(parts: Sequence[CallPart]) -> CallReport | None:
    told = [on_the_calls_clock(p.report, p.began_ms) for p in parts if p.report is not None]
    return one_report(told) if told else None


__all__ = [
    "CallPart",
    "earlier_report",
    "on_the_calls_clock",
    "one_report",
]

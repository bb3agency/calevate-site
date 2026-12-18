"""The arithmetic and the report of the delay measure (`voice_worker/measure.py`).

Nothing here talks to anything: it turns what one run saw, the ledger's `TurnTiming` of every
answered turn and what the phone heard, into each leg's figures and a table. Every figure is a
measured one. A leg a turn did not reach is left out of that leg, never filled in.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Final

from whyb_shared.voice_session import TurnTiming


@dataclass(frozen=True, slots=True)
class Leg:
    key: str
    label: str
    #: The leg's milliseconds for one turn; None when that turn did not reach it.
    of: Callable[[TurnRecord], int | None]


@dataclass(slots=True)
class TurnRecord:
    """One caller line and what became of it."""

    line: str
    language: str
    #: The ledger's own account of the turn it answered; None when no turn was taken.
    timing: TurnTiming | None = None
    #: From the moment the frame carrying the caller's last audible sound reached the loop's
    #: socket to the first sound of the agent the phone received.
    phone_first_audio_ms: int | None = None
    #: Where the loop put the caller's last sound, less where it really was. The loop takes it
    #: from the recogniser's end of speech less the quiet it waits for.
    stop_estimate_offset_ms: int | None = None
    #: Turns the loop took for this one line besides the one it answered.
    extra_turns: int = 0


def _between(late: int | None, early: int | None) -> int | None:
    return None if late is None or early is None else late - early


def _timing(name: str) -> Callable[[TurnRecord], int | None]:
    def read(turn: TurnRecord) -> int | None:
        value = getattr(turn.timing, name) if turn.timing is not None else None
        return value if isinstance(value, int) else None

    return read


def _gap(late: str, early: str) -> Callable[[TurnRecord], int | None]:
    def read(turn: TurnRecord) -> int | None:
        if turn.timing is None:
            return None
        return _between(getattr(turn.timing, late), getattr(turn.timing, early))

    return read


#: In the order the time passes. The first group is each step counted from the caller's last
#: sound, as the ledger stores it; the second is the time each provider took for its own step.
LEGS: Final[tuple[Leg, ...]] = (
    Leg("heard", "caller stop -> recogniser's final words", _timing("heard_ms")),
    Leg("decided", "caller stop -> turn taken as over", _timing("decided_ms")),
    Leg("asked", "caller stop -> model asked", _timing("asked_ms")),
    Leg("first_token", "caller stop -> model's first words", _timing("first_token_ms")),
    Leg(
        "first_sentence", "caller stop -> first sentence to the voice", _timing("first_sentence_ms")
    ),
    Leg(
        "first_audio",
        "caller stop -> first sound out (filler or answer)",
        _timing("first_audio_ms"),
    ),
    Leg("answer_audio", "caller stop -> answer's first sound out", _timing("answer_audio_ms")),
    Leg("model_wait", "model: asked -> first words", _gap("first_token_ms", "asked_ms")),
    Leg(
        "sentence_wait",
        "model: first words -> first sentence",
        _gap("first_sentence_ms", "first_token_ms"),
    ),
    Leg(
        "voice_wait",
        "voice: first sentence -> answer's first sound",
        _gap("answer_audio_ms", "first_sentence_ms"),
    ),
    Leg(
        "phone_first_audio",
        "TOTAL at the phone: caller's last sound -> agent's first sound",
        lambda t: t.phone_first_audio_ms,
    ),
    Leg(
        "stop_estimate_offset",
        "loop's caller stop less the real one",
        lambda t: t.stop_estimate_offset_ms,
    ),
)


@dataclass(frozen=True, slots=True)
class Figures:
    n: int
    median_ms: float
    p90_ms: float
    min_ms: int
    max_ms: int


def figures(values: Iterable[int]) -> Figures | None:
    """n, median, 90th percentile (nearest rank: the smallest value at least 90% of the values
    are at or below), least and most. None for no values."""
    ordered = sorted(values)
    if not ordered:
        return None
    n = len(ordered)
    middle = n // 2
    median = ordered[middle] if n % 2 else (ordered[middle - 1] + ordered[middle]) / 2
    p90 = ordered[max(0, math.ceil(0.9 * n) - 1)]
    return Figures(n, float(median), float(p90), ordered[0], ordered[-1])


def leg_figures(turns: Sequence[TurnRecord]) -> dict[str, Figures | None]:
    return {
        leg.key: figures(v for v in (leg.of(turn) for turn in turns) if v is not None)
        for leg in LEGS
    }


@dataclass(slots=True)
class Probe:
    """One address's connection times, each try in milliseconds."""

    name: str
    host: str
    port: int
    tls: bool
    note: str = ""
    dns_ms: list[int] = field(default_factory=list)
    tcp_ms: list[int] = field(default_factory=list)
    tls_ms: list[int] = field(default_factory=list)
    #: The kind of each failure, never its message.
    failures: list[str] = field(default_factory=list)


#: What this measure cannot see, said in every report.
NOT_MEASURED: Final[tuple[str, ...]] = (
    "The phone company's own path: the caller's phone, the mobile network and Plivo's media "
    "servers up to the stream that reaches the loop, and back. Only a real call shows it.",
    "How a real caller's voice, line noise and accent change when the recogniser decides they "
    "have finished. The caller here is the configured voice reading fixed lines.",
    "Several calls at once on one process. One call ran here.",
    "A client's own script and business facts, which make the instructions longer or shorter "
    "than the made-up business's. Compare 'input tokens per model request' with a real call's.",
)

#: How to read the same legs from the first real calls.
FROM_REAL_CALLS: Final = (
    "Every real call on our own loop stores this same per-turn timing in its report "
    "(CallReport.timings, kept as calls.engine_timeline and calls.engine_quality). The admin "
    "console shows it across calls under Running the platform > Voice response time "
    "(/admin/ops/reply-times), "
    "split step by step, and turn by turn on one call's page in 'How the call went' when an "
    "operator views the call as the client. Those figures are timed inside the loop too, so they "
    "leave out the phone company's path just as this measure does; the difference between them "
    "and this run is real callers, real lines and the load of other calls. The phone company's "
    "path itself shows only at the caller's end: record a test call on the calling handset, "
    "measure on that recording the quiet from the end of your words to the agent's first sound, "
    "and take away that turn's 'answer' figure from the call's page. What is left is the uplink "
    "and downlink of the phone network and Plivo, both ways together."
)


def _ms(value: float | int) -> str:
    return f"{value:,.0f}" if isinstance(value, float) else f"{value:,}"


def _row(label: str, width: int, got: Figures) -> str:
    numbers = (got.median_ms, got.p90_ms, got.min_ms, got.max_ms)
    return f"{label:<{width}}  {got.n:>3}  " + "  ".join(f"{_ms(v):>7}" for v in numbers)


def _heading(label: str, width: int) -> str:
    names = ("median", "p90", "min", "max")
    return f"{label:<{width}}  {'n':>3}  " + "  ".join(f"{n:>7}" for n in names) + "  (ms)"


def table(found: Mapping[str, Figures | None], probes: Sequence[Probe]) -> str:
    """The legs and the connections as plain text, one row each."""
    width = max(len(leg.label) for leg in LEGS)
    rows = [_heading("leg", width)]
    for leg in LEGS:
        got = found.get(leg.key)
        rows.append(
            f"{leg.label:<{width}}  {0:>3}  not reached"
            if got is None
            else _row(leg.label, width, got)
        )
    if probes:
        rows += ["", _heading("connection", width)]
    for probe in probes:
        steps = (("dns", probe.dns_ms), ("tcp", probe.tcp_ms), ("tls", probe.tls_ms))
        for step, values in steps:
            got = figures(values)
            if got is not None:
                rows.append(_row(f"{probe.name} {step} ({probe.host}:{probe.port})", width, got))
        if probe.failures:
            kinds = ", ".join(sorted(set(probe.failures)))
            rows.append(f"{probe.name}: {len(probe.failures)} failed ({kinds})")
    return "\n".join(rows)


def report(
    *,
    turns: Sequence[TurnRecord],
    probes: Sequence[Probe],
    about: Mapping[str, Any],
) -> dict[str, Any]:
    """The whole run as JSON-ready values: `about` (machine, time, providers, spend) and the
    figures beside every turn's own."""
    found = leg_figures(turns)
    return {
        **about,
        "legs": {
            leg.key: {"label": leg.label, **(asdict(got) if got else {"n": 0})}
            for leg in LEGS
            for got in (found[leg.key],)
        },
        "turns": [
            {
                "line": turn.line,
                "language": turn.language,
                "timing": turn.timing.model_dump() if turn.timing is not None else None,
                "phone_first_audio_ms": turn.phone_first_audio_ms,
                "stop_estimate_offset_ms": turn.stop_estimate_offset_ms,
                "extra_turns": turn.extra_turns,
            }
            for turn in turns
        ],
        "network": [
            {
                **asdict(probe),
                "figures": {
                    step: asdict(got) if (got := figures(values)) else None
                    for step, values in (
                        ("dns", probe.dns_ms),
                        ("tcp", probe.tcp_ms),
                        ("tls", probe.tls_ms),
                    )
                },
            }
            for probe in probes
        ],
        "not_measured": list(NOT_MEASURED),
        "from_real_calls": FROM_REAL_CALLS,
    }


__all__ = [
    "FROM_REAL_CALLS",
    "LEGS",
    "NOT_MEASURED",
    "Figures",
    "Leg",
    "Probe",
    "TurnRecord",
    "figures",
    "leg_figures",
    "report",
    "table",
]

"""Per-agent health from REAL calls only (D-701). No synthetic test calls, ever.

Every fifteen minutes each live agent's finished calls are counted against seven signals
and scored 0-100. The score is compared with the agent's OWN baseline, the median of its
scored windows over the previous week, so a receptionist whose callers often hang up
quickly is not accused of anything a sales agent's numbers would make look odd. Nothing is
raised for one bad call: a window needs `MIN_WINDOW_CALLS`, a deviation must hold for
`SUSTAINED_WINDOWS` windows in a row, and a broken line needs `BROKEN_MIN_CALLS` calls.

What each signal can see, honestly: failed and sub-ten-second calls, escalations and the
knowledge-gap occurrences work on every engine. A slow call is one whose p90 reply time
(`calls.engine_quality`) passed `SLOW_REPLY_MS`, or on which the platform reported a
`slow_reply` problem (`call_engine_signals`); silence, an apology or a cut-off the caller
heard counts as a failed call. Caller-language mismatches come from the recorded turns, and
in-call action failures from `action_invocations`. A silent call (no turn, or no voice
report, on an answered call) is a failure the caller heard and dead air (a long silence, or
the caller leaving before the agent spoke) is a slow call, each from the call's own quality
figures (D-987).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.events import CALLER_HEARD_FAILURE

from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7

WINDOW: Final = timedelta(minutes=15)
#: A window with fewer real calls than this is recorded but never judged.
MIN_WINDOW_CALLS: Final = 2
#: Consecutive judged windows below baseline before `agent_health_degraded`.
SUSTAINED_WINDOWS: Final = 3
#: Judged windows needed before a baseline exists; until then an absolute floor is used.
BASELINE_MIN_WINDOWS: Final = 8
BASELINE_DAYS: Final = 7
#: How far below its own baseline a window must fall to count as deviating.
DEVIATION_POINTS: Final = Decimal("20")
#: The floor for an agent with no baseline yet, and the ceiling a deviation must be under.
ABSOLUTE_FLOOR: Final = Decimal("60")
DEVIATION_CEILING: Final = Decimal("80")
#: A call shorter than this that "completed" is a caller giving up, not a conversation.
SHORT_CALL_S: Final = 10
#: A call counts as slow when its p90 reply (caller falls silent -> agent's first audio, as
#: the voice platform measures it) is longer than this: more than one reply in ten left
#: the caller in dead air. Dead air, not a slow answer: a filler line that plays first ends
#: the measurement (D-901), so a slow answer covered by one does not count here.
SLOW_REPLY_MS: Final = 2500
#: Broken line: at least this many calls across the last two windows...
BROKEN_MIN_CALLS: Final = 5
#: ...of which at least this share failed or ended inside ten seconds.
BROKEN_SHARE: Final = Decimal("0.7")
#: Kept for the baseline week plus a margin; older windows are pruned by the scorer.
KEEP_DAYS: Final = 14

#: How much each signal can take off a perfect 100, as a share of calls affected.
WEIGHTS: Final[dict[str, Decimal]] = {
    "broken": Decimal("50"),
    "knowledge": Decimal("15"),
    "slow": Decimal("10"),
    "actions": Decimal("10"),
    "language": Decimal("10"),
    "escalations": Decimal("5"),
}

#: Statuses an in-call action reports when it worked or got a business answer. Anything
#: else (`unreachable`, `misconfigured`, `no_credential`, an http 4xx/5xx...) is a failure.
ACTION_OK_STATUSES: Final = (
    "delivered",
    "checked",
    "booked",
    "found",
    "not_found",
    "slot_taken",
    "link_sent",
    "crm_saved",
)


@dataclass(frozen=True, slots=True)
class WindowCounts:
    agent_id: UUID
    calls: int
    short_calls: int
    failed_calls: int
    slow_starts: int
    escalations: int
    knowledge_misses: int
    action_failures: int
    language_misses: int


def score(c: WindowCounts) -> Decimal:
    """100 minus each signal's weight times the share of calls it touched."""
    if c.calls <= 0:
        return Decimal("100")
    calls = Decimal(c.calls)

    def share(n: int) -> Decimal:
        return min(Decimal(n) / calls, Decimal(1))

    penalty = (
        WEIGHTS["broken"] * share(c.failed_calls + c.short_calls)
        + WEIGHTS["knowledge"] * share(c.knowledge_misses)
        + WEIGHTS["slow"] * share(c.slow_starts)
        + WEIGHTS["actions"] * share(c.action_failures)
        + WEIGHTS["language"] * share(c.language_misses)
        + WEIGHTS["escalations"] * share(c.escalations)
    )
    value = max(Decimal(0), Decimal(100) - penalty)
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def deviates(value: Decimal, baseline: Decimal | None, calls: int) -> bool:
    """Whether one window counts against the agent. Never on too few calls."""
    if calls < MIN_WINDOW_CALLS:
        return False
    if baseline is None:
        return value < ABSOLUTE_FLOOR
    return value < min(baseline - DEVIATION_POINTS, DEVIATION_CEILING)


def window_start(at: datetime) -> datetime:
    """The fifteen-minute boundary at or before `at` (aware, UTC)."""
    return at.replace(minute=at.minute - at.minute % 15, second=0, microsecond=0)


#: (D-987) An answered call that never became a conversation: at least `:silent_s` long, and
#: either its quality block counts no turn at all, or its transcript holds the caller's words
#: and none of the agent's.
#:
#: The evidence has to be there. A missing quality block is not silence: our own loop has
#: nothing to time when a caller hears the opening and says nothing, and Bolna's records may
#: carry no timings (its own example, `executions/get_execution.md`, has none). Reading either
#: as silence moves a healthy agent off its voice. A voice that failed outright reaches us as
#: the call's own `problem`, counted beside this one.
def silent_call_sql(alias: str) -> str:
    """The silent-call test for the `calls` row named `alias`."""
    return (
        f"({alias}.status = 'completed' AND coalesce({alias}.duration_s, 0) >= :silent_s"
        f" AND NOT coalesce({alias}.forwarded_to_phone, false)"
        f" AND (coalesce(({alias}.engine_quality ->> 'turns')::int = 0, false)"
        " OR (EXISTS (SELECT 1 FROM transcript_turns st"
        f" WHERE st.call_id = {alias}.id AND st.speaker = 'caller')"
        " AND NOT EXISTS (SELECT 1 FROM transcript_turns st"
        f" WHERE st.call_id = {alias}.id AND st.speaker = 'agent'))))"
    )


SILENT_CALL_SQL: Final = silent_call_sql("c")
#: (D-987) Dead air on a call the caller stayed on: one silence of `:dead_s` or more, or
#: `:dead_n` long silences, or the call ending before the agent spoke at all
#: (`calls.ended_before_agent`, the platform's `hangup` `before_agent`).
DEAD_AIR_SQL: Final = (
    "((c.engine_quality ->> 'longest_silence_s')::float8 >= :dead_s"
    " OR (c.engine_quality ->> 'long_silences')::int >= :dead_n"
    " OR coalesce(c.ended_before_agent, false))"
)
#: A failure the caller heard on one call: the platform reported one, or the call was silent.
HEARD_SQL: Final = (
    "(EXISTS (SELECT 1 FROM call_engine_signals s WHERE s.engine_call_id = c.engine_call_id"
    " AND s.kind = ANY(CAST(:heard AS text[]))) OR " + SILENT_CALL_SQL + ")"
)
#: The agent was heard: its turns were counted or its words are on the transcript. What a
#: voice is called working from, so a call that says nothing either way proves neither.
SPOKE_SQL: Final = (
    "(coalesce((c.engine_quality ->> 'turns')::int, 0) > 0"
    " OR EXISTS (SELECT 1 FROM transcript_turns t"
    " WHERE t.call_id = c.id AND t.speaker = 'agent'))"
)


def call_check_params() -> dict[str, Any]:
    """The bound values `SILENT_CALL_SQL`, `DEAD_AIR_SQL` and `HEARD_SQL` read, from the
    console's settings."""
    settings = get_settings()
    return {
        "silent_s": settings.healer_silent_call_seconds,
        "dead_s": settings.healer_dead_air_seconds,
        "dead_n": settings.healer_dead_air_count,
        "heard": sorted(CALLER_HEARD_FAILURE),
    }


#: A call that met no agent of the client's: its line was held by the healer or stopped for
#: want of credit, so the caller heard one sentence and was let go. Counted, every such call reads
#: as a caller giving up in ten seconds: a held line goes on looking broken, an account out of
#: credit is said to have a broken agent, and three of them read as an engine's outage.
TURNED_AWAY_SQL: Final = (
    "(c.direction = 'inbound' AND (EXISTS (SELECT 1 FROM agents s WHERE s.id = c.agent_id"
    " AND s.inbound_silence_reason IS NOT NULL AND c.created_at >= s.inbound_silenced_at)"
    " OR EXISTS (SELECT 1 FROM heal_client_incidents h WHERE h.agent_id = c.agent_id"
    " AND h.protection <> 'none' AND c.created_at >= h.protected_at"
    " AND c.created_at < coalesce(h.resolved_at, 'infinity'))))"
)

_COUNTS = text(
    "WITH c AS ("
    " SELECT c.id, c.agent_id, c.engine_call_id, c.status, c.duration_s, c.outcome_tag,"
    " c.engine_quality, c.forwarded_to_phone, c.updated_at, c.ended_before_agent"
    " FROM calls c WHERE c.created_at >= :start AND c.created_at < :end"
    " AND NOT c.trial_call AND c.status IN ('completed', 'failed')"
    " AND NOT " + TURNED_AWAY_SQL + " AND (CAST(:aid AS uuid) IS NULL OR c.agent_id = :aid))"
    " SELECT a.id, count(c.id),"
    " count(c.id) FILTER (WHERE c.status = 'completed' AND coalesce(c.duration_s, 0) < :short"
    "   AND NOT " + SILENT_CALL_SQL + "),"
    " count(c.id) FILTER (WHERE c.status = 'failed' OR " + HEARD_SQL + "),"
    " count(c.id) FILTER (WHERE (c.engine_quality ->> 'reply_ms_p90')::float8 > :slow"
    "   OR EXISTS (SELECT 1 FROM call_engine_signals s WHERE s.engine_call_id = c.engine_call_id"
    "   AND s.kind = 'slow_reply') OR " + DEAD_AIR_SQL + "),"
    " count(c.id) FILTER (WHERE c.outcome_tag = 'transferred'),"
    " count(c.id) FILTER (WHERE"
    "   EXISTS (SELECT 1 FROM knowledge_gap_occurrences g WHERE g.call_id = c.id)),"
    " count(c.id) FILTER (WHERE EXISTS (SELECT 1 FROM transcript_turns t"
    "   WHERE t.call_id = c.id AND t.speaker = 'caller' AND t.lang IS NOT NULL"
    "   AND split_part(t.lang, '-', 1) <> split_part(a.language_primary, '-', 1)"
    "   AND NOT EXISTS (SELECT 1 FROM unnest(coalesce(a.languages_extra, '{}'::text[])) x"
    "     WHERE split_part(x, '-', 1) = split_part(t.lang, '-', 1))))"
    " FROM agents a JOIN c ON c.agent_id = a.id"
    " WHERE a.deleted_at IS NULL GROUP BY a.id"
)

_ACTION_FAILURES = text(
    "SELECT agent_id, count(*) FROM action_invocations WHERE created_at >= :start "
    "AND created_at < :end AND source = 'in_call' AND status <> ALL(CAST(:ok AS text[])) "
    "AND status NOT LIKE 'http_2%' GROUP BY agent_id"
)

_BASELINE = text(
    "SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY score), count(*) "
    "FROM agent_health_windows WHERE agent_id = :aid AND calls >= :min_calls "
    "AND window_start >= :start - make_interval(days => :days) AND window_start < :start "
    "- make_interval(mins => :gap)"
)

_UPSERT = text(
    "INSERT INTO agent_health_windows (id, tenant_id, agent_id, window_start, calls, "
    "short_calls, failed_calls, slow_starts, escalations, knowledge_misses, action_failures, "
    "language_misses, score, baseline, deviating, created_at, updated_at) VALUES (:id, :tid, "
    ":aid, :start, :calls, :short, :failed, :slow, :esc, :kb, :act, :lang, :score, :baseline, "
    ":dev, now(), now()) ON CONFLICT (agent_id, window_start) DO UPDATE SET calls = "
    "EXCLUDED.calls, short_calls = EXCLUDED.short_calls, failed_calls = EXCLUDED.failed_calls, "
    "slow_starts = EXCLUDED.slow_starts, escalations = EXCLUDED.escalations, knowledge_misses "
    "= EXCLUDED.knowledge_misses, action_failures = EXCLUDED.action_failures, language_misses "
    "= EXCLUDED.language_misses, score = EXCLUDED.score, baseline = EXCLUDED.baseline, "
    "deviating = EXCLUDED.deviating, updated_at = now()"
)


async def count_window(session: AsyncSession, *, start: datetime) -> list[WindowCounts]:
    """Every agent of the session's tenant with at least one real call in the window."""
    return await count_between(session, start=start, end=start + WINDOW)


async def count_between(
    session: AsyncSession, *, start: datetime, end: datetime, agent_id: UUID | None = None
) -> list[WindowCounts]:
    """The same counts over any span, optionally for one agent (the post-publish watch)."""
    params = {"start": start, "end": end}
    rows = (
        await session.execute(
            _COUNTS,
            {
                **params,
                **call_check_params(),
                "short": SHORT_CALL_S,
                "slow": SLOW_REPLY_MS,
                "aid": agent_id,
            },
        )
    ).all()
    failures = {
        r[0]: int(r[1])
        for r in (
            await session.execute(_ACTION_FAILURES, {**params, "ok": list(ACTION_OK_STATUSES)})
        ).all()
    }
    return [
        WindowCounts(
            agent_id=r[0],
            calls=int(r[1]),
            short_calls=int(r[2]),
            failed_calls=int(r[3]),
            slow_starts=int(r[4]),
            escalations=int(r[5]),
            knowledge_misses=int(r[6]),
            action_failures=failures.get(r[0], 0),
            language_misses=int(r[7]),
        )
        for r in rows
    ]


async def baseline_for(session: AsyncSession, *, agent_id: UUID, start: datetime) -> Decimal | None:
    """The median judged score of the agent's previous week, skipping the windows a
    sustained deviation is measured over so a slide cannot drag its own baseline down."""
    row = (
        await session.execute(
            _BASELINE,
            {
                "aid": agent_id,
                "min_calls": MIN_WINDOW_CALLS,
                "start": start,
                "days": BASELINE_DAYS,
                "gap": int(WINDOW.total_seconds() // 60) * SUSTAINED_WINDOWS,
            },
        )
    ).one()
    if row[0] is None or int(row[1]) < BASELINE_MIN_WINDOWS:
        return None
    return Decimal(str(row[0])).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


async def record_window(
    session: AsyncSession, *, tenant_id: UUID, start: datetime, counts: WindowCounts
) -> tuple[Decimal, Decimal | None, bool]:
    value = score(counts)
    baseline = await baseline_for(session, agent_id=counts.agent_id, start=start)
    deviating = deviates(value, baseline, counts.calls)
    await session.execute(
        _UPSERT,
        {
            "id": uuid7(),
            "tid": tenant_id,
            "aid": counts.agent_id,
            "start": start,
            "calls": counts.calls,
            "short": counts.short_calls,
            "failed": counts.failed_calls,
            "slow": counts.slow_starts,
            "esc": counts.escalations,
            "kb": counts.knowledge_misses,
            "act": counts.action_failures,
            "lang": counts.language_misses,
            "score": value,
            "baseline": baseline,
            "dev": deviating,
        },
    )
    return value, baseline, deviating


@dataclass(frozen=True, slots=True)
class Verdict:
    """What the last few windows say about one agent."""

    agent_id: UUID
    degraded: bool
    broken: bool
    #: The signal that took most off the score across the judged windows, for proposals.
    worst_signal: str | None


_RECENT = text(
    "SELECT window_start, calls, short_calls, failed_calls, slow_starts, escalations, "
    "knowledge_misses, action_failures, language_misses, deviating FROM agent_health_windows "
    "WHERE agent_id = :aid AND window_start >= :since ORDER BY window_start DESC"
)


def judge(agent_id: UUID, rows: Sequence[Any]) -> Verdict:
    """`rows` newest first, as `_RECENT` returns them."""
    judged = [r for r in rows if int(r[1]) >= MIN_WINDOW_CALLS]
    degraded = len(judged) >= SUSTAINED_WINDOWS and all(
        bool(r[9]) for r in judged[:SUSTAINED_WINDOWS]
    )
    last_two = rows[:2]
    calls = sum(int(r[1]) for r in last_two)
    broken_calls = sum(int(r[2]) + int(r[3]) for r in last_two)
    broken = calls >= BROKEN_MIN_CALLS and Decimal(broken_calls) >= BROKEN_SHARE * calls
    totals = {
        "broken": sum(int(r[2]) + int(r[3]) for r in judged[:SUSTAINED_WINDOWS]),
        "slow": sum(int(r[4]) for r in judged[:SUSTAINED_WINDOWS]),
        "escalations": sum(int(r[5]) for r in judged[:SUSTAINED_WINDOWS]),
        "knowledge": sum(int(r[6]) for r in judged[:SUSTAINED_WINDOWS]),
        "actions": sum(int(r[7]) for r in judged[:SUSTAINED_WINDOWS]),
        "language": sum(int(r[8]) for r in judged[:SUSTAINED_WINDOWS]),
    }
    weighted = {k: WEIGHTS[k] * v for k, v in totals.items() if v}
    worst = max(weighted, key=lambda k: weighted[k]) if weighted else None
    return Verdict(agent_id=agent_id, degraded=degraded, broken=broken, worst_signal=worst)


async def verdict_for(session: AsyncSession, *, agent_id: UUID, now: datetime) -> Verdict:
    since = window_start(now) - WINDOW * (SUSTAINED_WINDOWS + 1)
    rows = (await session.execute(_RECENT, {"aid": agent_id, "since": since})).all()
    return judge(agent_id, rows)


async def calls_since(session: AsyncSession, *, agent_id: UUID, since: datetime) -> tuple[int, int]:
    """Real calls on this agent since `since`, and how many of them were broken."""
    row = (
        await session.execute(
            text(
                "SELECT count(*), count(*) FILTER (WHERE status = 'failed' OR (status = "
                "'completed' AND coalesce(duration_s, 0) < :short)) FROM calls WHERE agent_id "
                "= :aid AND created_at >= :since AND NOT trial_call AND status IN "
                "('completed', 'failed')"
            ),
            {"aid": agent_id, "since": since, "short": SHORT_CALL_S},
        )
    ).one()
    return int(row[0]), int(row[1])


def looks_broken(calls: int, broken: int) -> bool:
    return calls >= BROKEN_MIN_CALLS and Decimal(broken) >= BROKEN_SHARE * calls


async def prune(session: AsyncSession) -> int:
    result = await session.execute(
        text(
            "DELETE FROM agent_health_windows WHERE window_start < now() - "
            "make_interval(days => :days)"
        ),
        {"days": KEEP_DAYS},
    )
    return int(getattr(result, "rowcount", 0) or 0)


__all__ = [
    "ACTION_OK_STATUSES",
    "BROKEN_MIN_CALLS",
    "BROKEN_SHARE",
    "DEAD_AIR_SQL",
    "HEARD_SQL",
    "MIN_WINDOW_CALLS",
    "SILENT_CALL_SQL",
    "SPOKE_SQL",
    "SUSTAINED_WINDOWS",
    "TURNED_AWAY_SQL",
    "WINDOW",
    "Verdict",
    "WindowCounts",
    "baseline_for",
    "call_check_params",
    "calls_since",
    "count_between",
    "count_window",
    "deviates",
    "judge",
    "looks_broken",
    "prune",
    "record_window",
    "score",
    "silent_call_sql",
    "verdict_for",
    "window_start",
]

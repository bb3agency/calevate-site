"""Where a call mistake stands, worked out from calls alone.

Nothing a person presses decides a state: a mistake is gone only when enough new calls did not
show it (`call_mistake_enough_calls`), and it came back only when it was gone and then showed.
The calls that count are the checked ones on the engine in use. An
engine that carries no calls any more is history: what its calls showed says the mistake can
happen, never that it happens today.

The rule is applied per account, because a busy client's clean calls say nothing about another
client's agent. `kind_run` is the rule; the operator's board and the owner's list fold calls
through it, and `returned_kinds` asks the database the same question about one new call.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.engine_scope import ENGINE_SEPARATOR, UNNAMED_HANDLE_PATTERN, UNNAMED_HANDLES

from apps.api.core.settings import get_settings

#: A call was checked when it has a transcript. One that showed a mistake was checked too, even
#: after its transcript is gone.
_CHECKED: Final = (
    "(EXISTS (SELECT 1 FROM transcript_turns t WHERE t.call_id = c.id) "
    "OR EXISTS (SELECT 1 FROM call_mistakes cm WHERE cm.call_id = c.id))"
)


def live_handles() -> str:
    """The pattern (PostgreSQL's) of a call handle the engine in use issued."""
    engine = get_settings().engine
    if engine in UNNAMED_HANDLES:
        return UNNAMED_HANDLE_PATTERN
    return f"^{engine}{ENGINE_SEPARATOR}"


@dataclass(frozen=True, slots=True)
class KindRun:
    """One kind over one run of checked calls."""

    #: Calls since the last one that showed it.
    clean: int
    #: It was gone for enough calls, and the sightings since then are its return.
    back: bool


def kind_run(seqs: Sequence[int], *, total: int, seen_before: bool, enough: int) -> KindRun:
    """`seqs` are the 1-based places of the calls that showed the kind among `total` checked
    calls, in order. `seen_before` is whether an earlier call, on any engine, showed it: the
    first sighting of a mistake nobody had seen is new, not a return."""
    last = 0
    known = seen_before
    back = False
    for seq in seqs:
        if seq - last - 1 >= enough:
            back = known
        known = True
        last = seq
    return KindRun(clean=total - last, back=back)


@dataclass(frozen=True, slots=True)
class Sighting:
    call_id: UUID
    started_at: datetime
    turn_idx: int
    seq: int


@dataclass(slots=True)
class CheckedCalls:
    """The checked calls of one agent or account on the engine in use, and what they showed."""

    total: int = 0
    seen: dict[str, list[Sighting]] = field(default_factory=dict)

    def run(self, kind: str, *, seen_before: bool, enough: int) -> KindRun | None:
        """None when none of these calls showed `kind`."""
        seen = self.seen.get(kind)
        if not seen:
            return None
        return kind_run(
            [s.seq for s in seen], total=self.total, seen_before=seen_before, enough=enough
        )


async def agent_calls(session: AsyncSession, agent_id: UUID, *, since: datetime) -> CheckedCalls:
    rows = (
        await session.execute(
            text(
                "WITH checked AS (SELECT c.id, c.started_at, "
                "row_number() OVER (ORDER BY c.started_at, c.id) AS n, count(*) OVER () AS total "
                "FROM calls c WHERE c.agent_id = :a AND c.started_at >= :since "
                f"AND c.engine_call_id ~ :handles AND {_CHECKED}) "
                "SELECT k.id, k.started_at, k.n, k.total, m.kind, m.turn_idx FROM checked k "
                "LEFT JOIN call_mistakes m ON m.call_id = k.id "
                "WHERE m.kind IS NOT NULL OR k.n = k.total ORDER BY k.n, m.kind"
            ),
            {"a": agent_id, "since": since, "handles": live_handles()},
        )
    ).all()
    out = CheckedCalls()
    for call_id, started_at, seq, total, kind, turn_idx in rows:
        out.total = int(total)
        if kind is not None:
            out.seen.setdefault(str(kind), []).append(
                Sighting(call_id, started_at, int(turn_idx), int(seq))
            )
    return out


async def returned_kinds(
    session: AsyncSession,
    *,
    call_id: UUID,
    call_started_at: datetime,
    kinds: Iterable[str],
    since: datetime,
) -> list[str]:
    """Of `kinds`, which this call shows, the ones this account had been rid of: an earlier
    call showed it, then at least `call_mistake_enough_calls` checked calls since `since` did
    not. The account is the session's."""
    wanted = sorted(set(kinds))
    if not wanted:
        return []
    enough = get_settings().call_mistake_enough_calls
    rows = await session.execute(
        text(
            "SELECT k.kind FROM (SELECT m.kind, max(m.call_started_at) AS last_at "
            "FROM call_mistakes m WHERE m.kind = ANY(:kinds) AND m.call_id <> :c "
            "AND m.call_started_at < :at GROUP BY m.kind) k WHERE (SELECT count(*) FROM ("
            "SELECT 1 FROM calls c WHERE c.started_at > k.last_at AND c.started_at >= :since "
            "AND c.started_at < :at AND c.id <> :c AND c.engine_call_id ~ :handles "
            f"AND {_CHECKED} LIMIT :enough) clean) >= :enough ORDER BY k.kind"
        ),
        {
            "kinds": wanted,
            "c": call_id,
            "at": call_started_at,
            "since": since,
            "handles": live_handles(),
            "enough": enough,
        },
    )
    return [str(kind) for (kind,) in rows]


__all__ = [
    "CheckedCalls",
    "KindRun",
    "Sighting",
    "agent_calls",
    "kind_run",
    "live_handles",
    "returned_kinds",
]

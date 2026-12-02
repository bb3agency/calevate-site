"""The healer's fix of an agent's speech habits on real calls (D-1089).

Some mistakes on real calls are how the agent talks, not a line of any script: the same
reaction opening reply after reply, the same tag ending them, a line said twice, a
textbook word, a word in brackets read out, a greeting in the middle of the call, turns
that run long (`HABIT_KINDS`). The script healer (`agents/mistake_fixes`) finds no line
to repair for them, so before this they sat with our team as "Our team is fixing this".

This module is the agent-side fix. `agents/speech_habits` reads the agent's own recent
calls for the concrete words of each habit; `compose_block` turns them into one short
block of rules ("Never start a reply with ..."), which the agent's call rules carry last
(`calevate_shared.engine.call_instructions`, `AgentConfig.speech_habits`), where the engine
reads it after everything else on a call. Then the next calls are watched
(`verdict`): the habits gone, it stays; still there, or the agent's other mistakes up, the
block before it is put back and the kind goes to our team. Each block is a row of
`agent_speech_heals`, so the history is the rollback: the block in force is the newest
row that is watching or fixed (`live_block`).

The block is deterministic text built from the agent's own words, never a model's reading
of its calls, so the self-reinforcing loop `call_mistakes` warns about cannot start here.
It never touches the script, the opening line, the notices or the truthful-answer and
confidentiality blocks: it lives only in the call rules, and a phrase that speaks of AI or
recording is never put in it (`agents/speech_habits`).

The loop itself runs as the healer playbook `speech_habit_fix` (`workers/speech_heal`).
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Final
from uuid import UUID

from calevate_shared.spoken_guard import textbook_note
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.live_apply import queue_live_apply
from apps.api.agents.models import SpeechHealEnding, SpeechHealState
from apps.api.db.base import uuid7
from apps.api.healer.playbooks import SPEECH_HABIT_FIX

#: The healer playbook that runs the loop (`healer/playbooks.PLAYBOOKS`).
PLAYBOOK: Final = SPEECH_HABIT_FIX
#: The reason a heal's republish carries on `live_apply_runs`.
LIVE_APPLY_REASON: Final = "speech_habits"

#: The kinds this loop fixes in the agent. Each maps to the block's part that names it.
HABIT_KINDS: Final = frozenset(
    {
        "same_opening",
        "same_closing",
        "said_again",
        "asked_again",
        "formal_words",
        "brackets",
        "opened_again",
        "too_long",
    }
)

HealState = SpeechHealState
HealEnding = SpeechHealEnding

#: The longest single phrase the block quotes: a habit is a few words or one sentence, and a
#: longer quote would spend the budget on one item.
ITEM_MAX_CHARS: Final = 120


@dataclass(frozen=True, slots=True)
class Phrase:
    text: str
    #: How many times the agent said it across the calls read (or calls, for a line).
    count: int


@dataclass(frozen=True, slots=True)
class Swap:
    formal: str
    spoken: str
    count: int


@dataclass(frozen=True, slots=True)
class Habits:
    """The concrete words of each habit, most used first."""

    openers: tuple[Phrase, ...] = ()
    closers: tuple[Phrase, ...] = ()
    lines: tuple[Phrase, ...] = ()
    words: tuple[Swap, ...] = ()
    brackets: tuple[Phrase, ...] = ()
    greetings: tuple[Phrase, ...] = ()
    too_long: bool = False

    def kinds(self) -> frozenset[str]:
        """The kinds this block has words for."""
        found: set[str] = set()
        if self.openers:
            found.add("same_opening")
        if self.closers:
            found.add("same_closing")
        if self.lines:
            found |= {"said_again", "asked_again"}
        if self.words:
            found.add("formal_words")
        if self.brackets:
            found.add("brackets")
        if self.greetings:
            found.add("opened_again")
        if self.too_long:
            found.add("too_long")
        return frozenset(found)

    def merged(self, older: Habits) -> Habits:
        """These habits with an older block's kept, so a new block never drops a habit the
        one before it had fixed. A phrase in both keeps the higher count."""
        return Habits(
            openers=_merge(self.openers, older.openers),
            closers=_merge(self.closers, older.closers),
            lines=_merge(self.lines, older.lines),
            words=_merge_swaps(self.words, older.words),
            brackets=_merge(self.brackets, older.brackets),
            greetings=_merge(self.greetings, older.greetings),
            too_long=self.too_long or older.too_long,
        )

    def as_json(self) -> dict[str, Any]:
        return {
            "openers": [[p.text, p.count] for p in self.openers],
            "closers": [[p.text, p.count] for p in self.closers],
            "lines": [[p.text, p.count] for p in self.lines],
            "words": [[s.formal, s.spoken, s.count] for s in self.words],
            "brackets": [[p.text, p.count] for p in self.brackets],
            "greetings": [[p.text, p.count] for p in self.greetings],
            "too_long": self.too_long,
        }

    @classmethod
    def from_json(cls, raw: Mapping[str, Any] | None) -> Habits:
        if not raw:
            return cls()

        def phrases(key: str) -> tuple[Phrase, ...]:
            return tuple(Phrase(str(t), int(n)) for t, n in raw.get(key) or ())

        return cls(
            openers=phrases("openers"),
            closers=phrases("closers"),
            lines=phrases("lines"),
            words=tuple(Swap(str(f), str(s), int(n)) for f, s, n in raw.get("words") or ()),
            brackets=phrases("brackets"),
            greetings=phrases("greetings"),
            too_long=bool(raw.get("too_long")),
        )


def _ranked[T: (Phrase, Swap)](items: Iterable[T]) -> tuple[T, ...]:
    return tuple(sorted(items, key=lambda p: (-p.count, str(p))))


def _merge(new: Sequence[Phrase], old: Sequence[Phrase]) -> tuple[Phrase, ...]:
    by: dict[str, Phrase] = {}
    for p in (*old, *new):
        key = p.text.casefold()
        if key not in by or p.count > by[key].count:
            by[key] = p
    return _ranked(by.values())


def _merge_swaps(new: Sequence[Swap], old: Sequence[Swap]) -> tuple[Swap, ...]:
    by: dict[str, Swap] = {}
    for s in (*old, *new):
        key = s.formal.casefold()
        if key not in by or s.count > by[key].count:
            by[key] = s
    return _ranked(by.values())


# --- the block ---------------------------------------------------------------------------

#: The block's sentences. English like every platform rule; the quoted words are the
#: agent's own, in whatever language it spoke them. Rules, not reasons: the engine reads the
#: call rules on every turn, so every word costs on every turn.
BLOCK_LEAD: Final = "Habits from your own calls, to stop:"
_OPENERS: Final = "Never start a reply with {items}."
_CLOSERS: Final = "Never end a reply with {items}."
_LINES: Final = "Say each of these at most once a call: {items}."
_WORDS: Final = "Never use {items}."
_BRACKETS: Final = "Never say anything in brackets, as you did with {items}."
_GREETINGS: Final = "Greet only in your first turn, never again with {items}."
_TOO_LONG: Final = "Keep every reply to one or two short sentences."


def _quoted(items: Sequence[Phrase]) -> str:
    return ", ".join(f"“{p.text}”" for p in items)


def _sentences(h: Habits) -> list[str]:
    parts: list[str] = []
    if h.openers:
        parts.append(_OPENERS.format(items=_quoted(h.openers)))
    if h.closers:
        parts.append(_CLOSERS.format(items=_quoted(h.closers)))
    if h.lines:
        parts.append(_LINES.format(items=_quoted(h.lines)))
    if h.words:
        pairs = [(s.formal, s.spoken) for s in h.words]
        parts.append(_WORDS.format(items=textbook_note(pairs)))
    if h.brackets:
        parts.append(_BRACKETS.format(items=_quoted(h.brackets)))
    if h.greetings:
        parts.append(_GREETINGS.format(items=_quoted(h.greetings)))
    if h.too_long:
        parts.append(_TOO_LONG)
    return parts


def render(h: Habits) -> str:
    """The block for `h`, or '' when it holds nothing."""
    parts = _sentences(h)
    return " ".join([BLOCK_LEAD, *parts]) if parts else ""


_LISTS: Final = ("openers", "closers", "lines", "words", "brackets", "greetings")


def compose_block(habits: Habits, max_chars: int) -> tuple[str, Habits]:
    """The block for `habits` within `max_chars`, and the habits it kept. Over budget, the
    least-used phrase of the longest list goes first, so every habit keeps its most-used
    words for as long as anything fits; the long-turns rule, which has no words, goes last."""
    kept = habits
    while True:
        block = render(kept)
        if len(block) <= max_chars:
            return block, kept
        longest = max(_LISTS, key=lambda name: (len(getattr(kept, name)), -_LISTS.index(name)))
        items = getattr(kept, longest)
        if items:
            kept = replace(kept, **{longest: items[:-1]})
        elif kept.too_long:
            kept = replace(kept, too_long=False)
        else:
            return "", Habits()


# --- the watch ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Tally:
    """Checked calls of one agent and what they showed: before a block (its baseline) or
    after it (its watch)."""

    calls: int = 0
    #: Calls showing each of the block's kinds.
    kinds: Mapping[str, int] = field(default_factory=dict)
    #: Mistake rows of every other kind on those calls.
    other: int = 0

    def as_json(self) -> dict[str, Any]:
        return {"calls": self.calls, "kinds": dict(self.kinds), "other": self.other}

    @classmethod
    def from_json(cls, raw: Mapping[str, Any] | None) -> Tally:
        raw = raw or {}
        kinds = raw.get("kinds") or {}
        return cls(
            calls=int(raw.get("calls") or 0),
            kinds={str(k): int(v) for k, v in kinds.items()},
            other=int(raw.get("other") or 0),
        )


def tally(calls: Iterable[Sequence[str]], kinds: Iterable[str]) -> Tally:
    """A `Tally` of `calls`, each the mistake kinds it showed."""
    wanted = frozenset(kinds)
    count = 0
    by: dict[str, int] = {}
    other = 0
    for shown in calls:
        count += 1
        for kind in set(shown):
            if kind in wanted:
                by[kind] = by.get(kind, 0) + 1
            else:
                other += 1
    return Tally(calls=count, kinds=by, other=other)


@dataclass(frozen=True, slots=True)
class Verdict:
    state: HealState
    ended_because: HealEnding | None
    #: Each kind of the block: True when it fell to `fixed_max_calls` or fewer calls.
    held: Mapping[str, bool]


def _per_100(rows: int, calls: int) -> float:
    return rows * 100 / calls if calls else 0.0


def verdict(
    kinds: Iterable[str],
    baseline: Tally,
    after: Tally,
    *,
    fixed_max_calls: int,
    worse_per_100_calls: int,
) -> Verdict:
    """What the watched calls say of a block. The agent's other mistakes rising by more than
    `worse_per_100_calls` per 100 calls puts the block back whatever its own kinds did: the
    rules cost the agent elsewhere. Otherwise it stays only when every kind fell to
    `fixed_max_calls` calls or fewer; a kind still above it means the block did not hold."""
    held = {k: after.kinds.get(k, 0) <= fixed_max_calls for k in sorted(set(kinds))}
    rise = _per_100(after.other, after.calls) - _per_100(baseline.other, baseline.calls)
    if rise > worse_per_100_calls:
        return Verdict("rolled_back", "worse", held)
    if all(held.values()):
        return Verdict("fixed", None, held)
    return Verdict("rolled_back", "came_back", held)


# --- the rows ----------------------------------------------------------------------------

_COLUMNS: Final = (
    "id, agent_id, kinds, block, habits, state, ended_because, baseline, outcome, previous_id, "
    "applied_at, settled_at"
)


@dataclass(frozen=True, slots=True)
class Heal:
    """One block written into one agent's call rules, from when it went in to its verdict."""

    id: UUID
    agent_id: UUID
    kinds: frozenset[str]
    block: str
    habits: Habits
    state: HealState
    ended_because: HealEnding | None
    baseline: Tally
    #: The watched calls' tally and each kind's verdict, once settled.
    outcome: Mapping[str, Any]
    previous_id: UUID | None
    applied_at: datetime
    settled_at: datetime | None

    def held(self, kind: str) -> bool | None:
        """Whether `kind` fell on the watched calls; None before the verdict."""
        held = self.outcome.get("held") or {}
        value = held.get(kind)
        return None if value is None else bool(value)


def _heal(row: Any) -> Heal:
    return Heal(
        id=row[0],
        agent_id=row[1],
        kinds=frozenset(str(k) for k in row[2] or ()),
        block=str(row[3] or ""),
        habits=Habits.from_json(row[4]),
        state=row[5],
        ended_because=row[6],
        baseline=Tally.from_json(row[7]),
        outcome=row[8] or {},
        previous_id=row[9],
        applied_at=row[10],
        settled_at=row[11],
    )


async def live_block(session: AsyncSession, *, agent_id: UUID) -> str:
    """The block in force on the agent's calls now: the newest one watching or fixed, so
    putting one back is settling it `rolled_back`. '' when there is none."""
    found = (
        await session.execute(
            text(
                "SELECT block FROM agent_speech_heals WHERE agent_id = :a "
                "AND state IN ('watching', 'fixed') ORDER BY applied_at DESC, id DESC LIMIT 1"
            ),
            {"a": agent_id},
        )
    ).scalar_one_or_none()
    return str(found or "")


async def heals_of(session: AsyncSession, agent_id: UUID, *, since: datetime) -> list[Heal]:
    """The agent's blocks applied since `since`, and whichever is still in force or watching
    from before it, newest first."""
    rows = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM agent_speech_heals WHERE agent_id = :a "
                "AND (applied_at >= :since OR state IN ('watching', 'fixed')) "
                "ORDER BY applied_at DESC, id DESC"
            ),
            {"a": agent_id, "since": since},
        )
    ).all()
    return [_heal(r) for r in rows]


def in_force(heals: Sequence[Heal]) -> Heal | None:
    """The block the agent's calls carry now, among `heals` (newest first)."""
    return next((h for h in heals if h.state in ("watching", "fixed")), None)


def heal_for_kind(heals: Sequence[Heal], kind: str) -> Heal | None:
    """The block that decides where `kind` stands, among `heals` (newest first): the newest
    that names it, passing over one put back because of a different kind (the kind itself
    held, and the block before is in force again)."""
    for heal in heals:
        if kind not in heal.kinds:
            continue
        if heal.state == "rolled_back" and heal.ended_because == "came_back" and heal.held(kind):
            continue
        return heal
    return None


def with_team(heals: Sequence[Heal]) -> frozenset[str]:
    """Kinds a block was put back over among `heals`: our team has them, so the loop does
    not write them again while that block is in the window."""
    kinds: set[str] = set()
    for heal in heals:
        if heal.state != "rolled_back":
            continue
        kinds |= {k for k in heal.kinds if heal.ended_because == "worse" or heal.held(k) is False}
    return frozenset(kinds)


async def apply_block(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    agent_id: UUID,
    kinds: Iterable[str],
    habits: Habits,
    block: str,
    baseline: Tally,
    previous_id: UUID | None,
) -> UUID | None:
    """Write `block` as the agent's block in force and republish its lines and campaigns
    (`queue_live_apply`, in this transaction). None when another block is already being
    watched: one at a time, which the partial unique index decides, not a read first."""
    heal_id = uuid7()
    inserted = (
        await session.execute(
            text(
                "INSERT INTO agent_speech_heals (id, tenant_id, agent_id, kinds, block, habits, "
                "state, baseline, previous_id, applied_at, created_at, updated_at) VALUES (:id, "
                ":t, :a, :k, :b, CAST(:h AS jsonb), 'watching', CAST(:base AS jsonb), :prev, "
                "now(), now(), now()) ON CONFLICT (agent_id) WHERE state = 'watching' "
                "DO NOTHING RETURNING id"
            ),
            {
                "id": heal_id,
                "t": tenant_id,
                "a": agent_id,
                "k": sorted(set(kinds)),
                "b": block,
                "h": json.dumps(habits.as_json(), ensure_ascii=False),
                "base": json.dumps(baseline.as_json()),
                "prev": previous_id,
            },
        )
    ).scalar_one_or_none()
    if inserted is None:
        return None
    run_id = await queue_live_apply(
        session, scope="agent", reason=LIVE_APPLY_REASON, tenant_id=tenant_id, agent_id=agent_id
    )
    await session.execute(
        text("UPDATE agent_speech_heals SET live_apply_run_id = :r WHERE id = :id"),
        {"r": run_id, "id": heal_id},
    )
    return heal_id


async def settle(
    session: AsyncSession, *, tenant_id: UUID, heal: Heal, found: Verdict, after: Tally
) -> bool:
    """Record `found` on a watched block, as a CAS on it still watching. A block put back
    republishes the agent, so its calls carry the block before it again. False when another
    run settled it first."""
    outcome = {**after.as_json(), "held": dict(found.held)}
    result = await session.execute(
        text(
            "UPDATE agent_speech_heals SET state = :s, ended_because = :e, "
            "outcome = CAST(:o AS jsonb), settled_at = now(), updated_at = now() "
            "WHERE id = :id AND state = 'watching'"
        ),
        {"s": found.state, "e": found.ended_because, "o": json.dumps(outcome), "id": heal.id},
    )
    if not getattr(result, "rowcount", 0):
        return False
    if found.state == "rolled_back":
        await queue_live_apply(
            session,
            scope="agent",
            reason=LIVE_APPLY_REASON,
            tenant_id=tenant_id,
            agent_id=heal.agent_id,
        )
    return True


@dataclass(frozen=True, slots=True)
class FleetHeal:
    """One agent's block on the operator's board: ids, kinds, states and counts, no words."""

    id: UUID
    client_slug: str
    agent_id: UUID
    agent_name: str
    kinds: tuple[str, ...]
    state: HealState
    ended_because: HealEnding | None
    block_chars: int
    calls_watched: int
    applied_at: datetime
    settled_at: datetime | None


async def fleet_heals(session: AsyncSession, *, since: datetime, limit: int) -> list[FleetHeal]:
    """Every client's speech-habit blocks applied since `since` or still in force, the ones
    being watched first. Called from an `admin_session()`: `agent_speech_heal_scan` enters
    each client under its own tenant id."""
    rows = (
        await session.execute(
            text(
                "SELECT s.heal_id, o.slug, s.agent_id, s.agent_name, s.kinds, s.state, "
                "s.ended_because, s.block_chars, s.calls_watched, s.applied_at, s.settled_at "
                "FROM agent_speech_heal_scan(:since) s "
                "JOIN organizations o ON o.id = s.scanned_tenant_id "
                "ORDER BY (s.state = 'watching') DESC, s.applied_at DESC LIMIT :n"
            ),
            {"since": since, "n": limit},
        )
    ).all()
    return [
        FleetHeal(
            id=r[0],
            client_slug=str(r[1]),
            agent_id=r[2],
            agent_name=str(r[3] or ""),
            kinds=tuple(sorted(r[4] or ())),
            state=r[5],
            ended_because=r[6],
            block_chars=int(r[7] or 0),
            calls_watched=int(r[8] or 0),
            applied_at=r[9],
            settled_at=r[10],
        )
        for r in rows
    ]


__all__ = [
    "BLOCK_LEAD",
    "HABIT_KINDS",
    "ITEM_MAX_CHARS",
    "LIVE_APPLY_REASON",
    "PLAYBOOK",
    "FleetHeal",
    "Habits",
    "Heal",
    "HealEnding",
    "HealState",
    "Phrase",
    "Swap",
    "Tally",
    "Verdict",
    "apply_block",
    "compose_block",
    "fleet_heals",
    "heal_for_kind",
    "heals_of",
    "in_force",
    "live_block",
    "render",
    "settle",
    "tally",
    "verdict",
    "with_team",
]

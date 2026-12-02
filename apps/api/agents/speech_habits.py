"""The concrete words of an agent's speech habits, read off its own real calls (D-1089).

`agents/speech_heal` writes a block of rules from what this module finds. Everything here
is the turn checks' own reading (`turn_checks`, `script_lint.line_opener`/`line_ending`, the
spoken-style word list), so the block names exactly what "Mistakes on real calls" counted,
and no word list lives in this file.

WHAT MAY BE QUOTED, and why each limit is there:

* Redacted text only (`transcript_turns.text_redacted`, hard rule 5), and any phrase still
  holding a redaction mark is dropped, so a number never reaches the block.
* A phrase is kept only when the agent said it on `MIN_CALLS` different calls, and never
  when it holds the name on any of those calls' leads or list rows: the block is the
  agent's habit, never one caller's details, which is what keeps it outside a contact's
  erasure.
* A phrase that speaks of AI or of recording is never kept (`opening_notices.says_ai`,
  `denies_ai`, `says_recorded`): "say this at most once a call" must never reach the
  truthful answers or the notices (hard rule 5).

Nothing here logs a phrase (hard rule 6).
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final
from uuid import UUID

from calevate_shared.cut_off import likely_cut_off_rows
from calevate_shared.opening_notices import denies_ai, says_ai, says_recorded
from calevate_shared.spoken_guard import opens_with_greeting, without_greeting
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents import turn_checks
from apps.api.agents.call_mistakes import LESSONS, StoredTurn, agent_replies
from apps.api.agents.script_lint import line_ending
from apps.api.agents.speech_heal import ITEM_MAX_CHARS, Habits, Phrase, Swap
from apps.workers.redaction import MASK, PHONE_MASK

#: Calls a phrase must be said on to count as the agent's habit rather than one call's.
#: Not a console setting: one call would let a caller's own details into an agent-wide
#: block, which the erasure exemption of `agent_speech_heals` rests on not happening.
MIN_CALLS: Final = 2

#: A redaction mark: the plain one, and the phone one with its last two digits.
_MASKED: Final = re.compile(
    re.escape(MASK) + "|" + re.escape(PHONE_MASK.split("{", 1)[0]) + r"[^\]]*\]"
)
#: What a phrase's edges shed: space, quote marks, punctuation, the danda and the ellipsis,
#: the non-ASCII ones as escapes (RUF001).
_EDGE: Final = " \t\"'\u201c\u201d\u2018\u2019.,!?;:\u0964\u2026-"


@dataclass(frozen=True, slots=True)
class CallTurns:
    """One call's redacted turns, and the names on its lead and list row."""

    turns: Sequence[StoredTurn]
    unheard: frozenset[int] = frozenset()
    names: tuple[str, ...] = ()


def _flat(phrase: str) -> str:
    return " ".join(phrase.split()).strip(_EDGE)


def _quotable(phrase: str, names: Collection[str]) -> bool:
    if not phrase or len(phrase) > ITEM_MAX_CHARS or _MASKED.search(phrase):
        return False
    if says_ai(phrase) or denies_ai(phrase) or says_recorded(phrase):
        return False
    folded = phrase.casefold()
    return not any(name in folded for name in names)


def _name_words(names: Iterable[str]) -> set[str]:
    """Each word of a name long enough to be one (a two-letter "Sri" is a title)."""
    return {w.casefold() for name in names for w in name.split() if len(w.strip(_EDGE)) > 2}


@dataclass(slots=True)
class _Seen:
    """One phrase across the calls read: its display form, how often, and on which calls."""

    shown: str
    count: int = 0
    calls: set[int] = field(default_factory=set)
    #: For a line: calls on which it was said again, not only said.
    again: set[int] = field(default_factory=set)


def _add(seen: dict[str, _Seen], phrase: str, call: int, *, again: bool = False) -> None:
    shown = _flat(phrase)
    if not shown:
        return
    entry = seen.setdefault(shown.casefold(), _Seen(shown))
    entry.count += 1
    entry.calls.add(call)
    if again:
        entry.again.add(call)


def _opener(reply: str) -> str | None:
    return turn_checks.opener(reply) or turn_checks.reaction_lead(reply)


def _greeting(reply: str) -> str | None:
    if not opens_with_greeting(reply):
        return None
    rest = without_greeting(reply)
    return reply.strip()[: len(reply.strip()) - len(rest)] or None


def habits_in(calls: Sequence[CallTurns], *, language: str, kinds: Collection[str]) -> Habits:
    """The words of each habit in `kinds` the agent showed across `calls`. A reaction or an
    ending counts once it opened or ended `turn_checks.STOCK_OPENER_REPLIES` replies in all;
    a line once it was said again on one call and said on `MIN_CALLS`; a word, a bracket or a
    greeting once it was said on `MIN_CALLS`."""
    openers: dict[str, _Seen] = {}
    closers: dict[str, _Seen] = {}
    lines: dict[str, _Seen] = {}
    brackets: dict[str, _Seen] = {}
    greetings: dict[str, _Seen] = {}
    words: dict[tuple[str, str], set[int]] = {}
    names = _name_words(name for call in calls for name in call.names)
    for n, call in enumerate(calls):
        earlier: list[str] = []
        for reply in agent_replies(call.turns, call.unheard):
            if "same_opening" in kinds and (lead := _opener(reply)):
                _add(openers, lead, n)
            if "same_closing" in kinds and not turn_checks.says_goodbye(reply):
                ending = line_ending(reply, turn_checks.REPLY_ENDING_WORDS)
                if ending:
                    _add(closers, ending, n)
            if "said_again" in kinds or "asked_again" in kinds:
                repeated = turn_checks.said_again(reply, earlier)
                for sentence in turn_checks.sentences(reply):
                    _add(lines, sentence, n, again=sentence == repeated)
                earlier += turn_checks.sentences(reply)
            if "formal_words" in kinds:
                for formal, spoken in turn_checks.formal_swaps(reply, language):
                    words.setdefault((formal, spoken), set()).add(n)
            if "brackets" in kinds:
                for piece in turn_checks.bracketed(reply):
                    _add(brackets, piece, n)
            if "opened_again" in kinds and (hello := _greeting(reply)):
                _add(greetings, hello, n)

    def kept(seen: dict[str, _Seen], *, least: int = 1) -> tuple[Phrase, ...]:
        found = [
            Phrase(s.shown, s.count)
            for s in seen.values()
            if s.count >= least and len(s.calls) >= MIN_CALLS and _quotable(s.shown, names)
        ]
        return tuple(sorted(found, key=lambda p: (-p.count, p.text)))

    stock = turn_checks.STOCK_OPENER_REPLIES
    said_twice = {k: s for k, s in lines.items() if s.again}
    swaps = [
        Swap(formal, spoken, len(on))
        for (formal, spoken), on in words.items()
        if len(on) >= MIN_CALLS and _quotable(formal, names)
    ]
    return Habits(
        openers=kept(openers, least=stock),
        closers=kept(closers, least=stock),
        lines=tuple(
            sorted(
                (
                    Phrase(p.text, len(said_twice[p.text.casefold()].again))
                    for p in kept(said_twice)
                ),
                key=lambda p: (-p.count, p.text),
            )
        ),
        words=tuple(sorted(swaps, key=lambda s: (-s.count, s.formal))),
        brackets=kept(brackets),
        greetings=kept(greetings),
        too_long="too_long" in kinds,
    )


# --- reads -------------------------------------------------------------------------------

_HAS_TURNS: Final = "EXISTS (SELECT 1 FROM transcript_turns t WHERE t.call_id = c.id)"


async def recent_calls(
    session: AsyncSession, agent_id: UUID, *, since: datetime, limit: int
) -> list[CallTurns]:
    """The agent's newest `limit` calls with a transcript since `since`, redacted, with the
    names on each call's lead and list row (to leave out of the block, never shown)."""
    calls = (
        await session.execute(
            text(
                "SELECT c.id, "
                "(SELECT ln.name FROM leads ln WHERE ln.id = c.lead_id), "
                "(SELECT cc.name FROM campaign_contacts cc WHERE cc.campaign_id = c.campaign_id "
                "AND cc.phone_e164 = CASE WHEN c.direction = 'outbound' THEN c.to_e164 "
                "ELSE c.from_e164 END AND cc.name IS NOT NULL LIMIT 1) "
                f"FROM calls c WHERE c.agent_id = :a AND c.started_at >= :since AND {_HAS_TURNS} "
                "ORDER BY c.started_at DESC, c.id DESC LIMIT :n"
            ),
            {"a": agent_id, "since": since, "n": limit},
        )
    ).all()
    if not calls:
        return []
    rows = (
        await session.execute(
            text(
                "SELECT call_id, idx, speaker, COALESCE(text_redacted, ''), start_ms "
                "FROM transcript_turns WHERE call_id = ANY(:ids) ORDER BY call_id, idx"
            ),
            {"ids": [c[0] for c in calls]},
        )
    ).all()
    by_call: dict[UUID, list[tuple[int, str, str, int | None]]] = {}
    for call_id, idx, speaker, said, start in rows:
        by_call.setdefault(call_id, []).append((int(idx), str(speaker), str(said), start))
    out: list[CallTurns] = []
    for call_id, lead_name, list_name in calls:
        turns = by_call.get(call_id, [])
        out.append(
            CallTurns(
                turns=[StoredTurn(i, sp, said) for i, sp, said, _ in turns],
                unheard=frozenset(
                    likely_cut_off_rows((i, sp, len(said), st) for i, sp, said, st in turns)
                ),
                names=tuple(str(n) for n in (lead_name, list_name) if n),
            )
        )
    return out


async def kind_calls_since(
    session: AsyncSession, agent_id: UUID, *, since: datetime, kinds: Iterable[str]
) -> dict[str, int]:
    """Calls of the agent that started after `since` showing each of `kinds`."""
    rows = await session.execute(
        text(
            "SELECT kind, count(DISTINCT call_id) FROM call_mistakes WHERE agent_id = :a "
            "AND call_started_at > :since AND kind = ANY(:k) GROUP BY kind"
        ),
        {"a": agent_id, "since": since, "k": sorted(set(kinds))},
    )
    return {str(kind): int(n) for kind, n in rows}


async def call_kinds(
    session: AsyncSession,
    agent_id: UUID,
    *,
    after: datetime,
    before: datetime | None = None,
    limit: int,
    newest_first: bool,
) -> list[list[str]]:
    """The mistake kinds each checked call of the agent showed, for calls that started after
    `after` (and not after `before`): the first `limit` of them, or the newest. A call is
    checked once it has a transcript, as `call_mistakes` counts clean calls."""
    order = "c.started_at DESC, c.id DESC" if newest_first else "c.started_at, c.id"
    rows = (
        await session.execute(
            text(
                "SELECT c.id, COALESCE(array_agg(m.kind) FILTER (WHERE m.kind IS NOT NULL), "
                "'{}') FROM calls c LEFT JOIN call_mistakes m ON m.call_id = c.id "
                "WHERE c.agent_id = :a AND c.started_at > :after "
                "AND (CAST(:before AS timestamptz) IS NULL "
                "OR c.started_at <= CAST(:before AS timestamptz)) "
                f"AND {_HAS_TURNS} GROUP BY c.id, c.started_at ORDER BY {order} LIMIT :n"
            ),
            {"a": agent_id, "after": after, "before": before, "n": limit},
        )
    ).all()
    return [[str(k) for k in kinds if k in LESSONS] for _id, kinds in rows]


__all__ = [
    "MIN_CALLS",
    "CallTurns",
    "call_kinds",
    "habits_in",
    "kind_calls_since",
    "recent_calls",
]

"""The operator's board of mistakes on real calls: what still reaches callers, across every
client, worked out from the calls on the engine in use (`agents/mistake_states`).

The page and the hourly watch (`workers/call_mistake_watch`), which opens and closes the one
healer item a kind has, read this same board, so the list and the item never disagree.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents import mistake_fixes, speech_heal, turn_checks
from apps.api.agents.call_mistakes import LESSONS, WINDOW_DAYS
from apps.api.agents.mistake_states import CheckedCalls, KindRun, Sighting, live_handles
from apps.api.agents.speech_stops import speech_stops_by_kind
from apps.api.core.settings import get_settings
from apps.api.healer import incidents
from apps.api.healer.playbooks import CALL_MISTAKE_REACHING

#: - `reaching`: callers hear it on the engine in use.
#: - `back`: the same, after it had been gone for enough calls.
#: - `stopped`: the call loop stops it before it is spoken, and callers do not hear it.
#: - `quiet`: it was seen, and enough calls since did not show it.
#: - `no_calls`: seen before, with too few calls on the engine in use to say anything.
#: - `never_seen`: no call has ever shown it.
BoardState = Literal["reaching", "back", "stopped", "quiet", "no_calls", "never_seen"]
REACHING_STATES: Final[frozenset[BoardState]] = frozenset({"reaching", "back"})
_ORDER: Final[dict[BoardState, int]] = {
    "reaching": 0,
    "back": 0,
    "stopped": 1,
    "quiet": 2,
    "no_calls": 3,
    "never_seen": 4,
}

#: Where a kind is fixed: `script` (Pip repairs the line that causes it, on its Inbound line
#: or campaign), `agent` (the healer writes a rule into the agent's own call rules) or `platform` (a
#: rule of ours; nobody else can fix it).
FixedIn = Literal["script", "agent", "platform"]

#: The healer item of a kind that still reaches callers: one per kind, for our team. Its key
#: ends in the kind, which is how the healer page links to the kind on the board.
ITEM_PLAYBOOK: Final = CALL_MISTAKE_REACHING
ITEM_TRIGGER: Final = CALL_MISTAKE_REACHING

#: Script fixes read for the board's counts and the grouped list; the scan returns one row per
#: agent, kind and repeat in the window.
FIXES_READ: Final = 1000
#: How far back "the last call was on ..." looks when the engine in use has had none.
LAST_CALL_DAYS: Final = 365


def item_key(kind: str) -> str:
    return incidents.dedupe_key(ITEM_PLAYBOOK, kind)


def fixed_in(kind: str) -> FixedIn:
    if kind in speech_heal.HABIT_KINDS:
        return "agent"
    return "platform" if kind in turn_checks.IN_CALL_KINDS else "script"


def board_state(
    runs: Sequence[KindRun], *, ever_seen: bool, stopped: int, checked_calls: int, enough: int
) -> BoardState:
    """`runs` holds one run per account whose calls on the engine in use showed the kind."""
    heard = [run for run in runs if run.clean < enough]
    if heard:
        return "back" if any(run.back for run in heard) else "reaching"
    if stopped > 0:
        return "stopped"
    if runs:
        return "quiet"
    if not ever_seen:
        return "never_seen"
    return "quiet" if checked_calls >= enough else "no_calls"


@dataclass(slots=True)
class _Fleet:
    accounts: dict[UUID, CheckedCalls] = field(default_factory=dict)
    #: (agent, kind) pairs the calls on the engine in use showed.
    agent_kinds: set[tuple[UUID, str]] = field(default_factory=set)
    first_call_at: datetime | None = None
    last_call_at: datetime | None = None


async def _read_fleet(session: AsyncSession, *, since: datetime, handles: str) -> _Fleet:
    fleet = _Fleet()
    rows = await session.execute(
        text(
            "SELECT scanned_tenant_id, agent_id, call_id, call_started_at, seq, kinds, turn_idxs "
            "FROM checked_call_scan(:since, :handles)"
        ),
        {"since": since, "handles": handles},
    )
    for tenant_id, agent_id, call_id, at, seq, kinds, turns in rows:
        account = fleet.accounts.setdefault(tenant_id, CheckedCalls())
        account.total = max(account.total, int(seq))
        fleet.first_call_at = min(fleet.first_call_at or at, at)
        fleet.last_call_at = max(fleet.last_call_at or at, at)
        for kind, turn_idx in zip(kinds, turns, strict=True):
            account.seen.setdefault(kind, []).append(Sighting(call_id, at, turn_idx, int(seq)))
            fleet.agent_kinds.add((agent_id, kind))
    return fleet


async def live_agent_kinds(
    session: AsyncSession, *, now: datetime | None = None
) -> set[tuple[UUID, str]]:
    """The (agent, kind) pairs calls on the engine in use showed in the window."""
    since = (now or datetime.now(UTC)) - timedelta(days=WINDOW_DAYS)
    return (await _read_fleet(session, since=since, handles=live_handles())).agent_kinds


@dataclass(frozen=True, slots=True)
class Example:
    """A call that showed a kind, to open as its client, and the line it showed on."""

    call_id: UUID
    client_slug: str
    started_at: datetime
    turn_idx: int


@dataclass(frozen=True, slots=True)
class Earlier:
    """What calls outside the judged ones showed: another engine's, or older than the window."""

    calls: int
    last_seen_at: datetime
    call_id: UUID
    client_slug: str


@dataclass(frozen=True, slots=True)
class Tried:
    """What was done about a kind in the window."""

    #: Pip's script fixes, and how many are drafts from before it saved them itself (D-1038)
    #: that still wait for their owner.
    drafts: int = 0
    drafts_waiting: int = 0
    #: Rules written into an agent's own call rules, and how many were taken out again.
    agent_rules: int = 0
    agent_rules_out: int = 0


@dataclass(frozen=True, slots=True)
class BoardRow:
    kind: str
    state: BoardState
    #: Calls on the engine in use that showed it, and the clients they were for.
    calls: int
    accounts: int
    #: Times the call loop stopped it before it was spoken.
    stopped: int
    #: Checked calls since it was last heard: the fewest of the clients that heard it.
    clean_calls: int
    last_seen_at: datetime | None
    #: Newest first.
    examples: tuple[Example, ...]
    earlier: Earlier | None
    tried: Tried
    #: When the open healer item of this kind was opened.
    item_opened_at: datetime | None
    note: str | None
    noted_at: datetime | None
    noted_by: str | None


@dataclass(frozen=True, slots=True)
class Board:
    rows: tuple[BoardRow, ...]
    #: Checked calls on the engine in use, in the window.
    checked_calls: int
    first_call_at: datetime | None
    #: The last checked call on any engine.
    last_call_at: datetime | None


async def _slugs(session: AsyncSession, tenant_ids: Iterable[UUID]) -> dict[UUID, str]:
    rows = await session.execute(
        text("SELECT id, slug FROM organizations WHERE id = ANY(:ids)"), {"ids": list(tenant_ids)}
    )
    return {tid: str(slug) for tid, slug in rows}


@dataclass(slots=True)
class _Past:
    calls: int
    tenants: set[UUID]
    last_at: datetime
    call_id: UUID
    tenant_id: UUID


async def _past(session: AsyncSession, judged_calls: Iterable[UUID]) -> dict[str, _Past]:
    """Every sighting outside the judged calls, however old: "never seen" is a claim about all
    of them. One row per client and kind leaves the database, newest first."""
    rows = await session.execute(
        text(
            "SELECT s.scanned_tenant_id, s.kind, count(*), max(s.call_started_at) AS last_at, "
            "(array_agg(s.call_id ORDER BY s.call_started_at DESC))[1] "
            "FROM call_mistake_scan('-infinity') s WHERE NOT (s.call_id = ANY(:judged)) "
            "GROUP BY s.scanned_tenant_id, s.kind ORDER BY last_at DESC"
        ),
        {"judged": list(judged_calls)},
    )
    out: dict[str, _Past] = {}
    for tenant_id, kind, calls, last_at, last_call in rows:
        past = out.setdefault(str(kind), _Past(0, set(), last_at, last_call, tenant_id))
        past.calls += int(calls)
        past.tenants.add(tenant_id)
    return out


async def _tried(session: AsyncSession, *, since: datetime) -> dict[str, Tried]:
    drafts: dict[str, list[str]] = {}
    for fix in await mistake_fixes.fleet_fixes(session, since=since, limit=FIXES_READ):
        if fix.attempts > 0:
            drafts.setdefault(fix.kind, []).append(fix.state)
    rules: dict[str, list[str]] = {}
    for heal in await speech_heal.fleet_heals(session, since=since, limit=FIXES_READ):
        for kind in heal.kinds:
            rules.setdefault(kind, []).append(heal.state)
    return {
        kind: Tried(
            drafts=len(drafts.get(kind, ())),
            drafts_waiting=drafts.get(kind, []).count("proposed"),
            agent_rules=len(rules.get(kind, ())),
            agent_rules_out=rules.get(kind, []).count("rolled_back"),
        )
        for kind in drafts.keys() | rules.keys()
    }


async def _notes(session: AsyncSession) -> Mapping[str, tuple[str, datetime, str | None]]:
    rows = await session.execute(
        text(
            "SELECT DISTINCT ON (f.kind) f.kind, f.note, f.fixed_at, a.name "
            "FROM platform_mistake_fixes f JOIN admin_users a ON a.id = f.fixed_by "
            "ORDER BY f.kind, f.fixed_at DESC"
        )
    )
    return {str(kind): (str(note), at, by) for kind, note, at, by in rows}


async def _open_items(session: AsyncSession) -> dict[str, datetime]:
    rows = await session.execute(
        text(
            "SELECT dedupe_key, opened_at FROM heal_incidents "
            "WHERE playbook = :p AND resolved_at IS NULL"
        ),
        {"p": ITEM_PLAYBOOK},
    )
    return {str(key): at for key, at in rows}


async def read_board(session: AsyncSession, *, now: datetime | None = None) -> Board:
    """Every lesson kind, the ones callers still hear first and the most frequent of those on
    top. Called from an `admin_session()`: the scans enter each client under its own tenant id,
    and only an admin session can list the clients."""
    now = now or datetime.now(UTC)
    since = now - timedelta(days=WINDOW_DAYS)
    enough = get_settings().call_mistake_enough_calls
    fleet = await _read_fleet(session, since=since, handles=live_handles())
    checked = sum(account.total for account in fleet.accounts.values())
    last_call_at = fleet.last_call_at
    if last_call_at is None:
        other = await _read_fleet(session, since=now - timedelta(days=LAST_CALL_DAYS), handles="")
        last_call_at = other.last_call_at
    past = await _past(
        session,
        {s.call_id for a in fleet.accounts.values() for seen in a.seen.values() for s in seen},
    )
    stops = await speech_stops_by_kind(session, since)
    tried = await _tried(session, since=since)
    notes = await _notes(session)
    items = await _open_items(session)
    slugs = await _slugs(session, {*fleet.accounts, *(p.tenant_id for p in past.values())})

    rows: list[BoardRow] = []
    for kind in LESSONS:
        before = past.get(kind)
        runs: list[KindRun] = []
        examples: list[Example] = []
        for tenant_id, account in fleet.accounts.items():
            run = account.run(
                kind,
                seen_before=before is not None and tenant_id in before.tenants,
                enough=enough,
            )
            if run is None:
                continue
            runs.append(run)
            examples.extend(
                Example(s.call_id, slugs[tenant_id], s.started_at, s.turn_idx)
                for s in account.seen[kind]
            )
        examples.sort(key=lambda e: e.started_at, reverse=True)
        stopped = stops.get(kind, 0)
        note, noted_at, noted_by = notes.get(kind, (None, None, None))
        rows.append(
            BoardRow(
                kind=kind,
                state=board_state(
                    runs,
                    ever_seen=before is not None,
                    stopped=stopped,
                    checked_calls=checked,
                    enough=enough,
                ),
                calls=len(examples),
                accounts=len(runs),
                stopped=stopped,
                clean_calls=min((run.clean for run in runs), default=checked),
                last_seen_at=examples[0].started_at if examples else None,
                examples=tuple(examples),
                earlier=(
                    None
                    if before is None
                    else Earlier(
                        calls=before.calls,
                        last_seen_at=before.last_at,
                        call_id=before.call_id,
                        client_slug=slugs[before.tenant_id],
                    )
                ),
                tried=tried.get(kind, Tried()),
                item_opened_at=items.get(item_key(kind)),
                note=note,
                noted_at=noted_at,
                noted_by=noted_by,
            )
        )
    rows.sort(
        key=lambda r: (
            _ORDER[r.state],
            -r.calls,
            -r.stopped,
            -(r.earlier.calls if r.earlier else 0),
            r.kind,
        )
    )
    return Board(
        rows=tuple(rows),
        checked_calls=checked,
        first_call_at=fleet.first_call_at,
        last_call_at=last_call_at,
    )


__all__ = [
    "FIXES_READ",
    "ITEM_PLAYBOOK",
    "ITEM_TRIGGER",
    "REACHING_STATES",
    "Board",
    "BoardRow",
    "BoardState",
    "Earlier",
    "Example",
    "FixedIn",
    "Tried",
    "board_state",
    "fixed_in",
    "item_key",
    "live_agent_kinds",
    "read_board",
]

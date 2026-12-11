"""Plivo's calls against our records: the ones it still has live, the dials it still holds in its
queue, and yesterday's record of every call on the account.

* `sweep_plivo_live_calls`, every five minutes. A call Plivo has live holds one of the account's
  calls at once and is charged by the minute. One whose call our records closed, or that no
  record of ours explains, is hung up once it has been left long enough, and said so.
* `sweep_plivo_queued_calls`, every minute. Plivo queues dials over the account's calls a second
  rather than refusing them, so a dial can ring minutes late: after the calling window closed,
  after the person asked not to be called, or after our records gave it up. Each is cancelled.
* `reconcile_plivo_calls`, each morning. Every call record Plivo holds for yesterday (IST) is
  matched to a call of ours. A call on the account that our system did not make is a security
  signal; an answered call of ours Plivo has no record of is a billing one. Plivo keeps records
  for 90 days only, so this cannot wait for somebody to ask.

WHAT IS NEVER HUNG UP. A call our records hold open, and any call that shares a number with one:
a person put through by `<Dial>` is a second Plivo call whose number is the first's, and Plivo's
live list does not say which call a leg belongs to. A call on a number another engine answers
(Bolna on our Plivo account) is that engine's. A call on one of our numbers with no record of ours
may be one our call service never saw (it was down and the business's phone was rung), so it is
left for the longest a call can last before it is hung up.

Nothing about a person is written anywhere: Redis holds Plivo's call ids, our call ids and
counts. Numbers are compared in memory and never logged (hard rule 6).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Awaitable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final, Literal, cast
from uuid import UUID

from calevate_shared.calling_window import IST
from calevate_shared.engine_scope import engine_of_handle
from sqlalchemy import text

from apps.api.campaigns.business_window import effective_hours_sql
from apps.api.campaigns.engine_numbers import platform_lines
from apps.api.campaigns.service import campaign_hours_open
from apps.api.compliance.service import person_level_refusal
from apps.api.core.alerting import alert
from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.db.session import dialled_number_session, tenant_session, untenanted_session
from apps.api.engine import plivo_calls
from apps.api.engine import voice_records as records
from apps.api.engine.carriers import PlivoCarrier, carrier
from apps.api.engine.voice_records import CallRow
from apps.api.reliability.call_claims import plus
from apps.workers.fleet_walk import WalkBudget
from apps.workers.voice_calls import GIVE_UP_AFTER, SWEEP_CAP

log = get_logger(__name__)

#: Every five minutes, between the even minutes `sweep_voice_calls` runs on.
LIVE_SWEEP_MINUTES: Final = set(range(3, 60, 5))
LIVE_SWEEP_EVERY: Final = timedelta(minutes=5)
#: Every minute, at this second.
QUEUED_SWEEP_SECOND: Final = 25
#: IST hours the daily walk runs at; each continues where the last stopped. The first is after
#: yesterday's end plus the record search's margin (06:00), so the records it pages through no
#: longer change under it.
RECONCILE_HOURS: Final = frozenset({7, 8, 9, 10})
RECONCILE_MINUTE: Final = 41

LONGEST_CALL: Final = plivo_calls.LONGEST_CALL
#: Each sweep's own budget, well under the five minutes between live sweeps.
SWEEP_BUDGET: Final = timedelta(seconds=120)
#: How far apart our dial and Plivo's record of it may be: a dial that waits in the queue longer
#: is cancelled, and one nothing was heard of is closed by then.
DIAL_TOLERANCE: Final = GIVE_UP_AFTER
#: The most of a day's calls one walk reads; past it the day is reported as not checked.
DAY_CAP: Final = 50_000
_LOAD_BATCH: Final = 500

LIVE_SEEN_KEY: Final = "calevate:plivo:live-seen"
_DAY_KEY: Final = "calevate:plivo:records:{day}"
_DAY_MATCHED_KEY: Final = "calevate:plivo:records:{day}:matched"
#: Every record already counted that day, so one listed by our account and by a client's
#: sub-account (D-1126) is counted once.
_DAY_SEEN_KEY: Final = "calevate:plivo:records:{day}:seen"
_DAY_TTL_S: Final = 3 * 24 * 3600

Holder = Literal["ours", "other_engine", "nobody"]
OrphanKind = Literal["closed_here", "unrecorded", "foreign"]


def _plivo() -> PlivoCarrier | None:
    line = carrier("plivo")
    return line if isinstance(line, PlivoCarrier) and line.ready() else None


def _pair(ours: str, person: str) -> tuple[str, str]:
    return plus(ours), plus(person)


async def _by_tenant(wanted: list[tuple[UUID, UUID]]) -> list[CallRow]:
    by_tenant: dict[UUID, list[UUID]] = {}
    for tenant_id, call_id in wanted:
        by_tenant.setdefault(tenant_id, []).append(call_id)
    rows: list[CallRow] = []
    for tenant_id, ids in by_tenant.items():
        for at in range(0, len(ids), _LOAD_BATCH):
            rows.extend(await records.load_calls(tenant_id, ids[at : at + _LOAD_BATCH]))
    return rows


@dataclass(slots=True)
class _Numbers:
    """Who holds a number on our account, asked once per number per run."""

    lines: frozenset[str] | None = None
    known: dict[str, Holder] = field(default_factory=dict)

    async def of(self, number: str) -> Holder:
        if not number:
            return "nobody"
        if number not in self.known:
            self.known[number] = await self._ask(number)
        return self.known[number]

    async def _ask(self, number: str) -> Holder:
        async with dialled_number_session(number) as session:
            held = (
                await session.execute(
                    text(
                        "SELECT engine_number_ref FROM phone_numbers "
                        "WHERE e164 = :e AND released_at IS NULL"
                    ),
                    {"e": number},
                )
            ).first()
        if held is not None:
            ref = str(held[0] or "")
            engine = engine_of_handle(ref, selected=get_settings().engine) if ref else None
            # An unnamed handle is our own loop's or the fake's: only another engine's name
            # makes the call that engine's.
            return "other_engine" if engine not in (None, "fake", records.ENGINE) else "ours"
        if self.lines is None:
            async with untenanted_session() as session:
                self.lines = await platform_lines(session)
        digits = "".join(ch for ch in number if ch.isdigit())
        return "ours" if digits in self.lines else "nobody"

    async def of_call(self, *numbers: str) -> Holder:
        held = {await self.of(number) for number in numbers}
        if "other_engine" in held:
            return "other_engine"
        return "ours" if "ours" in held else "nobody"


@dataclass(slots=True)
class _OpenCalls:
    """Our calls still open, read once per sweep and only when a Plivo call needs them."""

    numbers: frozenset[str]
    #: (our number, person) of each outbound dial not yet answered: its id is our dial's.
    dials: dict[tuple[str, str], list[CallRow]]
    #: The scan was capped, so a call missing from here may still be open.
    complete: bool

    @classmethod
    async def read(cls, now: datetime) -> _OpenCalls:
        wanted = await records.scan_calls("unsettled", since=now, cap=SWEEP_CAP)
        rows = await _by_tenant(wanted)
        numbers: set[str] = set()
        dials: dict[tuple[str, str], list[CallRow]] = {}
        for row in rows:
            facts = row.facts()
            numbers.update(n for n in (plus(facts.ours), plus(facts.person)) if n)
            if row.direction == "outbound" and row.opened_at is None:
                dials.setdefault(_pair(facts.ours, facts.person), []).append(row)
        return cls(frozenset(numbers), dials, complete=len(wanted) < SWEEP_CAP)


_Closed = dict[tuple[str, str], list[CallRow]]


async def _closed_dials(now: datetime) -> _Closed:
    """(our number, person) of each dial of ours on Plivo that was never answered and that our
    records closed recently enough for its call to be live still. Its row holds our dial's id, so a
    call Plivo placed for it anyway is known by its numbers and when it began."""
    wanted = await records.scan_calls("recent", since=now - LONGEST_CALL, cap=SWEEP_CAP)
    closed: _Closed = {}
    for row in await _by_tenant(wanted):
        if (
            row.settled_at is None
            or row.carrier != "plivo"
            or row.direction != "outbound"
            or row.opened_at is not None
        ):
            continue
        facts = row.facts()
        key = _pair(facts.ours, facts.person)
        if all(key):
            closed.setdefault(key, []).append(row)
    return closed


def _dial_behind(rows: list[CallRow], first_seen: datetime) -> CallRow | None:
    """The closed dial a call first seen then was placed for: it began at most the queue's limit
    after the dial, and was listed by the next sweep. A call to the same person later on, such as
    the business's own phone being rung for them, is not taken for it."""
    window = DIAL_TOLERANCE + LIVE_SWEEP_EVERY
    behind = [row for row in rows if row.created_at <= first_seen <= row.created_at + window]
    return max(behind, key=lambda row: row.created_at) if behind else None


# --- calls Plivo has live -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Orphan:
    kind: OrphanKind
    #: From when it has been an orphan: our records closed it, or it was first seen.
    since: datetime

    def due(self, now: datetime, grace: timedelta) -> bool:
        wait = grace + LONGEST_CALL if self.kind == "unrecorded" else grace
        return now - self.since >= wait


@dataclass(slots=True)
class _LiveJudge:
    plivo: PlivoCarrier
    now: datetime
    numbers: _Numbers = field(default_factory=_Numbers)
    _open: _OpenCalls | None = None
    _closed: _Closed | None = None

    async def open_calls(self) -> _OpenCalls:
        if self._open is None:
            self._open = await _OpenCalls.read(self.now)
        return self._open

    async def closed(self) -> _Closed:
        if self._closed is None:
            self._closed = await _closed_dials(self.now)
        return self._closed

    async def judge(
        self, call_id: str, first_seen: datetime, on: PlivoCarrier | None = None
    ) -> _Orphan | None:
        """What this live call is: None for one that is ours and going, or another engine's.
        `on`: the account that listed it (a client's sub-account, D-1126), else ours."""
        row = await _call_named(call_id)
        if row is not None:
            return None if row.settled_at is None else _Orphan("closed_here", row.settled_at)
        live = await plivo_calls.live_call(on or self.plivo, call_id)
        if live is None:
            return None  # over since it was listed
        opened = await self.open_calls()
        if {live.from_number, live.to_number} & opened.numbers or not opened.complete:
            # A leg of a call we hold, or one we cannot rule out while the scan was capped.
            return None
        holder = await self.numbers.of_call(live.from_number, live.to_number)
        if holder == "other_engine":
            return None
        if holder == "nobody":
            return _Orphan("foreign", first_seen)
        if live.direction == "outbound":
            dials = (await self.closed()).get(_pair(live.from_number, live.to_number), [])
            dial = _dial_behind(dials, first_seen)
            if dial is not None:
                return _Orphan("closed_here", dial.settled_at or first_seen)
        return _Orphan("unrecorded", first_seen)


async def _call_named(key: str) -> CallRow | None:
    """Our call whose id, or whose Plivo id, is `key`."""
    found = await records.find_call(key)
    if found is None:
        return None
    rows = await records.load_calls(found[0], [found[1]])
    return rows[0] if rows else None


async def _first_seen(ids: list[str], now: datetime) -> dict[str, datetime]:
    """When each listed call was first listed; calls no longer listed are forgotten. Unreadable,
    every call counts as seen now, which only ever delays a hang-up."""
    redis = get_redis()
    try:
        held = await cast("Awaitable[dict[str, str]]", redis.hgetall(LIVE_SEEN_KEY))
        gone = [call_id for call_id in held if call_id not in ids]
        fresh = {call_id: str(now.timestamp()) for call_id in ids if call_id not in held}
        if gone:
            await cast("Awaitable[int]", redis.hdel(LIVE_SEEN_KEY, *gone))
        if fresh:
            await cast("Awaitable[int]", redis.hset(LIVE_SEEN_KEY, mapping=fresh))
            await redis.expire(LIVE_SEEN_KEY, int((LONGEST_CALL * 2).total_seconds()))
    except Exception as exc:
        log.warning("plivo_live_seen_unreadable", extra={"error": type(exc).__name__})
        return dict.fromkeys(ids, now)
    seen = {**held, **fresh}
    return {call_id: datetime.fromtimestamp(float(seen[call_id]), UTC) for call_id in ids}


async def _listed(
    plivo: PlivoCarrier, status: plivo_calls.ListedStatus
) -> tuple[dict[str, PlivoCarrier], int]:
    """Every call Plivo lists as `status` on our account and on each client's sub-account
    (D-1126), each with the account that listed it, and how many sub-accounts could not be read.
    Raises when our own account's list cannot be read."""
    accounts, unread = await plivo.every_account()
    listed: dict[str, PlivoCarrier] = {}
    for account in accounts:
        try:
            ids = await plivo_calls.listed_call_ids(account, status)
        except Exception as exc:
            if account is plivo:
                raise
            unread += 1
            log.warning("plivo_subaccount_calls_unread", extra={"error": type(exc).__name__})
            continue
        # A call a sub-account lists is that sub-account's to hang up, even if ours lists it.
        listed.update(dict.fromkeys(ids, account))
    return listed, unread


def _counted(counts: Counter[str]) -> str:
    return ", ".join(f"{n} {kind.replace('_', ' ')}" for kind, n in sorted(counts.items()))


async def sweep_plivo_live_calls(ctx: dict[str, Any]) -> str:
    """Hang up the calls Plivo keeps live that no open call of ours explains."""
    del ctx
    plivo = _plivo()
    if plivo is None:
        return "skipped"
    now = datetime.now(UTC)
    try:
        listed, unread = await _listed(plivo, "live")
    except Exception as exc:
        _unreachable("live", exc)
        return "unreachable"
    ids = list(listed)
    seen = await _first_seen(ids, now)
    cfg = get_settings()
    grace = timedelta(minutes=cfg.plivo_orphan_grace_minutes)
    judge = _LiveJudge(plivo, now)
    budget = WalkBudget(SWEEP_BUDGET)
    hung: Counter[str] = Counter()
    kept: Counter[str] = Counter()
    foreign = 0
    for call_id in ids:
        if budget.spent():
            break
        try:
            orphan = await judge.judge(call_id, seen.get(call_id, now), listed[call_id])
            if orphan is None:
                continue
            foreign += orphan.kind == "foreign"
            if not orphan.due(now, grace):
                continue
            if not cfg.plivo_orphan_hang_up:
                kept[orphan.kind] += 1
                continue
            if await listed[call_id].hang_up(call_id):
                hung[orphan.kind] += 1
                log.warning(
                    "plivo_orphan_call_hung_up",
                    extra={"carrier_call_id": call_id, "kind": orphan.kind},
                )
        except Exception as exc:  # one call must not stop the rest
            unread += 1
            log.warning("plivo_live_call_unread", extra={"error": type(exc).__name__})
    if foreign:
        alert(
            "CORE_LOGIC",
            "plivo_call_from_nowhere",
            detail=f"{foreign} call(s) are live on our Plivo account on no number of ours and "
            "with no record of ours. Our system did not place them: check who holds the account's "
            "Auth ID and token, and change the token if in doubt.",
            episode="live",
        )
    if hung:
        alert(
            "WORKER_DELIVERY",
            "plivo_orphan_call",
            detail=f"Hung up {sum(hung.values())} call(s) Plivo still had live ({_counted(hung)}). "
            "Each held one of the account's calls at once and was being charged.",
            episode="hung_up",
        )
    if kept:
        alert(
            "WORKER_DELIVERY",
            "plivo_orphan_call",
            detail=f"{sum(kept.values())} call(s) Plivo still has live ({_counted(kept)}) were "
            "left because hanging them up is switched off. Each holds one of the account's calls "
            "at once and is being charged.",
            episode="kept",
        )
    if unread or budget.exhausted:
        _unreachable("live", None, count=unread, truncated=budget.exhausted)
    return f"live={len(ids)} hung={sum(hung.values())} kept={sum(kept.values())}"


def _unreachable(
    what: str, exc: BaseException | None, *, count: int = 0, truncated: bool = False
) -> None:
    if exc is not None:
        log.warning("plivo_call_list_unread", extra={"list": what, "error": type(exc).__name__})
    parts = []
    if exc is not None:
        parts.append(f"Plivo's list of {what} calls could not be read")
    if count:
        parts.append(f"{count} {what} call(s) could not be read")
    if truncated:
        parts.append("the sweep ran out of time before the end of the list")
    alert(
        "WORKER_DELIVERY",
        "plivo_call_sweep_unreachable",
        detail="; ".join(parts) + ". The next sweep asks again.",
        episode=what,
    )


# --- dials still in Plivo's queue -----------------------------------------------------------


async def _queued_row(
    plivo: PlivoCarrier, call_id: str, judge: _LiveJudge
) -> tuple[CallRow | None, Holder]:
    """Our call behind a queued dial, else who holds its numbers."""
    row = await _call_named(call_id)
    if row is not None:
        return row, "ours"
    queued = await plivo_calls.queued_call(plivo, call_id)
    if queued is None:
        return None, "other_engine"  # left the queue since it was listed
    if queued.request_id and (row := await _call_named(queued.request_id)) is not None:
        return row, "ours"
    dials = (await judge.open_calls()).dials.get(_pair(queued.from_number, queued.to_number))
    if dials:
        return min(dials, key=lambda row: row.created_at), "ours"
    return None, await judge.numbers.of_call(queued.from_number, queued.to_number)


async def _why_cancel(row: CallRow, now: datetime) -> str | None:
    """Why this dial must not ring now, or None."""
    if row.settled_at is not None:
        return "closed"
    if row.direction != "outbound" or row.opened_at is not None:
        return None
    if now - row.created_at >= timedelta(minutes=get_settings().plivo_queued_max_minutes):
        return "stale"
    person = plus(row.facts().person)
    if not person:
        return None
    async with tenant_session(row.tenant_id) as session:
        refused = await person_level_refusal(session, tenant_id=row.tenant_id, phone_e164=person)
        if refused is not None:
            return "contact_refused"
        hours = (
            await session.execute(
                text(
                    f"SELECT (SELECT {effective_hours_sql('c')} FROM campaigns c "
                    "WHERE c.id = k.campaign_id) FROM calls k WHERE k.id = :id"
                ),
                {"id": row.id},
            )
        ).scalar()
    # The compliance gate's own clock: the platform window, narrowed by the campaign's.
    if not campaign_hours_open(hours, now.astimezone(IST)):
        return "calling_hours"
    return None


async def _note_cancelled(row: CallRow, reason: str) -> None:
    """Closing paths keep a refusal's reason (`voice_calls._close_unopened`, the sweep)."""
    async with tenant_session(row.tenant_id) as session:
        await session.execute(
            text(
                "UPDATE voice_calls SET cause = :cause, updated_at = now() "
                "WHERE id = :id AND settled_at IS NULL AND opened_at IS NULL"
            ),
            {"id": row.id, "cause": f"queue_cancelled_{reason}"[:64]},
        )


async def sweep_plivo_queued_calls(ctx: dict[str, Any]) -> str:
    """Cancel queued dials that must no longer ring."""
    del ctx
    plivo = _plivo()
    if plivo is None:
        return "skipped"
    now = datetime.now(UTC)
    try:
        listed, unread = await _listed(plivo, "queued")
    except Exception as exc:
        _unreachable("queued", exc)
        return "unreachable"
    ids = list(listed)
    judge = _LiveJudge(plivo, now)
    budget = WalkBudget(SWEEP_BUDGET)
    cancelled: Counter[str] = Counter()
    unmatched = 0
    for call_id in ids:
        if budget.spent():
            break
        try:
            row, holder = await _queued_row(listed[call_id], call_id, judge)
            if row is None:
                unmatched += holder != "other_engine"
                continue
            reason = await _why_cancel(row, now)
            if reason is None:
                continue
            await listed[call_id].hang_up(call_id)
            if reason != "closed":
                await _note_cancelled(row, reason)
            cancelled[reason] += 1
            log.warning(
                "plivo_queued_call_cancelled", extra={"call_id": str(row.id), "reason": reason}
            )
        except Exception as exc:
            unread += 1
            log.warning("plivo_queued_call_unread", extra={"error": type(exc).__name__})
    if cancelled:
        alert(
            "WORKER_DELIVERY",
            "plivo_queued_call_cancelled",
            detail=f"Cancelled {sum(cancelled.values())} dial(s) still waiting in Plivo's queue "
            f"({_counted(cancelled)}). Dials over the account's calls a second wait there; many "
            "of these mean campaigns dial faster than the account allows.",
        )
    if unmatched:
        alert(
            "WORKER_DELIVERY",
            "plivo_queued_call_unmatched",
            detail=f"{unmatched} dial(s) waiting in Plivo's queue match no call of ours, so "
            "nothing could check whether they may ring. They were left.",
        )
    if unread or budget.exhausted:
        _unreachable("queued", None, count=unread, truncated=budget.exhausted)
    return f"queued={len(ids)} cancelled={sum(cancelled.values())} unmatched={unmatched}"


# --- yesterday's call records ---------------------------------------------------------------


@dataclass(slots=True)
class _DayCalls:
    """Our Plivo calls of one IST day, as the walk matches records against them."""

    by_call_id: dict[str, UUID]
    #: (our number, person) of outbound dials never answered: their id is our dial's, not the
    #: call's, so they are matched by numbers and time.
    dials: dict[tuple[str, str], list[tuple[datetime, UUID]]]
    #: Answered and closed in the day: each must have a record at Plivo.
    answered: frozenset[UUID]
    complete: bool

    @classmethod
    async def read(cls, start: datetime, end: datetime) -> _DayCalls:
        wanted = await records.scan_calls(
            "recent", since=start - LONGEST_CALL - DIAL_TOLERANCE, cap=DAY_CAP
        )
        by_call_id: dict[str, UUID] = {}
        dials: dict[tuple[str, str], list[tuple[datetime, UUID]]] = {}
        answered: set[UUID] = set()
        for row in await _by_tenant(wanted):
            if row.carrier != "plivo" or row.created_at >= end + DIAL_TOLERANCE:
                continue
            if row.carrier_call_id:
                by_call_id[row.carrier_call_id] = row.id
            if row.direction == "outbound" and row.opened_at is None and row.carrier_call_id:
                facts = row.facts()
                if facts.ours and facts.person:
                    key = _pair(facts.ours, facts.person)
                    dials.setdefault(key, []).append((row.created_at, row.id))
            ended = row.ended_at
            if (
                row.settled_at is not None
                and row.answered_at is not None
                and ended is not None
                and start <= ended < end
            ):
                answered.add(row.id)
        return cls(by_call_id, dials, frozenset(answered), complete=len(wanted) < DAY_CAP)

    def match(self, record: plivo_calls.CallRecord, taken: set[str]) -> UUID | None:
        own = self.by_call_id.get(record.call_id)
        if own is not None:
            return own
        if record.direction != "outbound":
            return None
        at = record.initiated_at or record.ended_at
        if at is None:
            return None
        near = [
            (abs(created - at), call_id)
            for created, call_id in self.dials.get(_pair(record.from_number, record.to_number), ())
            if str(call_id) not in taken and abs(created - at) <= DIAL_TOLERANCE
        ]
        return min(near)[1] if near else None


_COUNTERS: Final = (
    "matched",
    "legs",
    "other_engine",
    "unrecorded",
    "unrecorded_answered",
    "foreign",
    "undated",
)


_RECORD_KINDS: Final[dict[Holder, str]] = {
    "other_engine": "other_engine",
    "ours": "unrecorded",
    "nobody": "foreign",
}


def _window(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time(0), IST)
    return start, start + timedelta(days=1)


async def reconcile_plivo_calls(ctx: dict[str, Any]) -> str:
    """Match yesterday's (IST) Plivo call records to our calls, continuing where the last run
    of the day stopped."""
    del ctx
    plivo = _plivo()
    if plivo is None:
        return "skipped"
    now_ist = datetime.now(IST)
    day = now_ist.date() - timedelta(days=1)
    key = _DAY_KEY.format(day=day.isoformat())
    matched_key = _DAY_MATCHED_KEY.format(day=day.isoformat())
    redis = get_redis()
    state = await cast("Awaitable[dict[str, str]]", redis.hgetall(key))
    if state.get("done"):
        return "done"
    seen_key = _DAY_SEEN_KEY.format(day=day.isoformat())
    start, end = _window(day)
    ours = await _DayCalls.read(start, end)
    taken = set(await cast("Awaitable[set[str]]", redis.smembers(matched_key)))
    numbers = _Numbers()
    budget = WalkBudget(SWEEP_BUDGET)
    accounts, unread = await plivo.every_account()
    offset = 0
    finished = True
    for account in accounts:
        # Our own account keeps the field names it always had; each sub-account its own.
        own = account.subaccount
        offset_field, done_field = (
            ("offset", "done:main") if own is None else (f"offset:{own}", f"done:{own}")
        )
        if state.get(done_field):
            continue
        offset = int(state.get(offset_field) or 0)
        done = False
        while not budget.spent():
            try:
                page, more = await plivo_calls.call_records(
                    account, ended_from=start, ended_before=end, offset=offset
                )
            except Exception as exc:
                if own is None:
                    raise
                unread += 1
                log.warning("plivo_subaccount_records_unread", extra={"error": type(exc).__name__})
                break
            ids = [record.call_id for record in page]
            already = (
                await cast("Awaitable[list[int]]", redis.smismember(seen_key, ids)) if ids else []
            )
            counts: Counter[str] = Counter()
            newly: list[str] = []
            for record, counted in zip(page, already, strict=True):
                if counted:
                    continue
                kind, call_id = await _classify(record, start, end, ours, taken, numbers)
                if kind is None:
                    continue
                counts[kind] += 1
                if kind == "unrecorded" and record.answered:
                    counts["unrecorded_answered"] += 1
                if call_id is not None:
                    taken.add(str(call_id))
                    newly.append(str(call_id))
            offset += len(page)
            async with redis.pipeline(transaction=True) as pipe:
                pipe.hset(key, offset_field, str(offset))
                for name, n in counts.items():
                    pipe.hincrby(key, name, n)
                if newly:
                    pipe.sadd(matched_key, *newly)
                if ids:
                    pipe.sadd(seen_key, *ids)
                if not more:
                    pipe.hset(key, done_field, "1")
                for held in (key, matched_key, seen_key):
                    pipe.expire(held, _DAY_TTL_S)
                await pipe.execute()
            if not more:
                done = True
                break
        if not done:
            finished = False
            if budget.spent():
                break
    if not finished or unread:
        if now_ist.hour >= max(RECONCILE_HOURS):
            why = f"the day's runs ended after {offset} record(s)"
            if unread:
                why = f"{unread} client sub-account(s) could not be read"
            _incomplete(day, why)
        return f"partial offset={offset}"
    stored = await cast("Awaitable[dict[str, str]]", redis.hgetall(key))
    totals = {name: int(n) for name, n in stored.items() if name in _COUNTERS}
    missing = len(ours.answered - {UUID(i) for i in taken})
    _report_day(day, totals, missing=missing, complete=ours.complete)
    await cast("Awaitable[int]", redis.hset(key, "done", "1"))
    records_read = await cast("Awaitable[int]", redis.scard(seen_key))
    return f"day={day} records={records_read} missing={missing} " + " ".join(
        f"{name}={totals.get(name, 0)}" for name in _COUNTERS
    )


async def _classify(
    record: plivo_calls.CallRecord,
    start: datetime,
    end: datetime,
    ours: _DayCalls,
    taken: set[str],
    numbers: _Numbers,
) -> tuple[str | None, UUID | None]:
    """(what the record is, our call it matched); (None, None) for one outside the day."""
    if record.ended_at is None:
        return "undated", None
    if not start <= record.ended_at < end:
        return None, None
    own = ours.match(record, taken)
    if own is not None:
        return "matched", own
    if record.parent_call_id:
        # A person rung for a caller: the caller's own call is matched in its own right.
        return "legs", None
    holder = await numbers.of_call(record.from_number, record.to_number)
    return _RECORD_KINDS[holder], None


def _incomplete(day: date, why: str) -> None:
    alert(
        "WORKER_DELIVERY",
        "plivo_reconcile_incomplete",
        detail=f"Plivo's call records for {day.isoformat()} were not all checked: {why}. Plivo "
        "keeps them for 90 days; run `reconcile_plivo_calls` again.",
        episode="records",
    )


def _report_day(day: date, totals: Mapping[str, int], *, missing: int, complete: bool) -> None:
    named = day.isoformat()
    if totals.get("undated"):
        _incomplete(day, f"{totals['undated']} record(s) stated no time zone")
    if not complete:
        _incomplete(day, f"more than {DAY_CAP} calls of ours were open that day")
        log.info("plivo_records_reconciled", extra={"day": named, **totals})
        return
    if totals.get("foreign"):
        alert(
            "CORE_LOGIC",
            "plivo_call_from_nowhere",
            detail=f"{totals['foreign']} call(s) on our Plivo account on {named} were on no "
            "number of ours and match no call of ours. Our system did not place them: check who "
            "holds the account's Auth ID and token, and change the token if in doubt.",
            episode="records",
        )
    if totals.get("unrecorded"):
        alert(
            "WORKER_DELIVERY",
            "plivo_call_unrecorded",
            detail=f"{totals['unrecorded']} call(s) on our numbers on {named} have no record of "
            f"ours ({totals.get('unrecorded_answered', 0)} answered and charged). Usually "
            "voice-runtime was unreachable when they came in.",
        )
    if missing:
        alert(
            "WORKER_DELIVERY",
            "plivo_call_record_missing",
            detail=f"{missing} answered call(s) of ours on {named} have no record at Plivo. The "
            "minutes were billed to the client from our records; compare with Plivo's invoice.",
        )
    log.info("plivo_records_reconciled", extra={"day": named, "missing": missing, **totals})


__all__ = [
    "DAY_CAP",
    "LIVE_SEEN_KEY",
    "LIVE_SWEEP_MINUTES",
    "LONGEST_CALL",
    "QUEUED_SWEEP_SECOND",
    "RECONCILE_HOURS",
    "RECONCILE_MINUTE",
    "reconcile_plivo_calls",
    "sweep_plivo_live_calls",
    "sweep_plivo_queued_calls",
]

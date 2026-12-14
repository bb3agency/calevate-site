"""Plivo's own lists of the calls on our account: the calls live now, the dials still queued, and
the record of every call that ended (`apps/workers/carrier_reconcile` compares them with ours).

Every request goes through `PlivoCarrier.request`, so the lists share the client, the credentials
and the error ladder of every other Plivo call. What leaves this module is ours (`LiveCall`,
`QueuedCall`, `CallRecord`); no Plivo field name reaches a caller (hard rule 2).

Vendor facts, all from plivo.com/docs/voice/api/calls.md, read 11 Dec 2026:

* "List All Live Calls" and "List All Queued Calls" (`GET /Call/?status=live|queued`) answer
  `{"calls": [<uuid>, ...]}`; the queued list says "Maximum 20 results per request". plivo-python
  (`live_calls.py`, `queued_calls.py` at a08c7870) pages both with `limit` <= 20 and `offset`.
* "Retrieve a Live Call" answers `direction`, `from`, `to`, `call_status`, `call_uuid`.
  "Retrieve a Queued Call" has no documented response: its fields are read defensively and any
  that are missing stay empty.
* "List All Calls" (`GET /Call/`) is the record of completed calls, `limit` <= 20 with `offset`,
  filtered by `end_time__gte` / `end_time__lt` ("YYYY-MM-DD HH:MM[:ss]"); "Only calls from the
  last 90 days can be retrieved", and one search spans at most 30 days. The zone of the filter
  is not stated, so `call_records` asks for a wider span than wanted and the caller keeps the
  records whose own `end_time` (which states its offset) falls inside.
* "List Live Calls (V2)" (`GET /v2/Account/{id}/Call/`) promises "additional metadata" and names
  none, so the v1 list is used until a real response shows what v2 adds.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal
from urllib.parse import quote

from calevate_shared.events import CallDirection

from apps.api.engine.carriers import PlivoCarrier
from apps.api.engine.pipecat import CARRIER_LIMIT_MAX_S
from apps.api.reliability.call_claims import plus

#: The most rows one list request returns ("Maximum 20 results per request").
PAGE: Final = 20
#: Where paging a live or queued list stops whatever it says: four times the account's default
#: 50 calls at once (`account-limits`), so a list that ignores `offset` cannot loop forever.
MOST_PAGES: Final = 10
#: The most pages of records read to find one dial: past them it is not ruled out.
MOST_RECORD_PAGES: Final = 50
#: How far Plivo's clock may be behind ours when its record says a dial of ours began.
CLOCKS_APART: Final = timedelta(seconds=30)
#: How much wider than the wanted span the record search asks, so that reading the filter in
#: UTC or in IST (5h30 apart) still returns every record whose `end_time` is inside it.
FILTER_MARGIN: Final = timedelta(hours=6)
#: The longest any call of ours can last at Plivo: the time limit each dial is given is capped
#: there.
LONGEST_CALL: Final = timedelta(seconds=CARRIER_LIMIT_MAX_S)

ListedStatus = Literal["live", "queued"]


@dataclass(frozen=True, slots=True)
class LiveCall:
    call_id: str
    direction: CallDirection | None
    #: E.164, or empty when the carrier did not say.
    from_number: str
    to_number: str


@dataclass(frozen=True, slots=True)
class QueuedCall:
    call_id: str
    #: The id our dial was given (`request_uuid`), when the queued call states one.
    request_id: str
    direction: CallDirection | None
    from_number: str
    to_number: str


@dataclass(frozen=True, slots=True)
class CallRecord:
    call_id: str
    #: The call this one is a leg of (a person rung by `<Dial>`); empty for a call of its own.
    parent_call_id: str
    direction: CallDirection | None
    from_number: str
    to_number: str
    initiated_at: datetime | None
    #: None when the record states no offset, so its instant is unknown.
    ended_at: datetime | None
    answered: bool


def _direction(value: object) -> CallDirection | None:
    word = str(value or "").lower()
    if word.startswith("inbound"):
        return "inbound"
    return "outbound" if word.startswith("outbound") else None


def _instant(value: object) -> datetime | None:
    """A record time with its offset ("2022-06-28 19:39:05+05:30"); one without is no instant."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else None


def _text(fields: Mapping[str, Any], *names: str) -> str:
    for name in names:
        value = fields.get(name)
        if value:
            return str(value)
    return ""


async def listed_call_ids(plivo: PlivoCarrier, status: ListedStatus) -> list[str]:
    """Every id Plivo lists as `status`, page by page, each once."""
    seen: dict[str, None] = {}
    for page in range(MOST_PAGES):
        answered = await plivo.request(
            "GET",
            "/Call/",
            route=f"/Call/?status={status}",
            params={"status": status, "limit": PAGE, "offset": page * PAGE},
            absent_is_success=True,
        )
        ids = [str(i) for i in (answered or {}).get("calls") or () if i]
        fresh = [i for i in ids if i not in seen]
        seen.update(dict.fromkeys(fresh))
        # A short page is the last; a page with nothing new means `offset` was not honoured.
        if len(ids) < PAGE or not fresh:
            break
    return list(seen)


async def live_call(plivo: PlivoCarrier, call_id: str) -> LiveCall | None:
    """One live call, or None once it is over."""
    fields = await _one(plivo, call_id, "live")
    if fields is None:
        return None
    return LiveCall(
        call_id=call_id,
        direction=_direction(fields.get("direction")),
        from_number=plus(fields.get("from")),
        to_number=plus(fields.get("to")),
    )


async def queued_call(plivo: PlivoCarrier, call_id: str) -> QueuedCall | None:
    """One queued call, or None once it has left the queue."""
    fields = await _one(plivo, call_id, "queued")
    if fields is None:
        return None
    return QueuedCall(
        call_id=call_id,
        request_id=_text(fields, "request_uuid"),
        direction=_direction(fields.get("direction") or fields.get("call_direction")),
        from_number=plus(_text(fields, "from", "from_number")),
        to_number=plus(_text(fields, "to", "to_number")),
    )


async def _one(plivo: PlivoCarrier, call_id: str, status: ListedStatus) -> Mapping[str, Any] | None:
    safe = quote(call_id, safe="")
    if not safe:
        raise ValueError("a call is read by its id")
    fields = await plivo.request(
        "GET",
        f"/Call/{safe}/",
        route=f"/Call/{{id}}/?status={status}",
        params={"status": status},
        absent_is_success=True,
    )
    return fields if isinstance(fields, Mapping) and fields.get("call_uuid") else None


class DialNotRuledOutError(Exception):
    """Plivo's lists do not prove it placed no such dial: one was cut short, or a call in it does
    not say enough to be told apart from ours."""


@dataclass(frozen=True, slots=True)
class FoundDial:
    call_id: str
    over: bool


async def find_dial(
    plivo: PlivoCarrier, *, ours: str, person: str, dialled_at: datetime, now: datetime
) -> FoundDial | None:
    """The call Plivo holds for a dial whose answer we lost, by its two numbers and when it began;
    None when it holds none, which proves nobody was rung. `plivo` is the account the dial went
    out on. Raises `DialNotRuledOutError` when the lists cannot say.

    Asked in the order a call moves, queued, live, over, so one that moves meanwhile is met in the
    next list. The account rings one person one call at a time (`compliance/pacing.hold_person`),
    so the two numbers name this dial. The record search is not narrowed by number: whether the
    filter wants a `+` is not stated, and a filter that matched nothing would read as proof."""
    wanted = (plus(ours), plus(person))
    for status in ("queued", "live"):
        ids = await listed_call_ids(plivo, status)
        if len(ids) >= PAGE * MOST_PAGES:
            raise DialNotRuledOutError
        for call_id in ids:
            listed = (
                await queued_call(plivo, call_id)
                if status == "queued"
                else await live_call(plivo, call_id)
            )
            if listed is None:
                continue
            if not listed.from_number or not listed.to_number:
                raise DialNotRuledOutError
            if (listed.from_number, listed.to_number) == wanted:
                return FoundDial(call_id, over=False)
    offset = 0
    for _page in range(MOST_RECORD_PAGES):
        rows, more = await call_records(
            plivo, ended_from=dialled_at, ended_before=now, offset=offset
        )
        for row in rows:
            if (row.from_number, row.to_number) != wanted:
                continue
            if row.initiated_at is None:
                raise DialNotRuledOutError
            if row.initiated_at >= dialled_at - CLOCKS_APART:
                return FoundDial(row.call_id, over=True)
        if not more:
            return None
        offset += len(rows)
    raise DialNotRuledOutError


def _filter_time(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")


async def call_records(
    plivo: PlivoCarrier, *, ended_from: datetime, ended_before: datetime, offset: int
) -> tuple[list[CallRecord], bool]:
    """One page of the records of calls that ended in about this span, from `offset`, and
    whether another page follows. The span is widened by `FILTER_MARGIN`; the caller keeps the
    records whose `ended_at` is inside the span it wants."""
    answered = await plivo.request(
        "GET",
        "/Call/",
        route="/Call/",
        params={
            "end_time__gte": _filter_time(ended_from - FILTER_MARGIN),
            "end_time__lt": _filter_time(ended_before + FILTER_MARGIN),
            "limit": PAGE,
            "offset": offset,
        },
        absent_is_success=True,
    )
    rows = [row for row in (answered or {}).get("objects") or () if isinstance(row, Mapping)]
    records = [_record(row) for row in rows if row.get("call_uuid")]
    meta = (answered or {}).get("meta") or {}
    total = meta.get("total_count") if isinstance(meta, Mapping) else None
    more = len(rows) >= PAGE and (not isinstance(total, int) or offset + len(rows) < total)
    return records, more


def _record(row: Mapping[str, Any]) -> CallRecord:
    duration = str(row.get("call_duration") or "").strip()
    return CallRecord(
        call_id=str(row["call_uuid"]),
        parent_call_id=_text(row, "parent_call_uuid"),
        direction=_direction(row.get("call_direction")),
        from_number=plus(row.get("from_number")),
        to_number=plus(row.get("to_number")),
        initiated_at=_instant(row.get("initiation_time")),
        ended_at=_instant(row.get("end_time")),
        answered=_instant(row.get("answer_time")) is not None
        or (duration.isdigit() and int(duration) > 0),
    )


__all__ = [
    "FILTER_MARGIN",
    "LONGEST_CALL",
    "MOST_PAGES",
    "PAGE",
    "CallRecord",
    "DialNotRuledOutError",
    "FoundDial",
    "LiveCall",
    "QueuedCall",
    "call_records",
    "find_dial",
    "listed_call_ids",
    "live_call",
    "queued_call",
]

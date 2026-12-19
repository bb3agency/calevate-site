"""Reads of our Plivo account that no call depends on: recordings Plivo holds, its published
India prices, and what kind of line a number is.

Each answer leaves this module as our own dataclass, never as Plivo's payload (hard rule 2).

* Recordings (https://www.plivo.com/docs/voice/api/recordings, read 11 Dec 2026). We never ask
  Plivo to record: our loop records into our own store. Plivo's recording URLs are public
  unless "HTTP Auth on recordings" is switched on in its Voice Settings, so any recording on the
  account is a copy of a caller's voice we did not mean to leave there. Nothing here returns a
  recording's URL or its numbers. The list takes a `subaccount` filter; whether the list without
  it includes the recordings of the account's sub-accounts is not stated, so each client's
  sub-account (D-1126) is listed with the filter too and a recording is taken once. A
  sub-account's recordings are read and deleted acting as it ("For recordings created via a
  subaccount, use the subaccount's Auth ID and Auth Token").
* Pricing (https://www.plivo.com/docs/account/api/pricing.md, read 19 Dec 2026). The documented
  answer carries no currency field and its only example is the United States, so the currency of
  an India account's answer is UNKNOWN until an operator confirms it (`plivo_units`). A figure
  read here is a check on what an operator attested and never reaches a cost (hard rule 7).
* Lookup (https://www.plivo.com/docs/lookup/overview, read 11 Dec 2026): `GET
  https://lookup.plivo.com/v1/Number/{e164}?type=carrier`, USD 0.004 a request, with
  `carrier.type` one of `fixed`, `mobile`, `voip`, `toll-free`, `unknown`. Whether it answers
  for +91 numbers on an India account is UNKNOWN.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from functools import cache
from typing import Any, Final, Literal, get_args
from urllib.parse import quote

import httpx

from apps.api.core.settings import get_settings
from apps.api.core.vendor_money import Currency, VendorAmount, stated_currency, vendor_amount
from apps.api.engine.carriers import PlivoCarrier, carrier
from apps.api.engine.plivo_subaccounts import PlivoSubaccounts
from apps.api.engine.plivo_units import confirmed_currency
from apps.api.engine.vendor_http import REQUEST_TIMEOUT_S, EngineRejectedError, vendor_request

#: Plivo answers at most 20 rows a page ("limit ... Max: 20").
PAGE: Final = 20
#: "add_time allows searching within a 30-day window. Exceeding 30 days returns a 400 error."
#: One day inside it, so a slow clock on either side cannot cross the edge.
RECORDING_WINDOW_DAYS: Final = 29
#: Pages one sweep reads. The alarm needs the total, which the first page states; the ids are
#: for the operator, and 200 of them is more than anyone deletes by hand.
MOST_PAGES: Final = 10

LineType = Literal["fixed", "mobile", "voip", "toll-free", "unknown"]
LINE_TYPES: Final[tuple[str, ...]] = get_args(LineType)


@dataclass(frozen=True, slots=True)
class CarrierRecording:
    """One recording Plivo holds, without its URL or numbers."""

    recording_id: str
    call_id: str | None
    added_at: datetime | None
    duration_s: int | None
    file_format: str | None
    kind: str | None
    #: The client sub-account holding it (D-1126); None for our main account.
    subaccount: str | None = None


@dataclass(frozen=True, slots=True)
class RecordingList:
    recordings: tuple[CarrierRecording, ...]
    #: Plivo's own count of every recording in the window, which may exceed the rows read.
    total: int


@dataclass(frozen=True, slots=True)
class PriceList:
    """Plivo's published India voice and number prices, as it states them."""

    inbound_per_min: VendorAmount | None
    outbound_per_min: VendorAmount | None
    number_month: VendorAmount | None
    #: The one currency of all three, and who said so: Plivo's answer, else an operator.
    currency: Currency | None
    currency_from: Literal["answer", "console"] | None


@dataclass(frozen=True, slots=True)
class LineLookup:
    line_type: LineType


def _plivo() -> PlivoCarrier:
    held = carrier("plivo")
    assert isinstance(held, PlivoCarrier)
    return held


def _instant(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else None


def _decimal(value: object) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        figure = Decimal(str(value).strip())
    except InvalidOperation:
        return None
    return figure if figure.is_finite() else None


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _recording(row: dict[str, Any], subaccount: str | None = None) -> CarrierRecording | None:
    recording_id = _text(row.get("recording_id"))
    if recording_id is None:
        return None
    ms = _decimal(row.get("recording_duration_ms"))
    return CarrierRecording(
        subaccount=subaccount,
        recording_id=recording_id,
        call_id=_text(row.get("call_uuid")),
        added_at=_instant(row.get("add_time")),
        duration_s=None if ms is None else int(ms / 1000),
        file_format=_text(row.get("recording_format")),
        kind=_text(row.get("recording_type")),
    )


async def _recordings_of(
    plivo: PlivoCarrier, since: datetime, subaccount: str | None
) -> tuple[list[CarrierRecording], int]:
    found: list[CarrierRecording] = []
    total = 0
    owner = {"subaccount": subaccount} if subaccount else {}
    for page in range(MOST_PAGES):
        answered = await plivo.request(
            "GET",
            "/Recording/",
            route="/Recording/",
            # "All timestamps must be in UTC."
            params={
                "add_time__gte": since.strftime("%Y-%m-%d %H:%M"),
                "limit": PAGE,
                "offset": page * PAGE,
                **owner,
            },
        )
        rows = [row for row in answered.get("objects") or () if isinstance(row, dict)]
        meta = answered.get("meta") if isinstance(answered.get("meta"), dict) else {}
        stated = meta.get("total_count")
        total = max(total, stated if isinstance(stated, int) else 0)
        found.extend(r for row in rows if (r := _recording(row, subaccount)) is not None)
        if len(rows) < PAGE:
            break
    return found, total


async def list_recordings(*, now: datetime, client: PlivoCarrier | None = None) -> RecordingList:
    """Every recording Plivo added in the last `RECORDING_WINDOW_DAYS` on our account and each
    client sub-account, up to `MOST_PAGES` each. `total` is the largest count any one list
    stated, or the recordings read when that is more."""
    plivo = client or _plivo()
    since = datetime.fromtimestamp(now.timestamp() - RECORDING_WINDOW_DAYS * 86400, UTC)
    found, total = await _recordings_of(plivo, since, None)
    by_id = {r.recording_id: r for r in found}
    for sub in await PlivoSubaccounts(plivo.request).every():
        more, stated = await _recordings_of(plivo, since, sub.auth_id)
        total = max(total, stated)
        by_id.update({r.recording_id: r for r in more})
    return RecordingList(recordings=tuple(by_id.values()), total=max(total, len(by_id)))


def _safe_id(recording_id: str) -> str:
    safe = quote(recording_id.strip(), safe="")
    if not safe:
        # An empty id would address the collection, not one recording.
        raise ValueError("a recording is named by its id")
    return safe


async def get_recording(
    recording_id: str, *, client: PlivoCarrier | None = None
) -> CarrierRecording | None:
    """One recording, on our account or a client's sub-account, or None when Plivo holds none by
    that id."""
    plivo = client or _plivo()
    path = f"/Recording/{_safe_id(recording_id)}/"
    answered = await plivo.request("GET", path, route="/Recording/{id}/", absent_is_success=True)
    if (found := _recording(answered)) is not None:
        return found
    for sub in await PlivoSubaccounts(plivo.request).every():
        acting = await plivo.acting_as(sub.auth_id)
        answered = await acting.request(
            "GET", path, route="/Recording/{id}/", absent_is_success=True
        )
        if (found := _recording(answered, sub.auth_id)) is not None:
            return found
    return None


async def delete_recording(
    recording_id: str, *, client: PlivoCarrier | None = None, subaccount: str | None = None
) -> bool:
    """Delete one recording for good, acting as the sub-account holding it if one does; False
    when Plivo already held none by that id."""
    plivo = client or _plivo()
    if subaccount is not None:
        plivo = await plivo.acting_as(subaccount)
    try:
        await plivo.request(
            "DELETE", f"/Recording/{_safe_id(recording_id)}/", route="/Recording/{id}/"
        )
    except EngineRejectedError as exc:
        if exc.object_absent:
            return False
        raise
    return True


def _at(block: object, *path: str) -> object:
    for name in path:
        if not isinstance(block, dict):
            return None
        block = block.get(name)
    return block


async def india_price_list(*, client: PlivoCarrier | None = None) -> PriceList:
    """Plivo's published local voice rates and local number rent for India."""
    answered = await (client or _plivo()).request(
        "GET",
        "/Pricing/",
        route="/Pricing/",
        params={"country_iso": "IN"},
        parse_float=Decimal,
    )
    voice = answered.get("voice")
    stated = stated_currency(answered.get("currency"))
    currency = stated or confirmed_currency("price_list")
    return PriceList(
        inbound_per_min=vendor_amount(_at(voice, "inbound", "local", "rate"), currency=currency),
        outbound_per_min=vendor_amount(_at(voice, "outbound", "local", "rate"), currency=currency),
        number_month=vendor_amount(
            _at(answered.get("phone_numbers"), "local", "rate"), currency=currency
        ),
        currency=currency,
        currency_from="answer" if stated else "console" if currency else None,
    )


class LookupRefusedError(Exception):
    """Lookup answered, and the answer says it will not serve this number or this account."""


class PlivoLookup:
    """The Lookup host, which is not under `/v1/Account/{auth_id}` like every other route."""

    _BASE: Final = "https://lookup.plivo.com"

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._given = client
        self._client: httpx.AsyncClient | None = client
        self._auth: tuple[str, str] | None = None

    def ready(self) -> bool:
        return _plivo().ready()

    def _http(self) -> httpx.AsyncClient:
        if self._given is not None:
            return self._given
        cfg = get_settings()
        auth = (cfg.plivo_auth_id or "", cfg.plivo_auth_token or "")
        if self._client is None or self._auth != auth:
            self._client = httpx.AsyncClient(
                base_url=self._BASE, auth=auth, timeout=REQUEST_TIMEOUT_S
            )
            self._auth = auth
        return self._client

    async def line_type(self, e164: str) -> LineLookup:
        """What kind of line `e164` is. Raises `LookupRefusedError` on a refusal or on an answer
        that names no line type; a timeout or a server error raises as the ladder raises it."""
        if not self.ready():
            raise LookupRefusedError("no Plivo keys saved")
        try:
            answered = await vendor_request(
                self._http(),
                "GET",
                f"/v1/Number/{quote(e164, safe='+')}",
                engine="pipecat",
                route="plivo:lookup/v1/Number/{number}",
                params={"type": "carrier"},
            )
        except EngineRejectedError as exc:
            raise LookupRefusedError(f"status {exc.vendor_status}") from exc
        stated = answered.get("carrier")
        kind = stated.get("type") if isinstance(stated, dict) else None
        if kind not in LINE_TYPES:
            raise LookupRefusedError("the answer named no line type")
        return LineLookup(line_type=kind)


@cache
def lookup() -> PlivoLookup:
    return PlivoLookup()


__all__ = [
    "LINE_TYPES",
    "MOST_PAGES",
    "PAGE",
    "RECORDING_WINDOW_DAYS",
    "CarrierRecording",
    "LineLookup",
    "LineType",
    "LookupRefusedError",
    "PlivoLookup",
    "PriceList",
    "RecordingList",
    "delete_recording",
    "get_recording",
    "india_price_list",
    "list_recordings",
    "lookup",
]

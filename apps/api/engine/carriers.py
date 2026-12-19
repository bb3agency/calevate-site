"""The phone carriers our own call loop dials and answers on: Plivo and Exotel (D-1097).

`ENGINE=pipecat` needs four things of a carrier: place a call whose audio goes to our loop,
send a ringing number's audio there too, end a call, and rent and route numbers. Each carrier
class here is those four and nothing else.

WHICH CARRIER. A number stays on the carrier that rents it, so everything done to a number we
hold, or to a call on one, goes to THAT carrier: its handle names it (`number_handle`), as an
engine's handle names the engine (`engine_for`). The console setting `carrier` only says where
NEW numbers are searched and bought, so changing it strands nothing.

VERIFIED-VENDOR-DOCS, read 2 Dec 2026, under `own-loop-findings/2026-12-02/`: Plivo
`plivo/voice_api_calls.md`, `plivo/numbers_*.md`, `plivo/account_api_application.md`;
Exotel `exotel/agentstream_connect-voice-ai.md`, `exotel/voice-v1_api-reference_*.md`,
`exotel/exophones_api-reference_*.md`.

WHO HANGS UP. Both carriers end a call when its audio stream closes: Plivo because
`keepCallAlive` holds the call for the stream and what follows it in the document is our own
address, which ends every call our loop said it was leaving (`reliability/held_callers`)
(`plivo/voice-agents_audio-streaming_xml_stream.md`, "Keep Call Alive"), Exotel because the
stream is the whole call. So the loop needs no carrier credential: it closes its socket.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Final, Literal, Protocol, get_args
from urllib.parse import quote

import httpx
from redis.exceptions import RedisError
from whyb_shared.engine import (
    E164,
    AvailableNumber,
    NumberSearch,
    NumberSpec,
    ProvisionedNumber,
)
from whyb_shared.engine_scope import ENGINE_SEPARATOR, named_handle
from whyb_shared.events import CallDirection, CallStatus
from whyb_shared.voice_session import CarrierName

from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.core.vendor_money import Currency, VendorAmount, stated_currency, vendor_amount
from apps.api.engine.carrier_refusals import (
    number_not_active,
    plivo_dial_refusal,
    plivo_papers_refusal,
)
from apps.api.engine.dial_pace import take_dial_slot
from apps.api.engine.number_papers import PLIVO_NUMBER_TYPE, application_not_accepted
from apps.api.engine.number_shapes import renting_carrier
from apps.api.engine.plivo_subaccounts import PlivoSubaccounts, subaccount_of
from apps.api.engine.plivo_units import DOCUMENTED, confirmed_currency, plivo_inr_per_usd
from apps.api.engine.vendor_http import (
    REQUEST_TIMEOUT_S,
    EngineRateLimitedError,
    EngineRejectedError,
    vendor_request,
)
from apps.api.reliability.call_claims import (
    callback_address,
    hand_over_address,
    hand_over_claim,
    placed_claim,
    plus,
    stream_address,
    waiting_transfer_key,
)
from apps.api.reliability.engine_intake_keys import sign_call_claim
from apps.api.reliability.loop_reading import kept_reading, place_for

log = get_logger(__name__)

#: How long a transfer left for the phone company to collect is kept. It asks as soon as our
#: stream has closed.
TRANSFER_WAITS_S: Final = 60


@dataclass(frozen=True, slots=True)
class CarrierCharge:
    """What the phone company says it charged for one call, as it states it.

    A vendor fact kept beside our own attested cost, never in place of it: nothing here reaches
    `unit_cost_paid` (hard rule 7). The call's amount is in the currency an operator confirmed, or
    none (`plivo_units`); its streams' is documented, so the two are never added as stated."""

    amount: VendorAmount
    #: Plivo's per-minute rate for the destination, where the record states one.
    rate: VendorAmount | None = None
    #: The seconds Plivo billed, after its own billing step.
    billed_s: int | None = None
    #: `callback` is the hangup notice; `record` is the call record alone; `whole` is the record
    #: and the call's streams, read together after the call.
    source: Literal["callback", "record", "whole"] = "callback"
    #: What the call's audio streams were billed, summed: Plivo bills each stream apart from the
    #: call ("List All Audio Streams", `billed_amount` "Cost in USD",
    #: https://www.plivo.com/docs/voice-agents/audio-streaming/api/audio-streams.md, read
    #: 11 Dec 2026). None until they were read.
    streams: VendorAmount | None = None


@dataclass(frozen=True, slots=True)
class CarrierEvent:
    """What a carrier said about one call, in our words."""

    carrier: CarrierName
    carrier_call_id: str
    status: CallStatus
    terminal: bool
    direction: CallDirection | None = None
    from_number: str = ""
    to_number: str = ""
    #: Set only where the carrier states the zone: a bare clock time is nobody's instant.
    answered_at: datetime | None = None
    ended_at: datetime | None = None
    duration_s: int | None = None
    cause: str = ""
    #: What became of the person a caller was put through to, where the call's own account has it.
    person_status: str = ""
    person_s: int | None = None
    #: What the phone company charged, where it said.
    charged: CarrierCharge | None = None


def _instant(value: object) -> datetime | None:
    """Plivo's call record states its offset ("2022-10-12 21:57:47+05:30"); its callbacks and
    every Exotel time state none, so those are not read as instants."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else None


def _seconds(value: object) -> int | None:
    text = str(value).strip() if value is not None else ""
    return int(text) if text.isdigit() else None


def _rent_usd(row: Mapping[str, Any]) -> Decimal | None:
    """A number's monthly rent as Plivo states it; None when the row states none. Its unit is
    `rent_currency`'s to say, beside it: the field is named for what Plivo documents. Shown to
    operators and never metered: the cost of a number is the rent an operator attests."""
    rent = vendor_amount(row.get("monthly_rental_rate"), currency=rent_currency("pipecat"))
    return None if rent is None else rent.figure


def rent_currency(engine: str | None) -> Currency | None:
    """What the rents of the account behind `engine` are in; None while nobody has confirmed it.
    Plivo documents dollars ("Monthly rental fee in USD", `numbers/phone-numbers.md`) and says an
    India account pays in rupees, so its figure is in what an operator confirmed. Every other
    account we rent through states dollars."""
    return confirmed_currency("rent") if engine == "pipecat" else "USD"


def rent_in_rupees(engine: str | None, rent: Decimal | None) -> Decimal | None:
    """The rupees Plivo's own console shows for a rent its API states, for operators; None while
    its unit or Plivo's rate is not confirmed, and for an account that bills us in dollars."""
    if engine != "pipecat" or rent is None:
        return None
    rupees = VendorAmount(rent, rent_currency(engine)).in_rupees(plivo_inr_per_usd())
    return None if rupees is None else rupees.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _plivo_charge(
    amount: VendorAmount | None,
    rate: VendorAmount | None,
    billed: object,
    source: Literal["callback", "record"],
) -> CarrierCharge | None:
    if amount is None:
        return None
    return CarrierCharge(amount=amount, rate=rate, billed_s=_seconds(billed), source=source)


def _digits(e164: str) -> str:
    return "".join(ch for ch in e164 if ch.isdigit())


#: `CallStatus` on a Plivo callback (`plivo/voice_api_calls.md`), and Exotel's `Status`
#: (`exotel/agentstream_connect-voice-ai.md`).
_STATUSES: Final[dict[str, CallStatus]] = {
    "queued": "queued",
    "ringing": "ringing",
    "in-progress": "in_progress",
    "answered": "in_progress",
    "completed": "completed",
    "busy": "busy",
    "no-answer": "no_answer",
    "timeout": "no_answer",
    "cancel": "failed",
    "canceled": "failed",
    "failed": "failed",
}
_OVER: Final = frozenset({"completed", "busy", "no_answer", "failed", "voicemail"})


#: What Plivo's `HangupCauseName` says about a call nobody talked on
#: (`plivo/voice_troubleshooting_hangup-causes.md`). Any other cause leaves the status as is.
_PLIVO_CAUSES: Final[dict[str, CallStatus]] = {
    "busy line": "busy",
    "busy everywhere": "busy",
    "rejected": "busy",
    "declined": "busy",
    "no answer": "no_answer",
    "ring timeout reached": "no_answer",
    "destination out of service": "no_answer",
    # Never rang anybody, for a reason of ours or of the number: not a person who did not pick
    # up, so not one to ring again later as if they had (the same page).
    "canceled (out of credits)": "failed",
    "canceled (simultaneous dial limit reached)": "failed",
    "concurrency limit breached": "failed",
    "invalid destination address": "failed",
    "unallocated number": "failed",
    "user does not exist anywhere": "failed",
    "destination country barred": "failed",
    "destination number barred": "failed",
    "destination prefix barred": "failed",
    "violates media anchoring": "failed",
    "unknown caller id": "failed",
    "dno caller id": "failed",
    "network error": "failed",
    "internal error": "failed",
    "routing error": "failed",
    "error reaching answer url": "failed",
    "invalid answer xml": "failed",
    # The raw telephony `HangupCause` a callback also carries, read when it names nothing else
    # (https://www.plivo.com/docs/voice/xml/overview.md, "Hangup cause values", read 18 Dec 2026).
    "user_busy": "busy",
    "call_rejected": "busy",
    "no_answer": "no_answer",
    "unallocated_number": "failed",
    "network_out_of_order": "failed",
}


#: Causes of a call dropped before it rang because every line the account may hold was in use:
#: 1020 "Canceled (Simultaneous dial limit reached)" and 5030 "Concurrency Limit Breached", the
#: second sent for a queued dial that met the limit when its turn came (VERIFIED-VENDOR-DOCS,
#: read 11 Dec 2026: `https://www.plivo.com/docs/voice/troubleshooting/hangup-causes.md`,
#: `voice/concepts/account-limits.md`). Our capacity, never the person's: a campaign dials them
#: again as soon as a line frees, with the attempt given back (`lines_full`).
_PLIVO_LINES_FULL_CAUSES: Final = frozenset(
    {"canceled (simultaneous dial limit reached)", "concurrency limit breached"}
)
#: Causes of a dial Plivo took and then never placed because of our account there: no balance,
#: India switched off for it, or a caller ID it will not present (1010, 2030, 3030, 3140 on the
#: same hang-up causes page). Every dial meets the same refusal until an operator acts, so none
#: spends a campaign person's attempt. A cause about the number rung stays out: handed back, that
#: person would be dialled for ever.
_PLIVO_ACCOUNT_CAUSES: Final = frozenset(
    {
        "canceled (out of credits)",
        "destination country barred",
        "unknown caller id",
        "dno caller id",
    }
)
#: `HangupCauseCode` of every cause named above, read when the name is not sent (the same page).
_PLIVO_CAUSE_CODES: Final[dict[str, str]] = {
    "1010": "Canceled (Out Of Credits)",
    "1020": "Canceled (Simultaneous dial limit reached)",
    "2000": "Invalid Destination Address",
    "2010": "Destination Out Of Service",
    "2030": "Destination Country Barred",
    "2040": "Destination Number Barred",
    "2050": "Destination Prefix Barred",
    "2070": "Violates Media Anchoring",
    "3000": "No Answer",
    "3010": "Busy Line",
    "3020": "Rejected",
    "3030": "Unknown Caller ID",
    "3050": "Unallocated number",
    "3100": "Busy everywhere",
    "3110": "Declined",
    "3120": "User does not exist anywhere",
    "3140": "DNO Caller ID",
    "5000": "Network Error",
    "5010": "Internal Error",
    "5020": "Routing Error",
    "5030": "Concurrency Limit Breached",
    "6010": "Ring Timeout Reached",
    "7011": "Error Reaching Answer URL",
    "8011": "Invalid Answer XML",
}


def _plivo_cause(name: object, code: object, raw: object = None) -> str:
    """Plivo's own cause name, else the name its code stands for, else the raw telephony cause.
    The raw one comes last: a callback may carry it beside the code, and read first it would
    hide what the code says (a 5030 is lines full whatever telephony cause came with it)."""
    return str(
        name or _PLIVO_CAUSE_CODES.get(str(code if code is not None else "").strip()) or raw or ""
    )


def lines_were_full(carrier: CarrierName | str | None, cause: str | None) -> bool:
    """Did the carrier drop this call before it rang because the account's lines were full?"""
    return carrier == "plivo" and (cause or "").strip().lower() in _PLIVO_LINES_FULL_CAUSES


def refused_for_our_account(carrier: CarrierName | str | None, cause: str | None) -> bool:
    """Did the carrier take this dial and then not place it, because of our account there?"""
    return carrier == "plivo" and (cause or "").strip().lower() in _PLIVO_ACCOUNT_CAUSES


def _plivo_unanswered(cause: str, stated: CallStatus) -> CallStatus:
    """Plivo ends every call as `completed`, the unanswered ones too, and says what happened
    in the cause."""
    named = _PLIVO_CAUSES.get(cause.strip().lower())
    if named is not None:
        return named
    return "no_answer" if stated == "completed" else stated


def _direction(value: object) -> CallDirection | None:
    word = str(value or "").lower()
    if word.startswith("inbound"):
        return "inbound"
    return "outbound" if word.startswith("outbound") else None


def read_event(carrier: CarrierName, fields: Mapping[str, Any]) -> CarrierEvent | None:
    """One status callback; None when it names no call or no status we know."""
    person: tuple[str, int | None] = ("", None)
    if carrier == "plivo":
        call_id = str(fields.get("CallUUID") or fields.get("RequestUUID") or "")
        status = _STATUSES.get(str(fields.get("CallStatus") or "").lower())
        duration = _seconds(fields.get("Duration")) or _seconds(fields.get("BillDuration"))
        cause = _plivo_cause(
            fields.get("HangupCauseName"), fields.get("HangupCauseCode"), fields.get("HangupCause")
        )
        if status in _OVER and not duration and not fields.get("AnswerTime"):
            status = _plivo_unanswered(cause, status)
        ended = None
        # "Completed Call Parameters" (https://www.plivo.com/docs/voice/xml/overview.md, read
        # 19 Dec 2026): `BillDuration` seconds and `TotalCost`, currency not stated.
        charged = _plivo_charge(
            vendor_amount(fields.get("TotalCost"), currency=confirmed_currency("charge")),
            None,
            fields.get("BillDuration"),
            "callback",
        )
    else:
        call_id = str(fields.get("CallSid") or "")
        status = _STATUSES.get(str(fields.get("Status") or fields.get("CallStatus") or "").lower())
        duration, person = _exotel_duration(fields), _exotel_person(fields)
        cause, ended, charged = "", None, None
    if not call_id or status is None:
        return None
    return CarrierEvent(
        carrier=carrier,
        carrier_call_id=call_id,
        status=status,
        terminal=status in _OVER,
        direction=_direction(fields.get("Direction")),
        from_number=plus(fields.get("From") or fields.get("CallFrom")),
        to_number=plus(fields.get("To") or fields.get("CallTo")),
        ended_at=ended,
        duration_s=duration,
        cause=cause[:64],
        person_status=person[0],
        person_s=person[1],
        charged=charged,
    )


def _exotel_legs(fields: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    legs = fields.get("Legs")
    return [
        leg.get("Leg", leg)
        for leg in (legs if isinstance(legs, list) else ())
        if isinstance(leg, dict)
    ]


def _exotel_person(fields: Mapping[str, Any]) -> tuple[str, int | None]:
    """What became of the person a caller was put through to: the call's second leg."""
    legs = _exotel_legs(fields)
    if len(legs) < 2:
        return "", None
    return str(legs[1].get("Status") or "").lower(), _seconds(legs[1].get("OnCallDuration"))


def _exotel_duration(fields: Mapping[str, Any]) -> int | None:
    """The answered seconds of the caller's leg. `ConversationDuration` is the time BOTH parties
    were connected (`exotel/voice-v1_api-reference_status-callback.md`): nothing on some calls
    into a stream, and only the person's part of a call that was put through."""
    legs = _exotel_legs(fields)
    if len(legs) > 1 and (own := _seconds(legs[0].get("OnCallDuration"))):
        return own
    talked = _seconds(fields.get("ConversationDuration"))
    for leg in legs:
        talked = talked or _seconds(leg.get("OnCallDuration"))
    return talked or _seconds(fields.get("Duration")) or _seconds(fields.get("DialCallDuration"))


class Carrier(Protocol):
    name: CarrierName
    #: How many times one caller can be put through, whatever the console allows.
    most_transfers: int
    #: The caller is moved by our loop closing its stream, and not by a request.
    moves_on_close: bool
    #: A caller whose stream broke can be given another.
    returns_callers: bool

    @property
    def hands_over(self) -> bool:
        """A live caller can be put through to a person's phone."""
        ...

    def ready(self) -> bool: ...

    async def dial(
        self, *, to: E164, caller_id: E164, ref: str, time_limit_s: int, movable: bool
    ) -> str:
        """`movable`: this caller may be put through to a person, so the call must be placed in a
        way that allows it."""
        ...

    async def hang_up(self, carrier_call_id: str) -> bool: ...

    async def hand_over(
        self, carrier_call_id: str, *, ref: str, to: E164, caller_id: E164, number: int
    ) -> None: ...

    async def left_our_stream(self, carrier_call_id: str) -> bool:
        """Is this call live and off our loop's stream? Asked when a transfer had no answer."""
        ...

    async def call(self, carrier_call_id: str) -> CarrierEvent | None:
        """The carrier's own record of a call, live or over; None when it holds none."""
        ...

    async def ping(self) -> None:
        """Raises unless the carrier answers our account."""
        ...

    async def search(self, query: NumberSearch) -> Sequence[AvailableNumber]: ...

    async def buy(self, spec: NumberSpec) -> ProvisionedNumber: ...

    async def release(self, e164: E164, ref: str) -> None: ...

    async def numbers(self) -> Sequence[ProvisionedNumber]: ...

    async def answer_here(self, e164: E164, ref: str, *, on: bool) -> None: ...


def _not_ready(name: str, *keys: str) -> ProblemError:
    return ProblemError(
        kind="dependency",
        code="carrier_not_configured",
        title="The phone line is not connected",
        detail=f"Our {name} account is not set up here: {', '.join(keys)} missing.",
        remediation=f"Add the {name} details to the account keys, then try again.",
    )


def _unusable(what: str) -> ProblemError:
    return ProblemError(
        kind="dependency",
        code="engine_bad_response",
        title="The phone company returned an unusable answer",
        detail=what,
        failure_stage="CORE_LOGIC",
    )


class _Http:
    def __init__(self, client: httpx.AsyncClient | None) -> None:
        self._given = client
        self._client: httpx.AsyncClient | None = client
        self._auth: tuple[str, str] | None = None

    def for_auth(self, base: str, auth: tuple[str, str]) -> httpx.AsyncClient:
        if self._given is not None:
            return self._given
        if self._client is None or self._auth != auth:
            # A key saved in the console reaches the next call without a restart.
            self._client = httpx.AsyncClient(base_url=base, auth=auth, timeout=REQUEST_TIMEOUT_S)
            self._auth = auth
        return self._client


@dataclass(frozen=True, slots=True)
class CarrierAccount:
    """Our Plivo account as its "Get account details" answer states it
    (https://www.plivo.com/docs/account/api/account.md, read 19 Dec 2026).

    `cash_credits` is documented as "Account credits in USD", while India accounts pay in INR
    only (`faq/billing-and-invoices/payments`), so its currency is the answer's own, else the one
    an operator confirmed (`plivo_units`). The documented answer names neither a currency nor a
    data region; each is read only if the answer carries a field of that name."""

    balance: VendorAmount | None
    #: Only where the answer itself named one.
    currency: Currency | None
    #: `standard` for paid accounts, `developer` for a free trial.
    account_type: str | None
    #: `prepaid` or `postpaid`.
    billing_mode: str | None
    auto_recharge: bool | None
    region: str | None


def _word(value: object) -> str | None:
    text = str(value).strip() if isinstance(value, str | int) else ""
    return text[:32] or None


def read_account(body: Mapping[str, Any]) -> CarrierAccount:
    recharge = body.get("auto_recharge")
    stated = stated_currency(body.get("currency"))
    return CarrierAccount(
        balance=vendor_amount(
            body.get("cash_credits"), currency=stated or confirmed_currency("balance")
        ),
        currency=stated,
        account_type=_word(body.get("account_type")),
        billing_mode=_word(body.get("billing_mode")),
        auto_recharge=recharge if isinstance(recharge, bool) else None,
        region=_word(body.get("data_region") or body.get("region")),
    )


def account_note(body: Mapping[str, Any]) -> str:
    """What an operator should see about the account a Plivo token opens, before renting numbers
    on it: Indian numbers exist only on an India data region account, chosen when it was made."""
    held = read_account(body)
    said = [
        f"Account type: {held.account_type or 'not stated'}"
        + (" (a free trial)" if held.account_type == "developer" else "")
        + f", billing {held.billing_mode or 'not stated'}."
    ]
    if held.balance is not None:
        rupees = held.balance.in_rupees(plivo_inr_per_usd())
        said.append(
            f"Balance {held.balance.figure} credits"
            + (
                " (unit not confirmed: compare it with Plivo's console, then record what it is in)."
                if rupees is None
                else f", {rupees.normalize():f} rupees."
            )
        )
    said.append(
        f"Data region: {held.region}."
        if held.region
        else "Data region: UNKNOWN. Plivo's answer does not state it, so check that the "
        "organisation is in the India region in Plivo's console before renting numbers."
    )
    return " ".join(said)


def _plivo() -> PlivoCarrier:
    """The Plivo carrier calls go through (a test installs its own)."""
    held = carrier("plivo")
    return held if isinstance(held, PlivoCarrier) else PlivoCarrier()


async def read_plivo_account() -> CarrierAccount:
    return await _plivo().account()


async def read_plivo_charge(
    carrier_call_id: str, *, subaccount: str | None = None
) -> CarrierCharge | None:
    """Plivo's charge for a call, read as the client sub-account it was on when one is named."""
    plivo = _plivo()
    if subaccount is not None:
        plivo = await plivo.acting_as(subaccount)
    return await plivo.charge(carrier_call_id)


async def line_of_number(line: Carrier, ours: str | None, *, strict: bool = False) -> Carrier:
    """The account that holds `ours`, for placing, moving, ending or reading a call on it. A
    client's number is in its own sub-account (D-1126), and acting as that sub-account is the
    documented way to use it: Plivo documents no main-account control of a sub-account's calls
    nor a sub-account's number as the main account's caller ID. Every other line, and a number
    on our main account (the trial shared number), is returned as it is.

    `strict` (a dial) raises when the account cannot be read, so nobody is rung from an account
    that may not hold the number. Otherwise our own account is asked and the miss is logged: a
    call already ringing must still be ended or settled when its number has since gone."""
    if not isinstance(line, PlivoCarrier) or line.subaccount is not None or not ours:
        return line
    try:
        _application, owner = await line.number_record(ours)
        return await line.acting_as(owner) if owner else line
    except ProblemError as exc:
        if strict:
            raise
        log.warning("carrier_number_account_unread", extra={"code": exc.code})
        return line


def _not_usable_yet(answered: Mapping[str, Any]) -> bool:
    """Does Plivo's answer to a purchase say the number is anything but `Success`? An answer
    naming no status is the documented 201, which is success."""
    return any(
        str(row.get("status") or "success").lower() != "success"
        for row in answered.get("numbers") or ()
        if isinstance(row, dict)
    )


class PlivoCarrier:
    name: CarrierName = "plivo"
    hands_over = True
    most_transfers = 3
    moves_on_close = False
    returns_callers = True

    _BASE: Final = "https://api.plivo.com"
    #: The one voice application our numbers point at; made on first use, found by name.
    #: It keeps the earlier product name, so the one our numbers point at is found (D-1127).
    _APPLICATION: Final = "calevate-calls"

    #: The client sub-account this instance acts as (`acting_as`); None for our main account.
    subaccount: str | None = None

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client
        self._http = _Http(client)

    def ready(self) -> bool:
        cfg = get_settings()
        return bool(cfg.plivo_auth_id and cfg.plivo_auth_token)

    async def acting_as(self, subaccount: str) -> PlivoCarrier:
        """Our account acting as one client's sub-account (D-1126), for what Plivo documents no
        `subaccount` filter for: the calls on it (`voice/api/calls`, read 11 Dec 2026, names
        none). Calls on a sub-account's numbers are that sub-account's; whether the main
        account's lists include them is not stated, so both are read and a call is taken once.
        The sub-account's token is read from the main account here and held by the returned
        object alone, for one sweep: never stored or logged."""
        row = await self.request(
            "GET",
            f"/Subaccount/{quote(subaccount, safe='')}/",
            route="/Subaccount/{id}/",
        )
        token = row.get("auth_token")
        if not isinstance(token, str) or not token:
            raise _unusable("The phone company named no token for a client's sub-account.")
        return _SubaccountScope(self._client, subaccount, token)

    async def every_account(self) -> tuple[list[PlivoCarrier], int]:
        """Our main account, then each client sub-account that is switched on, and how many
        sub-accounts could not be acted as (each is logged; the caller reports the count, so
        one broken sub-account neither blinds a sweep nor passes unseen)."""
        accounts: list[PlivoCarrier] = [self]
        unread = 0
        for found in await PlivoSubaccounts(self.request).every():
            if not found.enabled:
                continue
            try:
                accounts.append(await self.acting_as(found.auth_id))
            except ProblemError as exc:
                unread += 1
                log.warning("plivo_subaccount_unreadable", extra={"code": exc.code})
        return accounts, unread

    async def request(self, method: str, path: str, *, route: str, **kwargs: Any) -> Any:
        cfg = get_settings()
        if not cfg.plivo_auth_id or not cfg.plivo_auth_token:
            raise _not_ready("Plivo", "PLIVO_AUTH_ID", "PLIVO_AUTH_TOKEN")
        return await vendor_request(
            self._http.for_auth(self._BASE, (cfg.plivo_auth_id, cfg.plivo_auth_token)),
            method,
            f"/v1/Account/{cfg.plivo_auth_id}{path}",
            engine="pipecat",
            route=f"plivo:{route}",
            **kwargs,
        )

    async def dial(
        self, *, to: E164, caller_id: E164, ref: str, time_limit_s: int, movable: bool
    ) -> str:
        settings = get_settings()
        base = settings.webhook_base_url
        await take_dial_slot(self.name, settings.plivo_calls_per_second)
        answered = await self.request(
            "POST",
            "/Call/",
            route="/Call/",
            refusal=plivo_dial_refusal,
            json={
                "from": _digits(caller_id),
                "to": _digits(to),
                "answer_url": callback_address(base, "plivo", "answer", ref=ref),
                "answer_method": "POST",
                "hangup_url": callback_address(base, "plivo", "hangup", ref=ref),
                "hangup_method": "POST",
                # Asked when `answer_url` fails after 3 retries or 60 s (`voice/api/calls.md`, read
                # 11 Dec 2026), so a person who picked up is not left in silence.
                "fallback_url": callback_address(base, "plivo", "answer-fallback", ref=ref),
                "fallback_method": "POST",
                "ring_timeout": get_settings().own_loop_ring_seconds,
                "time_limit": time_limit_s,
            },
        )
        call_id = answered.get("request_uuid")
        if isinstance(call_id, list):
            call_id = call_id[0] if call_id else None
        if not isinstance(call_id, str) or not call_id:
            raise _unusable("The phone company accepted a call without naming it.")
        return call_id

    async def hang_up(self, carrier_call_id: str) -> bool:
        """End a call that is ringing or live; False when it was already over. A dial still
        queued is cancelled through its request (`voice_api_calls.md`, "Cancel a Request")."""
        safe = quote(carrier_call_id, safe="")
        if not safe:
            # "If call_uuid is not specified, all ongoing calls in the account will be
            # disconnected" (`plivo/voice_api_calls.md`, "Hang Up a Call").
            raise ValueError("a call is hung up by its id")
        for path in (f"/Call/{safe}/", f"/Request/{safe}/"):
            try:
                await self.request("DELETE", path, route=path.replace(safe, "{id}"))
            except EngineRejectedError as exc:
                if not exc.object_absent:
                    raise
            else:
                return True
        return False

    async def hand_over(
        self, carrier_call_id: str, *, ref: str, to: E164, caller_id: E164, number: int
    ) -> None:
        """Move the caller's leg to a document that dials the person."""
        address = hand_over_address(
            get_settings().webhook_base_url,
            "plivo",
            ref=ref,
            to=to,
            caller_id=caller_id,
            number=number,
        )
        safe = quote(carrier_call_id, safe="")
        await self.request(
            "POST",
            f"/Call/{safe}/",
            route="/Call/{id}/",
            json={"legs": "aleg", "aleg_url": address, "aleg_method": "POST"},
        )
        await self.stop_streams(safe)

    async def stop_streams(self, safe_call_id: str) -> None:
        """Close the call's stream once the caller has been moved. The order is Plivo's: "trigger
        the transfer first, then send" the stream DELETE, because "stopping the stream first lets
        the leg continue to the end of the XML document it is already running", which here is our
        own `<Redirect>` that ends the call (plivo.com/docs/voice/use-cases/transfer-to-human-agent/
        did-forward, read 11 Dec 2026). Without it the stream, billed apart from the call, could
        stay open beside the person's conversation. The caller is already moved, so a stop that
        fails is logged and not the hand-over's failure."""
        try:
            await self.request(
                "DELETE",
                f"/Call/{safe_call_id}/Stream/",
                route="/Call/{id}/Stream/",
                absent_is_success=True,
            )
        except ProblemError as exc:
            log.warning("carrier_stream_not_stopped", extra={"code": exc.code})

    async def left_our_stream(self, carrier_call_id: str) -> bool:
        """ "List All Audio Streams" (`plivo/voice-agents_audio-streaming_api_audio-streams.md`): a
        stream that is over has an `end_time`. One still running, or a list that says nothing, is a
        caller we still have. A caller who hung up has left it too, so the call must be live."""
        safe = quote(carrier_call_id, safe="")
        listed = await self.request(
            "GET",
            f"/Call/{safe}/Stream/",
            route="/Call/{id}/Stream/",
            absent_is_success=True,
        )
        streams = [row for row in listed.get("objects") or () if isinstance(row, dict)]
        if not streams or any(not row.get("end_time") for row in streams):
            return False
        stated = await self.call(carrier_call_id)
        return stated is not None and not stated.terminal

    async def stream_charges(self, carrier_call_id: str) -> VendorAmount | None:
        """The summed `billed_amount` of a call's audio streams; None when no stream states one.
        A call of ours has one stream, and one more per caller taken back, far under a page."""
        safe = quote(carrier_call_id, safe="")
        listed = await self.request(
            "GET",
            f"/Call/{safe}/Stream/",
            route="/Call/{id}/Stream/",
            params={"limit": 20},
            absent_is_success=True,
        )
        billed = [
            found.figure
            for row in listed.get("objects") or ()
            if isinstance(row, dict)
            and (found := vendor_amount(row.get("billed_amount"), currency=DOCUMENTED)) is not None
        ]
        return VendorAmount(sum(billed, Decimal(0)), DOCUMENTED) if billed else None

    async def charge(self, carrier_call_id: str) -> CarrierCharge | None:
        """Plivo's charge for a call that is over: its record's amount and its streams'. None
        while the record states no amount."""
        stated = await self.call(carrier_call_id)
        if stated is None or stated.charged is None:
            return None
        streams = await self.stream_charges(carrier_call_id)
        return CarrierCharge(
            amount=stated.charged.amount,
            rate=stated.charged.rate,
            billed_s=stated.charged.billed_s,
            source="whole",
            streams=streams,
        )

    async def call(self, carrier_call_id: str) -> CarrierEvent | None:
        """The call record of one that is over, else the live call ("Retrieve a Call" and
        "Retrieve a Live Call", `plivo/voice_api_calls.md`)."""
        safe = quote(carrier_call_id, safe="")
        record = await self.request(
            "GET", f"/Call/{safe}/", route="/Call/{id}/", absent_is_success=True
        )
        if record.get("call_uuid"):
            duration = _seconds(record.get("call_duration"))
            cause = _plivo_cause(record.get("hangup_cause_name"), record.get("hangup_cause_code"))
            answered = _instant(record.get("answer_time")) is not None or bool(duration)
            status: CallStatus = "completed" if answered else _plivo_unanswered(cause, "completed")
            return CarrierEvent(
                carrier="plivo",
                carrier_call_id=carrier_call_id,
                status=status,
                terminal=True,
                direction=_direction(record.get("call_direction")),
                from_number=plus(record.get("from_number")),
                to_number=plus(record.get("to_number")),
                answered_at=_instant(record.get("answer_time")),
                ended_at=_instant(record.get("end_time")),
                duration_s=duration,
                cause=cause[:64],
                # The Call object (https://www.plivo.com/docs/voice/api/calls.md, read 19 Dec
                # 2026): `total_amount` "charged for the call" and `total_rate` per minute, no
                # currency named; `billed_duration` after the billing step.
                charged=_plivo_charge(
                    vendor_amount(
                        record.get("total_amount"), currency=confirmed_currency("charge")
                    ),
                    vendor_amount(record.get("total_rate"), currency=confirmed_currency("charge")),
                    record.get("billed_duration") or record.get("bill_duration"),
                    "record",
                ),
            )
        live = await self.request(
            "GET",
            f"/Call/{safe}/",
            route="/Call/{id}/?status=live",
            params={"status": "live"},
            absent_is_success=True,
        )
        if not live.get("call_uuid"):
            return None
        return CarrierEvent(
            carrier="plivo",
            carrier_call_id=carrier_call_id,
            status=_STATUSES.get(str(live.get("call_status") or "").lower(), "in_progress"),
            terminal=False,
            direction=_direction(live.get("direction")),
            from_number=plus(live.get("from")),
            to_number=plus(live.get("to")),
        )

    async def ping(self) -> None:
        await self.request("GET", "/", route="/")

    async def account(self) -> CarrierAccount:
        """Our account as Plivo states it ("Get account details", `GET /v1/Account/{auth_id}/`)."""
        return read_account(await self.request("GET", "/", route="/"))

    async def search(self, query: NumberSearch) -> Sequence[AvailableNumber]:
        """Numbers for sale, a page at a time up to `query.most`: "limit: Results per page.
        Maximum 20", `offset`, and `pattern` as a prefix after the country code
        (`https://www.plivo.com/docs/numbers/phone-numbers.md`, Search, read 19 Dec 2026). One
        under a `restriction` is left out: it could not be used once bought."""
        params: dict[str, Any] = {"country_iso": query.country, "services": "voice", "limit": 20}
        if query.country == "IN":
            # A business application covers one number type, and ours are filed for this one
            # (`numbers_phone-numbers.md`, `compliance_application_id`).
            params["type"] = PLIVO_NUMBER_TYPE
        if query.pattern:
            params["pattern"] = query.pattern
        rows: list[dict[str, Any]] = []
        read = 0
        while read < query.most:
            page = await self.request(
                "GET", "/PhoneNumber/", route="/PhoneNumber/", params={**params, "offset": read}
            )
            found = [row for row in page.get("objects") or () if isinstance(row, dict)]
            rows += found
            read += len(found)
            total = (page.get("meta") or {}).get("total_count")
            if not found or not isinstance(total, int) or read >= total:
                break
        return [
            AvailableNumber(
                e164=plus(row.get("number")),
                provider="plivo",
                region=str(row.get("city") or row.get("region") or "") or None,
                monthly_price_usd=_rent_usd(row),
            )
            for row in rows[: query.most]
            if row.get("voice_enabled") and not row.get("restriction")
        ]

    async def buy(self, spec: NumberSpec) -> ProvisionedNumber:
        """An Indian number is rented under an accepted business application. Ours always names
        the client's: with none named Plivo takes "the most recent accepted application"
        (`numbers_phone-numbers.md`, `compliance_application_id`), which is another client's.

        It is bought into the sub-account the application was filed for, answering through that
        sub-account's own application: "If the application was filed for a subaccount, buy the
        number for that subaccount" (`https://www.plivo.com/docs/numbers/phone-numbers.md`, Buy,
        read 11 Dec 2026), with the main credentials this request is always made with.

        Only a number the answer calls `Success` is ours to use. The same page: one that still
        needs documents is `pending`, and neither answers nor calls, so it is given back and
        refused rather than recorded as a working number."""
        assert spec.e164 is not None
        if spec.country == "IN" and spec.application_ref is None:
            raise application_not_accepted()
        number = _digits(spec.e164)
        answered = await self.request(
            "POST",
            f"/PhoneNumber/{number}/",
            route="/PhoneNumber/{number}/",
            refusal=plivo_papers_refusal,
            json={
                "app_id": await self._application(spec.account_ref),
                **(
                    {"compliance_application_id": spec.application_ref}
                    if spec.application_ref
                    else {}
                ),
                **({"subaccount": spec.account_ref} if spec.account_ref else {}),
            },
        )
        if _not_usable_yet(answered):
            await self._give_back_unusable(spec.e164, number)
            raise number_not_active()
        return ProvisionedNumber(
            e164=spec.e164,
            provider="plivo",
            engine_number_ref=number,
            engine_owned=True,
            account_ref=spec.account_ref,
        )

    async def _give_back_unusable(self, e164: E164, ref: str) -> None:
        given_back = True
        try:
            await self.release(e164, ref)
        except ProblemError:
            given_back = False
        alert(
            "CORE_LOGIC",
            "number_rented_not_usable",
            detail=(
                "Plivo rented a number but says it cannot be used until documents are approved, "
                "so it was not given to the client. "
                + (
                    "It was given back; Plivo may still charge its first month."
                    if given_back
                    else "Giving it back failed too: unrent it in Plivo's console, or it is "
                    "charged every month with nobody using it."
                )
                + " Check the client's application there (runbook: carriers, Plivo)."
            ),
            given_back=str(given_back),
        )

    async def release(self, e164: E164, ref: str) -> None:
        number = _digits(e164)
        await self.request(
            "DELETE", f"/Number/{number}/", route="/Number/{number}/", absent_is_success=True
        )

    async def numbers(self) -> Sequence[ProvisionedNumber]:
        """Every number on the main account and on each of its sub-accounts. Whether the main
        account's list includes its sub-accounts' numbers is not stated ("Returns all phone
        numbers in your account", `numbers/account-phone-numbers.md`), so each sub-account is
        also asked with the documented `subaccount` filter and a number is listed once."""
        held: dict[str, ProvisionedNumber] = {}
        lists: list[str | None] = [None]
        lists += [found.auth_id for found in await PlivoSubaccounts(self.request).every()]
        for owner in lists:
            for row in await self._number_rows(owner):
                if not row.get("voice_enabled"):
                    continue
                ref = _digits(str(row.get("number")))
                held[ref] = ProvisionedNumber(
                    e164=plus(row.get("number")),
                    provider="plivo",
                    engine_number_ref=ref,
                    monthly_rental_usd=_rent_usd(row),
                    engine_owned=True,
                    account_ref=subaccount_of(row) or owner,
                )
        return list(held.values())

    async def _number_rows(self, subaccount: str | None) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        offset = 0
        while True:
            params: dict[str, Any] = {"limit": 20, "offset": offset}
            if subaccount is not None:
                params["subaccount"] = subaccount
            page = await self.request("GET", "/Number/", route="/Number/", params=params)
            found = [r for r in page.get("objects") or () if isinstance(r, dict)]
            rows.extend(found)
            offset += len(found)
            total = (page.get("meta") or {}).get("total_count")
            if not found or not isinstance(total, int) or offset >= total:
                return rows

    async def answer_here(self, e164: E164, ref: str, *, on: bool) -> None:
        """Point the number at the `calevate-calls` application of the account holding it: a
        sub-account's application links only that sub-account's numbers."""
        number = _digits(e164)
        app_id = None
        if on:
            _application, owner = await self.number_record(e164)
            app_id = await self._application(owner)
        await self.request(
            "POST", f"/Number/{number}/", route="/Number/{number}/", json={"app_id": app_id}
        )

    # --- a number's answering, read and put back (`engine/carrier_hold.py`) ------------------
    # "Get an Account Phone Number" and "Update an Account Phone Number"
    # (`plivo/numbers_account-phone-numbers.md`); the application routes are
    # `plivo/account_api_application.md`.

    async def number_application(self, e164: E164) -> str | None:
        """The `application` a number on this account answers through, as Plivo writes it (a URI
        naming the application's id), or None for none. Raises `EngineRejectedError` with
        `object_absent` for a number this account does not hold."""
        return (await self.number_record(e164))[0]

    async def number_record(self, e164: E164) -> tuple[str | None, str | None]:
        """`(application, sub-account)` of a number: the second is None on the main account."""
        number = _digits(e164)
        row = await self.request("GET", f"/Number/{number}/", route="/Number/{number}/")
        value = row.get("application")
        return (str(value) if value else None), subaccount_of(row)

    async def move_into(self, e164: E164, subaccount: str) -> None:
        """Move a number the main account holds into a client's sub-account, answering through
        that sub-account's application. Plivo refuses it for a number already linked to another
        sub-account's application (`numbers/account-phone-numbers.md`, Update, read 11 Dec
        2026), and that refusal is named (`plivo_papers_refusal`)."""
        number = _digits(e164)
        await self.request(
            "POST",
            f"/Number/{number}/",
            route="/Number/{number}/",
            refusal=plivo_papers_refusal,
            json={"subaccount": subaccount, "app_id": await self._application(subaccount)},
        )

    async def point_number(self, e164: E164, app_id: str | None) -> None:
        number = _digits(e164)
        await self.request(
            "POST", f"/Number/{number}/", route="/Number/{number}/", json={"app_id": app_id}
        )

    async def application_named(
        self, name: str, *, subaccount: str | None = None
    ) -> Mapping[str, Any] | None:
        """The application `name` of the main account, or of `subaccount`.

        Every page is read: `app_name` filters by prefix and a page holds at most 20
        (`account/api/application`, List, read 18 Dec 2026), and the main account's list may
        also hold each client sub-account's application of the same name. Stopping at the first
        page would miss ours behind them, and `_application` would then make another."""
        params: dict[str, Any] = {"app_name": name, "limit": 20}
        if subaccount is not None:
            params["subaccount"] = subaccount
        offset = 0
        while True:
            page = await self.request(
                "GET", "/Application/", route="/Application/", params={**params, "offset": offset}
            )
            rows = [row for row in page.get("objects") or () if isinstance(row, dict)]
            for row in rows:
                if (
                    row.get("app_name") == name
                    and row.get("app_id")
                    and subaccount_of(row) == subaccount
                ):
                    return row
            offset += len(rows)
            total = (page.get("meta") or {}).get("total_count")
            if not rows or not isinstance(total, int) or offset >= total:
                return None

    async def save_application(
        self, name: str, *, answer_url: str, app_id: str | None, subaccount: str | None = None
    ) -> str:
        """Make the application `name` (in `subaccount` when given), or point the one `app_id`
        names at `answer_url`."""
        wanted: dict[str, Any] = {"answer_url": answer_url, "answer_method": "POST"}
        if app_id is not None:
            await self.request(
                "POST",
                f"/Application/{quote(app_id, safe='')}/",
                route="/Application/{id}/",
                json=wanted,
            )
            return app_id
        if subaccount is not None:
            wanted["subaccount"] = subaccount
        made = await self.request(
            "POST", "/Application/", route="/Application/", json={"app_name": name, **wanted}
        )
        made_id = made.get("app_id")
        if not made_id:
            raise _unusable("The phone company made an application without naming it.")
        return str(made_id)

    async def delete_application(self, app_id: str) -> None:
        await self.request(
            "DELETE",
            f"/Application/{quote(app_id, safe='')}/",
            route="/Application/{id}/",
            absent_is_success=True,
        )

    async def _application(self, subaccount: str | None = None) -> str:
        """The application whose answer address is ours, its addresses brought up to date: asked
        on every rent and every number pointed at it, so one made before an address was added
        here is repaired the next time either happens. One per account: the main account's for
        our own numbers, and each client sub-account's for its numbers, made in it with
        `subaccount` (`account/api/application.md`, Create, read 11 Dec 2026)."""
        base = get_settings().webhook_base_url
        wanted = {
            "answer_url": callback_address(base, "plivo", "answer"),
            "answer_method": "POST",
            "hangup_url": callback_address(base, "plivo", "hangup"),
            "hangup_method": "POST",
            # Asked when the answer address fails or is too slow (`account/api/application`,
            # read 11 Dec 2026): a caller is never left on a dead line by one bad answer.
            "fallback_answer_url": callback_address(base, "plivo", "answer-fallback"),
            "fallback_method": "POST",
        }
        row = await self.application_named(self._APPLICATION, subaccount=subaccount)
        if row is not None:
            app_id = str(row.get("app_id"))
            if any(row.get(k) != v for k, v in wanted.items()):
                await self.request(
                    "POST",
                    f"/Application/{app_id}/",
                    route="/Application/{id}/",
                    json=wanted,
                )
            return app_id
        made = await self.request(
            "POST",
            "/Application/",
            route="/Application/",
            json={
                "app_name": self._APPLICATION,
                **wanted,
                **({"subaccount": subaccount} if subaccount else {}),
            },
        )
        app_id = made.get("app_id")
        if not app_id:
            raise _unusable("The phone company made an application without naming it.")
        return str(app_id)


class _SubaccountScope(PlivoCarrier):
    """`PlivoCarrier.acting_as`: every request under the sub-account's own id and token."""

    def __init__(self, client: httpx.AsyncClient | None, subaccount: str, token: str) -> None:
        super().__init__(client)
        self.subaccount = subaccount
        self._token = token

    async def request(self, method: str, path: str, *, route: str, **kwargs: Any) -> Any:
        assert self.subaccount is not None
        try:
            return await vendor_request(
                self._http.for_auth(self._BASE, (self.subaccount, self._token)),
                method,
                f"/v1/Account/{self.subaccount}{path}",
                engine="pipecat",
                route=f"plivo:sub:{route}",
                **kwargs,
            )
        except EngineRateLimitedError as exc:
            exc.one_client = True
            raise

    async def acting_as(self, subaccount: str) -> PlivoCarrier:
        raise TypeError("a sub-account acts for no other")

    async def every_account(self) -> tuple[list[PlivoCarrier], int]:
        return [self], 0


class ExotelCarrier:
    name: CarrierName = "exotel"
    #: Our flow is drawn once by hand and has one Connect step, with one Voicebot step after it
    #: (`runbooks/carriers.md`).
    most_transfers = 1
    moves_on_close = True
    #: Every ordinary call ends through the step after our Voicebot, which can ring somebody and
    #: cannot open a stream. The business's own phone is rung instead.
    returns_callers = False

    @property
    def hands_over(self) -> bool:
        """Only a call in a flow can be put through: when our Voicebot step's stream closes "the
        call flow proceeds to the next applet", which is a Connect step that asks us who to ring
        (`own-loop-findings/2026-12-03/exotel/`). A flow made without that step would end the call
        there, and no API of Exotel's reads a flow, so an operator says it is drawn."""
        cfg = get_settings()
        return bool(cfg.exotel_flow_transfers and (cfg.exotel_flow_id or "").strip())

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._http = _Http(client)

    def ready(self) -> bool:
        cfg = get_settings()
        return bool(cfg.exotel_account_sid and cfg.exotel_api_key and cfg.exotel_api_token)

    async def _request(
        self, method: str, path: str, *, route: str, version: str = "v1/Accounts", **kwargs: Any
    ) -> Any:
        cfg = get_settings()
        if not (cfg.exotel_account_sid and cfg.exotel_api_key and cfg.exotel_api_token):
            raise _not_ready("Exotel", "EXOTEL_ACCOUNT_SID", "EXOTEL_API_KEY", "EXOTEL_API_TOKEN")
        return await vendor_request(
            self._http.for_auth(
                f"https://{cfg.exotel_api_host}", (cfg.exotel_api_key, cfg.exotel_api_token)
            ),
            method,
            f"/{version}/{cfg.exotel_account_sid}{path}",
            engine="pipecat",
            route=f"exotel:{route}",
            **kwargs,
        )

    async def dial(
        self, *, to: E164, caller_id: E164, ref: str, time_limit_s: int, movable: bool
    ) -> str:
        """Straight into our stream, or through the flow that can also put a caller through. A
        call in a flow is known by the phone company's own id when its stream opens, and Exotel
        refuses `StatusCallbackEvents` on one, so it says only how the call ended
        (`exotel/connect-voice-ai-with-flow-api.md`)."""
        cfg = get_settings()
        way: dict[str, Any] = (
            {
                "Url": f"https://my.exotel.com/{cfg.exotel_account_sid}/exoml/start_voice/"
                f"{cfg.exotel_flow_id}"
            }
            if movable
            else {
                "StreamUrl": stream_address(
                    cfg,
                    "exotel",
                    claim=placed_claim(ref),
                    sample_rate=8000,
                    place=place_for(cfg, await kept_reading()),
                ),
                "StreamType": "bidirectional",
                "StatusCallbackEvents[]": ["answered", "terminal"],
            }
        )
        answered = await self._request(
            "POST",
            "/Calls/connect",
            route="/Calls/connect",
            data={
                "From": to,
                "CallerId": caller_id,
                "TimeLimit": str(time_limit_s),
                "CustomField": ref[:128],
                "StatusCallback": callback_address(
                    cfg.webhook_base_url, "exotel", "status", ref=ref
                ),
                **way,
            },
        )
        call_id = (answered.get("Call") or {}).get("Sid")
        if not isinstance(call_id, str) or not call_id:
            raise _unusable("The phone company accepted a call without naming it.")
        return call_id

    async def hang_up(self, carrier_call_id: str) -> bool:
        """Exotel documents no way to end one of these calls from outside; closing the stream
        ends a live one, and a ringing one stops at its ring limit."""
        return False

    async def hand_over(
        self, carrier_call_id: str, *, ref: str, to: E164, caller_id: E164, number: int
    ) -> None:
        """Leave who to ring where the flow's Connect step asks for it, the moment our loop closes
        its stream (`voice-runtime/carrier_routes.exotel_hand_over`). The number is hidden in the
        claim, as it is in an address."""
        claim = hand_over_claim(ref, to=to, caller_id=caller_id)
        try:
            await get_redis().set(
                waiting_transfer_key(carrier_call_id),
                f"{claim}.{sign_call_claim(claim)}",
                ex=TRANSFER_WAITS_S,
            )
        except RedisError as exc:
            raise ProblemError(
                kind="dependency",
                code="carrier_transfer_not_left",
                title="The caller could not be put through",
                detail="The transfer could not be left for the phone company to collect.",
            ) from exc

    async def left_our_stream(self, carrier_call_id: str) -> bool:
        """The caller is moved only by our own closing of the stream."""
        return False

    async def call(self, carrier_call_id: str) -> CarrierEvent | None:
        """`GET /v1/Accounts/{sid}/Calls/{CallSid}.json?details=true`
        (`exotel/voice-v1_api-reference_call-details.md`)."""
        found = await self._request(
            "GET",
            f"/Calls/{quote(carrier_call_id, safe='')}.json",
            route="/Calls/{sid}.json",
            params={"details": "true"},
            absent_is_success=True,
        )
        row = found.get("Call")
        if not isinstance(row, dict) or not row.get("Sid"):
            return None
        details = row.get("Details")
        details = details if isinstance(details, dict) else {}
        event = read_event(
            "exotel", {**details, **row, "CallSid": row["Sid"], "Status": row.get("Status")}
        )
        if event is None:
            raise _unusable("The phone company described a call in a status we do not know.")
        return event

    async def ping(self) -> None:
        await self.numbers()

    async def search(self, query: NumberSearch) -> Sequence[AvailableNumber]:
        params = {"Contains": query.pattern} if query.pattern else {}
        found = await self._request(
            "GET",
            f"/AvailablePhoneNumbers/{query.country}/Landline",
            route="/AvailablePhoneNumbers/{country}/{type}",
            version="v2_beta/Accounts",
            params=params,
        )
        return [
            AvailableNumber(
                e164=plus(row.get("phone_number")),
                provider="exotel",
                region=str(row.get("region") or "") or None,
            )
            for row in found.get("data") or ()
            if isinstance(row, dict) and row.get("phone_number")
        ]

    async def buy(self, spec: NumberSpec) -> ProvisionedNumber:
        bought = await self._request(
            "POST",
            "/IncomingPhoneNumbers",
            route="/IncomingPhoneNumbers",
            version="v2_beta/Accounts",
            data={"PhoneNumber": spec.e164},
        )
        ref = bought.get("sid")
        if not isinstance(ref, str) or not ref:
            raise _unusable("The number was bought without an identifier. Do not buy it again.")
        return ProvisionedNumber(
            e164=plus(bought.get("phone_number")) or str(spec.e164),
            provider="exotel",
            engine_number_ref=ref,
            engine_owned=True,
        )

    async def release(self, e164: E164, ref: str) -> None:
        await self._request(
            "DELETE",
            f"/IncomingPhoneNumbers/{quote(ref, safe='')}",
            route="/IncomingPhoneNumbers/{sid}",
            version="v2_beta/Accounts",
            absent_is_success=True,
        )

    async def numbers(self) -> Sequence[ProvisionedNumber]:
        found = await self._request(
            "GET",
            "/IncomingPhoneNumbers",
            route="/IncomingPhoneNumbers",
            version="v2_beta/Accounts",
        )
        return [
            ProvisionedNumber(
                e164=plus(row.get("phone_number")),
                provider="exotel",
                engine_number_ref=str(row["sid"]),
                engine_owned=True,
            )
            for row in found.get("data") or found.get("incoming_phone_numbers") or ()
            if isinstance(row, dict) and row.get("sid") and row.get("phone_number")
        ]

    async def answer_here(self, e164: E164, ref: str, *, on: bool) -> None:
        """Point the number at the flow whose Voicebot step asks us for the stream address.
        That one flow is made by hand once, because Exotel has no API that makes it."""
        flow = (get_settings().exotel_flow_id or "").strip()
        if on and not flow:
            raise _not_ready("Exotel", "EXOTEL_FLOW_ID")
        await self._request(
            "PUT",
            f"/IncomingPhoneNumbers/{quote(ref, safe='')}",
            route="/IncomingPhoneNumbers/{sid}",
            version="v2_beta/Accounts",
            data={"VoiceUrl": f"https://my.exotel.com/exoml/start/{flow}" if on else ""},
        )


_CARRIERS: dict[CarrierName, Carrier] = {}

#: Every carrier our loop can hold numbers on.
CARRIERS: Final[tuple[CarrierName, ...]] = get_args(CarrierName)
#: The engine whose handles a number on our carrier account carries.
_ENGINE: Final = "pipecat"


def carrier(name: CarrierName | None = None) -> Carrier:
    """The carrier `name`, or with none the one new numbers are bought on (`Settings.carrier`).
    Anything about a number or call we already hold names its own."""
    wanted = name or get_settings().carrier
    if wanted not in _CARRIERS:
        _CARRIERS[wanted] = PlivoCarrier() if wanted == "plivo" else ExotelCarrier()
    return _CARRIERS[wanted]


def number_handle(name: CarrierName, ref: str) -> str:
    """A number on our carrier account as we hold it: `pipecat:<carrier>:<carrier's id>`."""
    return named_handle(_ENGINE, f"{name}{ENGINE_SEPARATOR}{ref}")


def number_at(handle: str | None) -> tuple[CarrierName, str] | None:
    """(the carrier that holds a number, its own id for it), or None for a handle that names no
    carrier of ours: another engine's number, or one recorded by hand without its carrier."""
    head, separator, rest = (handle or "").partition(ENGINE_SEPARATOR)
    if head == _ENGINE:
        head, separator, rest = rest.partition(ENGINE_SEPARATOR)
    if not separator or head not in CARRIERS or not rest:
        return None
    return head, rest


@dataclass(frozen=True, slots=True)
class OurNumber:
    """A number our own Plivo account rents."""

    #: The client sub-account it is in (D-1126); None on the main account.
    account_ref: str | None


async def on_our_plivo(e164: E164) -> OurNumber | None:
    """The number as our Plivo account, or a client's sub-account of it, holds it; None when
    neither does, or no Plivo account of ours is set up. Raises when Plivo cannot say."""
    line = carrier("plivo")
    if not isinstance(line, PlivoCarrier) or not line.ready():
        return None
    try:
        _application, owner = await line.number_record(e164)
    except EngineRejectedError as exc:
        if exc.object_absent:
            return None
        raise
    return OurNumber(account_ref=owner)


async def give_back_to_carrier(e164: E164, handle: str | None) -> None:
    """End our rent of a number another engine answers (`number_shapes.renting_carrier`). Taking
    it off that engine ends nothing at the phone company."""
    if renting_carrier(handle) == "plivo":
        await carrier("plivo").release(e164, _digits(e164))


def carriers_holding_numbers() -> list[Carrier]:
    """The carrier new numbers are bought on, then every other whose keys we hold. The first is
    always asked, so its missing keys are said rather than read as a carrier holding nothing;
    one whose keys were removed cannot be asked, and `stranded_carrier` names it."""
    first = carrier()
    return [first, *(carrier(n) for n in CARRIERS if n != first.name and carrier(n).ready())]


def stranded_carrier(handle: str | None) -> CarrierName | None:
    """The carrier holding this number when we no longer hold its keys: the number can then be
    neither dialled from, given back nor listed. None for one we can reach, or not ours."""
    held = number_at(handle)
    if held is None or carrier(held[0]).ready():
        return None
    return held[0]


def install_carrier(instance: Carrier | None) -> None:
    """Test seam: a carrier over a mock transport, or none."""
    _CARRIERS.clear()
    if instance is not None:
        _CARRIERS[instance.name] = instance


__all__ = [
    "CARRIERS",
    "Carrier",
    "CarrierAccount",
    "CarrierCharge",
    "CarrierEvent",
    "ExotelCarrier",
    "OurNumber",
    "PlivoCarrier",
    "account_note",
    "callback_address",
    "carrier",
    "carriers_holding_numbers",
    "install_carrier",
    "line_of_number",
    "lines_were_full",
    "number_at",
    "number_handle",
    "on_our_plivo",
    "plus",
    "read_account",
    "read_event",
    "read_plivo_account",
    "read_plivo_charge",
    "refused_for_our_account",
    "stranded_carrier",
]

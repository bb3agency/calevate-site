"""THE ONE HTTP ladder every vendor adapter answers on (hard rule 2's inside face).

Hard rule 2 says only `apps/api/engine/` may see a vendor payload shape. It says nothing
about the LADDER that turns a vendor's HTTP response into our error vocabulary — and for
as long as each adapter carried its own copy of that ladder, "every adapter is held to
identical, checkable behaviour" (the conformance suite's own opening paragraph) was false
in exactly the place it is hardest to notice: the failure paths, which no fixture
exercised.

WHAT THE TWO COPIES ACTUALLY DISAGREED ABOUT — measured, not inferred (D-240):

* **429 + `Retry-After`** — `bolna` backed off and then raised `engine_rate_limited`
  (`transient`, retryable). `cartesia` raised `engine_rejected` (`dependency`, terminal)
  with no backoff at all.
* **200 with a non-JSON body** — `bolna` raised `engine_bad_response`. `cartesia`
  returned `{}`, and `get_execution` then built a SNAPSHOT out of it.
* **502, and a transport failure** — the two agreed.

Both halves matter and neither is cosmetic.

* **The throttle.** The argument is the one the first adapter made — "a throttle says
  nothing about the request, so on the campaign path it must not burn a contact's retry
  budget for a reason that has nothing to do with the contact" — and the second adapter
  did precisely that. `apps.workers.pipeline.TRANSIENT_ENGINE_CODES` and
  `apps.api.agents.service` both key off `engine_rate_limited`, so a throttled Cartesia
  call was a terminal failure everywhere those two decide.
* **The unreadable success.** A WAF challenge, a CDN interstitial or a proxy maintenance
  page is a 200 carrying HTML, and it is the ordinary failure mode of an API behind an
  edge. `tests/adapter_escaping_exception_test.py` (P2.2) found and closed this on ONE
  adapter; on the other, `get_execution` answered with `engine_call_id=''`,
  `status='failed'`, no cost and no transcript — a conclusion drawn from nothing wearing
  the shape of a measurement, which is verbatim what `VoiceEngine.get_agent`'s contract
  clause forbids. Downstream that is a completed call recorded as failed, metered at
  nothing, archived with `{}` as the vendor's own document, and read `settled` by the
  reconciliation poller forever.

So there is now one ladder, and `packages/shared/tests/engine_conformance` has clauses
that FAIL a second copy that drifts (`test_a_throttled_vendor_is_reported_as_transient_
rather_than_as_a_rejection`, `test_a_success_we_cannot_read_never_becomes_an_answer`, and
the two beside them). The clauses run against every adapter that speaks HTTP, and the
suite refuses to let a new one opt out.

LOG CODES CARRY AN `engine` LABEL RATHER THAN A VENDOR PREFIX. `cartesia_request_failed`
and `engine_error` were the same event under two greppable names, which is the same drift
D-93 removed from the voice-runtime receiver's `if engine == "bolna":`. One code, one
label, one runbook line.

WHAT IS DELIBERATELY NOT HERE: the client. Each adapter still builds and owns its own
`httpx.AsyncClient` — base URL, auth header, vendor version pin — and hands it in. That
is the half that is genuinely per-vendor, and folding it in here would put vendor
specifics into the one module that has none.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import re
from collections.abc import Callable
from enum import StrEnum
from typing import Any, Final

import httpx

from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger, redact_text
from apps.api.core.redis import get_redis
from apps.api.engine.answering import (
    ENGINE_NOT_ANSWERING_REMEDIATION,
    ENGINE_NOT_ANSWERING_TITLE,
    record_answer,
)
from apps.api.engine.health import record_engine_failure
from apps.api.integrations.egress_guard import read_capped

log = get_logger(__name__)

#: Every vendor call in this package. Long enough for a control-plane write, short enough
#: that an adapter reached from a request handler cannot hold one open for a minute.
REQUEST_TIMEOUT_S = 10.0

# --- Throttle handling (SURFACES §3.3) ---------------------------------------
# A 429 refuses the request rather than performing it. A vendor answers one when the account
# is over a per-second (or per-minute) rate OR its concurrent-call limit, and its error
# envelope names the limit (ThinnestAI: the envelope `code`; the older shape:
# `error.details.limitType` with `error.details.retryAfter` in seconds). The two need
# different answers:
#
# * `cps` clears within a second, so the ladder below backs off and retries, taking
#   `retryAfter` as the floor when no `Retry-After` header carries one.
# * the line limit clears only when a call ENDS, which a two-second backoff will not see, so
#   it is not retried at all: it is raised at once as `carrier_lines_busy` (transient, and a
#   dial that provably seized no line). The dial gate in `agents.service.dispatch_call`
#   counts lines before dialling (`engine/dial_lines.py`); this is the vendor's own word
#   for the case that count missed.
#
# Any named limit other than `cps` is read as the line limit (`is_line_limit`): a limit that
# is not per-second does not clear inside this ladder either way.
#
# Three deliberate limits on what we do about it:
#
# 1. **429 ONLY.** A 429 means the request was refused, not performed — the one status
#    where retrying `POST /call` cannot dial a person twice. A 502/503/504 on the same
#    endpoint is ambiguous, so those are reported, never repeated. Retrying a
#    non-idempotent create because it "felt transient" is how a lead gets two calls.
# 2. **Jitter, always.** Our workers are throttled in the same second and would
#    otherwise retry in the same second; a synchronized herd is how a rate limit
#    becomes an outage. Full jitter, and a `Retry-After` is a floor we never undercut.
# 3. **A short ceiling.** Adapter calls happen inside request handlers as well as
#    workers, so the adapter may stall a request by a second or two — not by two
#    minutes. A `Retry-After` longer than the ceiling is not slept through: it is
#    reported as `transient`, which is the caller's cue to reschedule the work.
#
# **FAILURES HOLD THE DIALS; SLOWNESS DOES NOT.**
#
# A vendor that FAILS dials — no answer, or a 5xx — holds every outbound dial platform-wide
# (`engine/outage.py`): two such dials in a row trip it, a read probe (`GET /calls?
# reference=`, never `POST /calls`) lifts it, and each dial it stops is refused under
# `engine_outage_hold`, a code that proves nothing rang, so the contact is refunded rather
# than silently skipped. That is why the hold lives at the dial gate and not in this
# ladder: here it would also refuse publishes and reads the caller can retry by hand.
#
# A vendor that is SLOW but answering trips nothing, by design. `REQUEST_TIMEOUT_S` bounds
# one call, and the aggregate is bounded elsewhere:
#
# * **The dial path.** `campaign_dispatch._tick_lease` is a platform-wide single-flight
#   lease, the dials inside a tick are serial, and the tick's spend is capped by the
#   outbound line pool (`engine/dial_lines.outbound_line_pool`). The worst case is a
#   handful of sequential ten-second calls, inside `WorkerSettings.job_timeout` (300s) and
#   `TICK_LEASE_TTL_S` (330s).
# * **The polling path.** `pipeline.reconcile_outstanding_calls` probes up to
#   `OUTSTANDING_PROBE_BUDGET` (200) executions serially; at ten seconds each arq cancels
#   the tick, and a cron cancelled three times running is alarmed in
#   `apps/workers/settings.py`.
#
# `engine/health.record_engine_failure` counts FAILURES into `engine_error_spike`; a
# nine-second 200 is not one. If slowness ever needs a control it is a latency signal into
# that surface, not a second hold.

#: The most one JSON answer from a vendor may carry, decoded. A page of calls with their
#: transcripts is a few megabytes; the cap exists so a misbehaving edge or proxy cannot
#: choose how much memory an api or worker process spends on one answer.
VENDOR_RESPONSE_MAX_BYTES: Final = 16 * 1024 * 1024

THROTTLE_STATUS = 429
THROTTLE_MAX_ATTEMPTS = 3
THROTTLE_BASE_S = 0.5
THROTTLE_MAX_SLEEP_S = 8.0

#: The `limitType` value for a per-second limit, which clears inside the retry ladder.
CPS_LIMIT_TYPE = "cps"


def is_line_limit(limit_type: str | None) -> bool:
    """Is this 429 over a limit that frees only when a call ends? Any named limit but `cps`."""
    return limit_type is not None and limit_type != CPS_LIMIT_TYPE


# ThinnestAI's 429 is `{"error": "<sentence>", "code": "<code>", "limit": {name, perMinute |
# max, windowSeconds}}` beside a `Retry-After` header (thinnest-findings/mirror/snapshots/
# 2026-10-08/pages/api-reference/errors.md:39-54, :95-107). Its per-minute limits clear
# inside this ladder like `cps`; `concurrent_calls` clears only when a call ends
# (the line limit); `number_daily_limit` is one `from` number's 200 calls for the day
# (:106, place-call.md:965-971) and clears tomorrow, so neither is retried here.
THINNEST_CONCURRENT_CALLS: Final = "concurrent_calls"
THINNEST_NUMBER_DAILY_LIMIT: Final = "number_daily_limit"
_THINNEST_LINE_LIMIT_CODES: Final = frozenset(
    {THINNEST_CONCURRENT_CALLS, THINNEST_NUMBER_DAILY_LIMIT}
)

#: The one per-minute limit the vendor documents as counted per workspace: "ordinary API
#: requests for this workspace" (snapshots/2026-10-29/pages/api-reference/errors.md:100).
#: `rate_limit_family` is "across all of a developer's customers" (:101), and
#: `rate_limit_calls`, `concurrent_calls` and `rate_limited` state no scope (:102, :106,
#: :108), so those are held account-wide rather than guessed narrower.
THINNEST_WORKSPACE_RATE_LIMIT: Final = "rate_limit_resources"


class ThrottleScope(StrEnum):
    """What a throttled request's refusal covers, and so what its dial hold-off holds."""

    #: Every dial on the engine account.
    ACCOUNT = "account"
    #: Dials placed in the one engine workspace the refused request was sent to.
    WORKSPACE = "workspace"
    #: Dials that ring from the one `from` number the refused request named.
    NUMBER = "number"


def _throttle_scope(vendor_code: str | None) -> ThrottleScope:
    return (
        ThrottleScope.WORKSPACE
        if vendor_code == THINNEST_WORKSPACE_RATE_LIMIT
        else ThrottleScope.ACCOUNT
    )


#: The code a dial is refused under when the number it would ring from has placed its calls
#: for today at the voice platform. Nothing rang; another number, or tomorrow, will work.
NUMBER_DAILY_LIMIT_CODE: Final = "engine_number_daily_limit"


class EngineNumberDailyLimitError(ProblemError):
    """`engine_number_daily_limit`, carrying the vendor's `Retry-After` when it sent one.

    `scope` is always `NUMBER`: the vendor's `number_daily_limit` is "a chosen `from` number
    has placed its calls for today" (snapshots/2026-10-29/pages/api-reference/calls/
    place-call.md:674-679, errors.md:107), so the dial gate holds only that number.
    """

    def __init__(self, *, retry_after_s: float | None = None) -> None:
        super().__init__(
            kind="transient",
            code=NUMBER_DAILY_LIMIT_CODE,
            title="This number has placed its calls for today",
            detail="The number this call would ring from has placed as many calls as the "
            "voice platform allows it in a day, so the call was not placed.",
            remediation="Try again tomorrow, or give the agent another number to call from.",
            failure_stage="CORE_LOGIC",
        )
        self.retry_after_s = retry_after_s
        self.scope = ThrottleScope.NUMBER


def number_daily_limit_error(retry_after_s: float | None = None) -> EngineNumberDailyLimitError:
    """`engine_number_daily_limit`: the calling number's daily allowance is used up."""
    return EngineNumberDailyLimitError(retry_after_s=retry_after_s)


#: The code a request is reported under when the voice platform gave no answer at all.
ENGINE_UNREACHABLE_CODE: Final = "engine_unreachable"

#: Transport failures raised before a single byte of the request was written: no
#: connection was made (DNS, refused, TLS handshake), none was free in the pool, or the URL
#: could not be sent at all. Every other `httpx.HTTPError` — a read or write timeout, a
#: reset, a protocol error mid-response — can follow a request the vendor received and
#: acted on, so it stays "may have happened".
_NOT_SENT_TRANSPORT_ERRORS: Final = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
    httpx.UnsupportedProtocol,
)


def unreachable_error(exc: httpx.HTTPError) -> ProblemError:
    """`engine_unreachable` for a transport failure, chained to it.

    The transport error rides as `__cause__` (what `raise ... from exc` sets) rather than
    as a subclass attribute, so every reader keyed on `code` is unchanged and
    `request_never_sent` can still tell a connection that was never made from a read
    timeout after which the vendor may have acted.

    Worded for the owner who pressed a button, since it reaches client screens as it is:
    what happened and what to do, no provider named (D-679). A route that saved something
    first says so itself (`engine/answering.saved_goes_live_later`)."""
    error = ProblemError(
        kind="dependency",
        code="engine_unreachable",
        title=ENGINE_NOT_ANSWERING_TITLE,
        detail="This did not go through.",
        remediation=ENGINE_NOT_ANSWERING_REMEDIATION,
        failure_stage="CORE_LOGIC",
    )
    error.__cause__ = exc
    return error


def unreadable_problem() -> ProblemError:
    """`engine_bad_response`: the vendor answered and the answer cannot be used.

    One wording for every shape that can be wrong, because the person who pressed the
    button can do the same thing about each of them. What was wrong goes to the log, where
    an operator can act on it, never into the body a client reads (D-679)."""
    return ProblemError(
        kind="dependency",
        code="engine_bad_response",
        title="Our phone service sent something we could not use",
        detail="We could not finish this just now.",
        failure_stage="CORE_LOGIC",
    )


def unreadable_answer(what: str) -> ProblemError:
    """`unreadable_problem`, with what was wrong logged first. `what` describes a SHAPE
    ("a created agent without its id"), never a value from the answer."""
    log.warning("engine_unreadable_answer", extra={"what": what})
    return unreadable_problem()


def request_never_sent(exc: BaseException) -> bool:
    """Is this `engine_unreachable` from a transport failure raised before the request was
    written, so the vendor cannot have acted on it? False for anything else."""
    return (
        isinstance(exc, ProblemError)
        and exc.code == ENGINE_UNREACHABLE_CODE
        and isinstance(exc.__cause__, _NOT_SENT_TRANSPORT_ERRORS)
    )


#: One `engine_number_daily_limit` alarm per calling number per window. A campaign keeps
#: reaching for an exhausted number until its allowance resets, and every refusal after the
#: first is the same news. Twelve hours because the vendor's day boundary is not documented.
NUMBER_DAILY_LIMIT_ALERT_WINDOW_S: Final = 12 * 3600


def _calling_number_ref(request_kwargs: dict[str, Any]) -> str:
    """A stable reference to the `from` number a refused dial named, never the number.

    The number is one of OUR rented calling lines (shown as caller ID on every call it
    places), not a person's, so an unkeyed digest is enough to keep it out of logs and alert
    bodies (hard rule 6) while letting an operator match two alarms. `unspecified` when the
    request let the vendor choose."""
    body = request_kwargs.get("json")
    number = body.get("from") if isinstance(body, dict) else None
    if not isinstance(number, str) or not number:
        return "unspecified"
    return hashlib.sha256(f"calling-number/v1\0{number}".encode()).hexdigest()[:16]


async def _alert_number_daily_limit(*, engine: str, number_ref: str) -> None:
    """Raise `engine_number_daily_limit` once per number per window. Fails towards alerting:
    when Redis cannot answer, the alarm is raised and `alert()`'s own repeat window bounds
    it."""
    try:
        first = bool(
            await get_redis().set(
                f"alert:{NUMBER_DAILY_LIMIT_CODE}:{number_ref}",
                "1",
                nx=True,
                ex=NUMBER_DAILY_LIMIT_ALERT_WINDOW_S,
            )
        )
    except Exception:
        first = True
    if first:
        alert(
            "CORE_LOGIC",
            "engine_number_daily_limit",
            detail=(
                "a calling number has placed as many calls today as the voice platform "
                "allows it; dials from it are refused until its allowance resets"
            ),
            engine=engine,
            number_ref=number_ref,
        )


#: The code a dial is refused under when every line the account allows is in use. Raised
#: here for the carrier's own 429 and by the dial gate's line count
#: (`engine/dial_lines.py`); both mean no line was seized.
LINES_BUSY_CODE = "carrier_lines_busy"


def lines_busy_error() -> ProblemError:
    """`carrier_lines_busy`: every line is in use, so the call was not placed."""
    return ProblemError(
        kind="transient",
        code=LINES_BUSY_CODE,
        title="All lines are busy",
        detail="Every line on the calling account is in use right now, so the call was not placed.",
        remediation="Try again in a minute.",
        failure_stage="CORE_LOGIC",
    )


#: Statuses on which the vendor REFUSED the request rather than PERFORMED it — so the
#: caller knows nothing was started, and on the dial path knows no line was seized.
#:
#: VERIFIED-VENDOR-DOCS, `bolna-findings/mirror/pages/api-reference/errors.md:15-18`, one
#: row each and every one of them a statement about the REQUEST:
#:
#:   | `400` | Bad Request  | Invalid or missing parameter — check `message` ... |
#:   | `401` | Unauthorized | Missing or invalid API key ... |
#:   | `403` | Forbidden    | Valid key but insufficient permissions |
#:   | `404` | Not Found    | Resource ID doesn't exist or belongs to another account |
#:
#: and `POST /call` — the one route where being wrong about this dials a stranger —
#: documents exactly two responses in its own OpenAPI block, `200` and `400`
#: (`api-reference/calls/make.md:196-207`). An intermediary that answers one of these
#: (a WAF 403, a proxy 404 on a route it does not know) has by construction not forwarded
#: the request either, so the reading holds for the whole path and not just the origin.
#:
#: WHAT IS DELIBERATELY *NOT* IN THIS SET, because the cost asymmetry is one unsolicited
#: call against one contact a human looks at: every 5xx (a proxy can answer 502 AFTER the
#: vendor committed), and every 4xx the vendor does not document — 408, 409, 413, 422 and
#: anything else that appears later. The default for an unknown status is "the phone may
#: be ringing", and a status joins this set by being READ in their docs, never by looking
#: safe. 429 never reaches here: it has its own rung above.
REQUEST_REFUSED_STATUSES = frozenset({400, 401, 403, 404})

#: 404 codes that are about the request's scope, not the object it names: ThinnestAI answers
#: `workspace_not_found` when the `Thinnest-Workspace` header names a workspace it does not
#: know (snapshots/2026-10-08/pages/api-reference/errors.md:90, phone-numbers/
#: get-phone-number.md:392). A delete or release told that has not found the object absent,
#: so `absent_is_success` never reads one as "already gone".
SCOPE_NOT_FOUND_CODES: Final = frozenset({"workspace_not_found"})

#: The bound that lets the vendor's error code into a log line at all — see
#: `_vendor_error_code`.
_INT32_MAX = 2**31 - 1

#: How much of the vendor's `message` is READ before anything is done to it. Not the
#: bound an operator sees — `redact_text` caps that at `core.logging.MAX_FREE_TEXT`
#: (200 characters) — this one bounds the WORK. What answers a 4xx is not always the
#: vendor: an edge, a WAF or a proxy can put a whole HTML page in an `error` body, and
#: running two regex passes over a megabyte of it, per failed request, on the dispatcher's
#: serial dial loop, is a cost a stranger gets to choose for us. 512 is past any message
#: this vendor has ever been documented to send (their own worked examples are twenty
#: characters) and is comfortably wider than the 200 that will survive, so the visible
#: text is never the one that was cut here.
_VENDOR_MESSAGE_READ_LIMIT = 512

#: Runs of anything that is not printable ASCII, replaced whole before redaction.
#:
#: THIS IS THE HALF `redact_text` CANNOT DO, and it is here rather than in the redactor
#: because it is a statement about a VENDOR ERROR ENVELOPE, not about free text in
#: general. `redact_text` recognises digit runs and email addresses; it cannot recognise
#: a name or a Telugu sentence, which is the whole of `core.logging.redact_exception`'s
#: argument for withholding exception messages outright. The class of hard-rule-6 data
#: this product actually holds in bulk is Telugu conversation, and it is not ASCII — so
#: holding the admitted text to printable ASCII removes it structurally, in the same way
#: the int32 bound removes an E.164 number from the `error` field, rather than by trusting
#: a route to be safe.
#:
#: A MARKER RATHER THAN A DROP, both ways. Dropping the whole message on one em dash
#: would throw away the diagnosis to punish a punctuation mark; silently deleting the run
#: would let `"agent<TELUGU>id"` read as a word we never saw. The marker says a thing was
#: there and was not shown. Control characters go the same way, which also means a vendor
#: cannot write newlines or terminal escapes into our log stream.
_NON_PRINTABLE_RE = re.compile(r"[^\x20-\x7e]+")
_NON_PRINTABLE = "[non-ascii]"


class EngineRejectedError(ProblemError):
    """`engine_rejected`, carrying the two facts this ladder used to throw away.

    The code, the kind, the title and the detail are unchanged and every existing reader
    keys off `code` exactly as before; what is new is that the raise site's own knowledge
    survives the raise:

    * **`vendor_status`** — the HTTP status. `dial_was_not_placed`
      (`apps/api/agents/service.py`) is the caller that needs it: that function used to
      have to treat a documented `400 agent_id is required` and an ambiguous `502` as one
      indistinguishable outcome, which meant a campaign contact was settled TERMINALLY as
      "this person may have been rung" for a refusal that proves nobody was.
    * **`vendor_error`** — the integer from the vendor's own error envelope, when there
      was one. See `_vendor_error_code` for the bound that admits it.

    THE VENDOR'S `message` IS NOT HERE, AND `detail` IS NOT IT EITHER. Since 10 Sep 2026
    the ladder does log that sentence, bounded and redacted (`_vendor_error_message`) —
    but to the OPERATOR LOG and nowhere else, because `detail` is not an operator
    surface. `ProblemError.as_problem` puts `detail` in the problem+json body verbatim,
    `apps/web/src/lib/api/client.ts:75` makes it the message the browser throws, and
    `apps/web/src/lib/authn/problems.ts:12` says outright that "most screens in this app
    render `problem.detail`". `engine_rejected` is raised on client-realm routes as well
    as admin ones — a tenant editing a live agent re-publishes it, and the CRM dial
    buttons reach the same ladder — so a vendor string on `detail` is a vendor string on
    a client's screen, in the vendor's vocabulary, quoting a payload, on a surface hard
    rule 5's own "user-safe messages (no internals)" rule governs. It stays generic.

    It is not carried on the exception either: no caller has a use for it that the log
    line does not already serve, and `apps/workers/campaign_dispatch._dial_failure_reason`
    holds "the vendor's human message never reaches this process at all" as a
    by-construction property of hard rule 6. Adding an attribute nobody reads would cost
    that property and buy nothing.

    A SUBCLASS RATHER THAN A NEW ERROR CODE. `engine_rejected` is read by name in a dozen
    places (`pipeline.TRANSIENT_ENGINE_CODES`' complement, the alarm index row, the
    conformance clauses); splitting it into two codes would make every one of them a
    two-branch decision to keep a fact that belongs on the exception. `isinstance` is
    opt-in: a caller that does not care is not changed at all.
    """

    def __init__(
        self,
        *,
        status: int,
        vendor_error: int | None = None,
        refused_statuses: frozenset[int] = REQUEST_REFUSED_STATUSES,
        vendor_code: str | None = None,
        vendor_reason: str | None = None,
        vendor_field: str | None = None,
    ) -> None:
        super().__init__(
            kind="dependency",
            code="engine_rejected",
            title="Our phone service could not do that",
            detail="The voice platform could not complete this operation.",
            failure_stage="CORE_LOGIC",
        )
        self.vendor_status = status
        self.vendor_error = vendor_error
        #: The vendor's machine-readable refusal code, for a vendor whose envelope names
        #: one (`_vendor_error_name`). Two refusals sharing a status are told apart by it.
        self.vendor_code = vendor_code
        #: The vendor's own reason word on a refusal that carries one, from a closed set
        #: (`_vendor_reason`), so it is never free text.
        self.vendor_reason = vendor_reason
        #: The request field a `validation_failed` refusal names (`_vendor_error_field`), an
        #: identifier and never free text.
        self.vendor_field = vendor_field
        #: A dial refused because OUR set-up at the vendor is wrong (the agent, its number or
        #: the phone provider), which nobody but us can fix. Set by the adapter's dial
        #: refusal mapping, so a caller can word it without reading vendor codes.
        self.setup_refused = False
        self._refused_statuses = refused_statuses

    @property
    def request_refused(self) -> bool:
        """True when the vendor's own docs say this status means "I did not do it"."""
        return self.vendor_status in self._refused_statuses

    @property
    def object_absent(self) -> bool:
        """A 404 about the object named, not about the workspace it was asked in
        (`SCOPE_NOT_FOUND_CODES`)."""
        return self.vendor_status == 404 and self.vendor_code not in SCOPE_NOT_FOUND_CODES


#: A dial the VENDOR refused because the person opted out with it or is on its own
#: do-not-call list. A fact about the person, not the account: a batch dialler settles the
#: contact rather than re-asking every thirty minutes for ever, and nothing rang
#: (`agents.service.DIAL_NOT_PLACED_CODES`). Whether the entry is this client's or another
#: client's in the shared workspace list is decided by `compliance/platform_dnc.py`.
RECIPIENT_OPTED_OUT_CODE = "engine_recipient_opted_out"


def recipient_opted_out_error() -> ProblemError:
    """`engine_recipient_opted_out`: the voice platform will not call this person. A refusal
    about one person and not an alarm, so a 4xx kind and no `failure_stage`."""
    return ProblemError(
        kind="business_rule",
        code=RECIPIENT_OPTED_OUT_CODE,
        title="This person cannot be called",
        detail="The voice platform has this number marked as not to be called, so the call "
        "was not placed.",
        remediation="Remove the number from the campaign or lead list.",
    )


class EngineRateLimitedError(ProblemError):
    """`engine_rate_limited`, carrying the vendor's `Retry-After` when it sent one.

    Same code, kind and wording as before, so every reader keyed on `code` is unchanged.
    `retry_after_s` is opt-in, for the dial gate's engine back-off
    (`engine/dial_lines.start_dial_backoff`): a dial refused for the workspace's call
    ceiling should hold the next dial off for as long as the vendor asked, not re-ask it
    for every contact the same tick claimed. `scope` is how far that hold-off reaches.
    """

    def __init__(
        self,
        *,
        retry_after_s: float | None = None,
        scope: ThrottleScope = ThrottleScope.ACCOUNT,
    ) -> None:
        super().__init__(
            kind="transient",
            code="engine_rate_limited",
            title="Our phone lines are busy",
            detail="Too many calls are starting at once just now.",
            remediation="The lines are busy. Try again in a minute.",
            failure_stage="CORE_LOGIC",
        )
        self.retry_after_s = retry_after_s
        self.scope = scope


def _error_envelope(response: httpx.Response) -> dict[str, Any] | None:
    """The vendor's error body as a mapping, or None when there is not one to read.

    ONE PARSE, TWO READERS. `_vendor_error_code` and `_vendor_error_message` used to be
    one function because only one field was admitted; now that two are, parsing twice
    would mean four "this body is not what the schema says" branches in two places that
    have to agree, and a second `response.json()` over the same bytes on every failed
    request. The malformed shapes are decided here, once — no body, not JSON at all
    (an edge's HTML page in front of the vendor), or JSON that is not an object.
    """
    if not response.content:
        return None
    try:
        payload = response.json()
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def _vendor_error_code(envelope: dict[str, Any] | None) -> int | None:
    """The integer out of the vendor's error envelope.

    Their 4xx/5xx body is `{"error": <int>, "message": "<human text>"}` — declared
    `required: [error, message]` with `error` as `type: integer, format: int32`
    (VERIFIED-VENDOR-DOCS: `bolna-findings/mirror/pages/api-reference/errors.md:26-33`,
    schema at `api-reference/calls/make.md:229-239`).

    It is the vendor's own identifier for the refusal, so "every dial is failing" becomes
    a value to quote at their support desk rather than a shrug. It is admitted only when
    it really is an `int` inside the int32 range the schema declares — a bound that
    structurally cannot hold an E.164 number, since `919876543210` is two orders of
    magnitude past int32's ceiling — so this field cannot quietly become a PII channel if
    the vendor widens it later. `bool` is excluded explicitly because in Python it *is*
    an `int`, and `{"error": true}` is not a code.
    """
    if envelope is None:
        return None
    value = envelope.get("error")
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if -_INT32_MAX - 1 <= value <= _INT32_MAX else None


#: A vendor refusal code is admitted only in this shape: lower-case words and underscores,
#: which structurally cannot carry a phone number, a name or a sentence.
_VENDOR_CODE_RE: Final = re.compile(r"[a-z][a-z0-9_]{0,63}")
#: A request field name as a refusal names it (`speed`, `pronunciationDictId`, `voice.surfaces`).
_VENDOR_FIELD_RE: Final = re.compile(r"[A-Za-z][A-Za-z0-9_.]{0,63}")

#: The `reason` words ThinnestAI documents on a `402 insufficient_balance` from `POST /calls`
#: (thinnest-findings/mirror/snapshots/2026-10-08/pages/api-reference/errors.md:56-59). Any
#: other value is dropped rather than logged.
INSUFFICIENT_BALANCE_REASONS: Final = frozenset(
    {
        "no balance",
        "trial spent",
        "overdrawn",
        "too many calls",
        "balance unknown",
        "retry buffer",
    }
)


def _vendor_error_name(envelope: dict[str, Any] | None) -> str | None:
    """The string `code` of a `{error, code}` envelope (ThinnestAI, errors.md:9-37), or None.

    Bolna's `error` was an integer and other vendors send an object, so only an envelope whose
    `code` is a
    short identifier is read: a vendor that never sends one is unchanged.
    """
    if envelope is None:
        return None
    code = envelope.get("code")
    return code if isinstance(code, str) and _VENDOR_CODE_RE.fullmatch(code) else None


def _vendor_error_field(envelope: dict[str, Any] | None) -> str | None:
    """The `field` a ThinnestAI `validation_failed` refusal names (snapshots/2026-10-13/
    pages/api-reference/bring-your-own-keys.md:390-391), when it is a short identifier."""
    field = envelope.get("field") if envelope is not None else None
    return field if isinstance(field, str) and _VENDOR_FIELD_RE.fullmatch(field) else None


def _vendor_reason(envelope: dict[str, Any] | None) -> str | None:
    """The documented `reason` of a 402, or None."""
    reason = envelope.get("reason") if envelope is not None else None
    return reason if isinstance(reason, str) and reason in INSUFFICIENT_BALANCE_REASONS else None


def _vendor_error_message(envelope: dict[str, Any] | None) -> str | None:
    """The human half of the envelope, bounded and redacted — never the raw string.

    **THIS FUNCTION USED NOT TO EXIST, AND ITS DOCSTRING SAID `message` MUST NEVER LEAVE
    THE PARSER.** The production line that changed the reading, 10 Sep 2026 23:22:54:
    an operator pressed Publish, `POST /v2/agent` came back `400`, and the record was
    `engine_error status=400 route=/v2/agent vendor_error=null` beside a client-facing
    "The voice platform could not complete this operation." A 400 is not 401 — the key
    authenticated and the vendor refused the PAYLOAD — and we had thrown away the only
    sentence that says which field of it. There is no runbook page for that; there is
    only a shell and a guess.

    WHY THE OLD ARGUMENT WAS SOUND AND STILL TOO WIDE. It ran: the message is the vendor
    quoting our request back at us, their own worked examples for `POST /call` are
    `agent_id is required` and `recipient_phone_number is required`
    (`bolna-findings/mirror/pages/api-reference/calls/make.md:62-63`), and the field being
    complained about on that route IS a caller's phone number. All true — of `/call`. It
    is not true of `/v2/agent`, whose payload is prompts, model config and voice ids. But
    a PER-ROUTE ALLOWLIST is the wrong answer to that, and deliberately not what is built
    here: the vendor writes the string, so a "safe" route is only safe until they echo
    something else into it, and the person who adds route number six to the list a year
    from now inherits a promise nobody can keep.

    WHAT IS BUILT INSTEAD IS THE MECHANISM THIS REPO ALREADY HAS FOR EXACTLY THIS.
    `core.logging`'s own docstring names the case — "`redact_text()` — a value-level
    scrubber for the places where free text is unavoidable (an upstream error string that
    may quote a payload)" — and it is what every log extra, every rendered message and
    `alert()`'s body already pass through. So the message is admitted the way the integer
    is: only in a form we bound.

    THREE BOUNDS, IN THIS ORDER, AND NONE OF THEM DEPENDS ON THE ROUTE.

    1. **Read at most `_VENDOR_MESSAGE_READ_LIMIT`**, so an edge's HTML page cannot make
       us regex a megabyte per failure.
    2. **Non-printable-ASCII runs become a marker** (`_NON_PRINTABLE_RE`). This is the
       bound that answers `redact_exception`'s objection — that a redactor cannot
       recognise a name or a Telugu sentence — for the one data class this product holds
       in bulk. It is structural, like the int32 ceiling, not a judgement about a route.
    3. **`redact_text`**, which masks E.164-shaped digit runs and email addresses and
       caps the result at 200 characters. The cap is measured AFTER masking, and the read
       limit is wider than the cap, so no digit run can be cut in half by either bound and
       surface as a partial number: what a truncation removes was never shown at all.

    WHAT SURVIVES THE THREE IS STILL NOT PROVEN CLEAN, and that is stated rather than
    hidden: an English personal name inside a vendor error message would pass all three.
    That is a real residue, and it is accepted here on the same asymmetry the `error`
    field was accepted on — bounded exposure of a string the vendor wrote about OUR
    request, against a refusal an operator cannot diagnose at all. It is accepted for the
    LOG only. It reaches no client: see `EngineRejectedError.__init__` for why `detail`
    stays generic.
    """
    if envelope is None:
        return None
    # `message`, or ThinnestAI's `error` sentence when the body is their documented
    # `{error, code}` envelope (`api-reference/actions/create-action.md` `Error`). Their
    # `code` names only the class (`validation_failed`); the sentence is what says which
    # field broke which rule, and without it a 400 cannot be diagnosed. Requiring a string
    # `code` beside it keeps a body that is not the vendor's (an edge page) from being read.
    raw = envelope.get("message")
    if not isinstance(raw, str) and isinstance(envelope.get("code"), str):
        raw = envelope.get("error")
    if not isinstance(raw, str):
        return None
    printable = _NON_PRINTABLE_RE.sub(_NON_PRINTABLE, raw[:_VENDOR_MESSAGE_READ_LIMIT])
    redacted = redact_text(printable).strip()
    # An envelope carrying `"message": "   "` has told us nothing, and a log key whose
    # value is an empty string reads like a bug in the reader rather than like silence
    # from the vendor. `None` is the same shape the other three malformed cases produce.
    return redacted or None


def _retry_after_seconds(response: httpx.Response) -> float | None:
    """`Retry-After` in delay-seconds form. The HTTP-date form is not parsed on
    purpose: a clock-skewed date is worse than no hint, and the fallback is a sane
    backoff either way."""
    raw = response.headers.get("retry-after")
    if raw is None:
        return None
    try:
        seconds = float(raw.strip())
    except ValueError:
        return None
    return seconds if seconds >= 0 else None


def _throttle_details(response: httpx.Response) -> tuple[str | None, float | None]:
    """`(limitType, retryAfter)` from a 429's error envelope, either one None when absent.

    ThinnestAI names the limit in the envelope's `code`; the older shape is
    `{"error": {"details": {"limitType": "cps", "retryAfter": 1}}}`. Bolna puts
    `retry_after_seconds` at the top level while a number just bought is being activated
    (`bolna-findings/snapshots/2026-12-02/pages/docs/api-reference/calls/make.md`). Anything
    else is no information, and the ladder falls back to the header and its own backoff.
    """
    envelope = _error_envelope(response)
    stated = envelope.get("retry_after_seconds") if envelope is not None else None
    if isinstance(stated, int | float) and not isinstance(stated, bool) and stated >= 0:
        return None, float(stated)
    name = _vendor_error_name(envelope)
    if name is not None:
        # ThinnestAI: the code names the limit, and the wait is the `Retry-After` header.
        return (name if name in _THINNEST_LINE_LIMIT_CODES else CPS_LIMIT_TYPE), None
    error = envelope.get("error") if envelope is not None else None
    details = error.get("details") if isinstance(error, dict) else None
    if not isinstance(details, dict):
        return None, None
    limit_type = details.get("limitType")
    retry_after = details.get("retryAfter")
    seconds = (
        float(retry_after)
        if isinstance(retry_after, int | float)
        and not isinstance(retry_after, bool)
        and retry_after >= 0
        else None
    )
    return (limit_type if isinstance(limit_type, str) else None), seconds


def _limit_extra(response: httpx.Response) -> dict[str, Any]:
    """ThinnestAI's `limit` object as log fields — which limit and its size — or nothing.
    Integers and a short identifier only (errors.md:39-54)."""
    envelope = _error_envelope(response)
    limit = envelope.get("limit") if envelope is not None else None
    if not isinstance(limit, dict):
        return {}
    name = limit.get("name")
    out: dict[str, Any] = {}
    if isinstance(name, str) and _VENDOR_CODE_RE.fullmatch(name):
        out["limit"] = name
    for key, field_name in (
        ("perMinute", "limit_per_minute"),
        ("max", "limit_max"),
        ("windowSeconds", "limit_window_s"),
    ):
        value = limit.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            out[field_name] = value
    return out


def throttle_delay_s(
    attempt: int,
    retry_after: float | None,
    *,
    rand: Callable[[], float] = random.random,
) -> float:
    """How long to wait before retry `attempt` (0-based). Never zero-variance.

    `rand` is injected so the jitter is assertable in a test — an un-jittered backoff
    passes every "does it retry" test ever written and still takes the platform down.
    """
    if retry_after is not None:
        # Their number is a FLOOR. Jitter goes on top so we do not all wake together
        # at exactly the moment they told everyone to wake.
        return retry_after + THROTTLE_BASE_S * rand()
    # Full jitter over an exponentially growing ceiling: the delay is uniform in
    # [0, capped], so two workers throttled in the same second do not wake in the same
    # second. A fixed backoff would just move the herd, not disperse it.
    capped = min(THROTTLE_BASE_S * (2.0**attempt), THROTTLE_MAX_SLEEP_S)
    return capped * rand()


#: A path segment that RFC 3986 §5.2.4 removes or climbs out of, raw or percent-encoded.
#: httpx applies that removal when it builds the URL, so `/contacts/{id}` with an id of
#: `../agents/x` would be sent as `DELETE /agents/x`.
_DOT_SEGMENTS: Final = frozenset({".", "..", "%2e", "%2e%2e", ".%2e", "%2e."})
#: Characters that end or re-root a path, or that a server may read as a separator.
_PATH_BREAKERS: Final = re.compile(r"[?#\\\x00-\x20\x7f]")


def assert_safe_vendor_path(path: str) -> None:
    """Refuse a vendor path whose interpolated ids could reach another endpoint.

    Every adapter fills ids into its path template (`/agents/{ref}`, `/contacts/{id}`), and
    the ids come from our rows or from the vendor's own answers. Checked once here, for every
    adapter, rather than at each of the many call sites: a dot segment, a query or fragment
    marker, a backslash or a control character in a filled path is never a real id, and is
    exactly what an id would need to carry to turn one route into another (OWASP API Security
    Top 10 2023, API10 "Unsafe Consumption of APIs").
    """
    # An absolute URL is a link the vendor issued (a recording), whose host and path are the
    # vendor's to choose; its signed query is not a defect, so only the path is judged.
    # Cut by hand rather than parsed: `httpx.URL` raises on a malformed vendor string, and
    # `urlsplit` silently drops tabs and newlines, which are what this check looks for.
    target = path
    if "://" in path:
        after_host = path.split("://", 1)[1].partition("/")[2]
        target = "/" + after_host.split("?", 1)[0].split("#", 1)[0]
    if _PATH_BREAKERS.search(target) or any(
        segment.lower() in _DOT_SEGMENTS for segment in target.split("/")
    ):
        raise ProblemError(
            kind="internal",
            code="engine_path_refused",
            title="Calevate stopped a voice platform call before it went out",
            detail="A stored id was not one the voice platform could have issued.",
            failure_stage="CORE_LOGIC",
            remediation="Check the stored ids for this object; nothing was sent.",
        )


async def _vendor_response(
    client: httpx.AsyncClient,
    method: str,
    path: str,
    *,
    engine: str,
    route: str,
    absent_is_success: bool,
    extra_refused_statuses: frozenset[int],
    max_bytes: int = VENDOR_RESPONSE_MAX_BYTES,
    **kwargs: Any,
) -> httpx.Response | None:
    """The throttle ladder and every refusal rung of `vendor_request`, shared with
    `vendor_audio_request`; None when an absent object is the caller's success."""
    assert_safe_vendor_path(path)
    for attempt in range(THROTTLE_MAX_ATTEMPTS):
        try:
            capped = await read_capped(
                client, client.build_request(method, path, **kwargs), max_bytes=max_bytes
            )
        except httpx.HTTPError as exc:
            # Counted BEFORE it is raised. "The vendor did not answer" is half of
            # OPERATIONS §4's engine-spike alarm, and it is the half a TOTAL outage
            # produces — a platform that is entirely down refuses the connection rather
            # than answering 502, so a strict 5xx reading is silent through the worst
            # case. `engine/health.py` argues the pairing; `record_engine_failure` never
            # raises, so a database hiccup here cannot replace the vendor's error with
            # ours. Counting lives HERE, in the one shared ladder, because it is the one
            # place both adapters pass through — which is the whole point of D-240.
            await record_engine_failure(
                engine, kind="unreachable", route=route, error=type(exc).__name__
            )
            # The route template and the transport error's class, never the URL (it carries
            # ids) or the message: enough to tell a slow reply (ReadTimeout) from a refused
            # connection (ConnectError) after the fact.
            log.warning(
                "engine_unreachable",
                extra={"engine": engine, "route": route, "error": type(exc).__name__},
            )
            raise unreachable_error(exc) from exc
        response = capped.response
        if capped.overflowed:
            # Refused rather than truncated: a cut JSON document either fails to parse or,
            # worse, parses as a shorter list than the vendor sent.
            log.warning(
                "engine_response_too_large",
                extra={"engine": engine, "route": route, "status": response.status_code},
            )
            raise unreadable_problem()
        if response.status_code != THROTTLE_STATUS:
            break
        limit_type, body_retry_after = _throttle_details(response)
        if is_line_limit(limit_type):
            # Lines free up when a call ends, not within this ladder's few seconds.
            break
        header_retry_after = _retry_after_seconds(response)
        retry_after = header_retry_after if header_retry_after is not None else body_retry_after
        last_attempt = attempt == THROTTLE_MAX_ATTEMPTS - 1
        if last_attempt or (retry_after is not None and retry_after > THROTTLE_MAX_SLEEP_S):
            break
        log.warning(
            "engine_throttled", extra={"engine": engine, "route": route, "attempt": attempt + 1}
        )
        await asyncio.sleep(throttle_delay_s(attempt, retry_after))

    # Any answer of the vendor's own, a refusal included, ends a run of failures; a 5xx is a
    # failure and a redirect is an intermediary speaking, not the vendor (see below).
    if response.status_code < 300 or 400 <= response.status_code < 500:
        await record_answer(engine)

    if response.status_code == THROTTLE_STATUS:
        limit_type = _throttle_details(response)[0]
        if limit_type == THINNEST_NUMBER_DAILY_LIMIT:
            log.warning("engine_number_daily_limit", extra={"engine": engine, "route": route})
            await _alert_number_daily_limit(engine=engine, number_ref=_calling_number_ref(kwargs))
            raise number_daily_limit_error(_retry_after_seconds(response))
        if is_line_limit(limit_type):
            log.warning("carrier_lines_busy", extra={"engine": engine, "route": route})
            raise lines_busy_error()
        # Distinct from `engine_rejected` on purpose. A throttle says nothing about
        # the request — so on the campaign path it must not burn a contact's retry
        # budget for a reason that has nothing to do with the contact. `transient`
        # is the ladder rung that means "identical retry can work" (503, retryable),
        # and `apps.workers.pipeline.TRANSIENT_ENGINE_CODES` reads exactly this code.
        # The remediation is what a person pressing a button can do: nothing retries a
        # button press for them.
        log.warning(
            "engine_throttle_exhausted",
            extra={"engine": engine, "route": route, **_limit_extra(response)},
        )
        header_after = _retry_after_seconds(response)
        raise EngineRateLimitedError(
            retry_after_s=(
                header_after if header_after is not None else _throttle_details(response)[1]
            ),
            scope=_throttle_scope(_vendor_error_name(_error_envelope(response))),
        )
    if 300 <= response.status_code < 400:
        # **A REDIRECT IS NOT AN ANSWER, AND UNTIL THIS RUNG EXISTED IT WAS A SUCCESS.**
        # Neither adapter passes `follow_redirects` (httpx defaults it to False), so a 3xx
        # arrives here as a response with a `Location` header and, usually, no body — and
        # every branch below reads "not >= 400" as "the vendor did what we asked". Measured
        # rather than reasoned: a 302 on `GET /v2/agent/{id}` produced an `AgentSnapshot`
        # with every `*_readable` False (a drift sweep that records `unreadable` forever
        # instead of an error), a 302 on `PUT` reported a publish that wrote nothing, and a
        # 302 on `GET /agent/{id}/execution/{id}` produced `engine_call_id=''`,
        # `status='failed'`, no cost and no transcript — VERBATIM the invented answer this
        # module's own docstring says the shared ladder exists to prevent, reached by a
        # status no clause covered.
        #
        # NOT FOLLOWED, and that is the decision rather than the easy fix. A 307/308
        # re-sends the BODY, so following one on `POST /call` is how one contact is dialled
        # twice by an edge misconfiguration nobody deployed; a cross-host redirect makes
        # httpx strip the `Authorization` header, so what we would follow it with is an
        # unauthenticated request; and `tests/crm_audit_test.py` already settles the
        # doctrine for outbound calls in this tree — "a 3xx is a failure, not a delivery".
        # Our base URLs are exact API roots the adapter pins, so a redirect off one is an
        # edge, a proxy or a moved API — an operator's problem, and one they can only act
        # on if it is reported.
        #
        # `engine_bad_response` rather than a code of its own: to every caller this is the
        # same fact as a 200 carrying a WAF challenge — the vendor answered, and the answer
        # is not one we can use — and the rung below already has that name, that kind and
        # that alarm index row. `record_engine_failure` is deliberately NOT called, for the
        # same reason it is not called on that rung: the health counter is the "is the
        # VENDOR broken" signal, and an intermediary answering 302 is not evidence about
        # the vendor's own health.
        log.warning(
            "engine_redirect_response",
            extra={"engine": engine, "status": response.status_code, "route": route},
        )
        raise unreadable_problem()
    if (
        absent_is_success
        and response.status_code == 404
        and _vendor_error_name(_error_envelope(response)) not in SCOPE_NOT_FOUND_CODES
    ):
        # NOT a swallowed error: the caller declared that an absent object satisfies
        # it. Logged at info so a compensation that found nothing to compensate is
        # still legible in the record — `delete_agent`'s caller is an orphan
        # reclaimer, and "there was no orphan" is a fact worth having.
        log.info("engine_delete_already_absent", extra={"engine": engine, "route": route})
        return None
    if response.status_code >= 400:
        # Never echo a vendor error body to a CLIENT — it is not user-safe, it is not our
        # vocabulary, and vendor error bodies quote the request (hard rule 6:
        # `tests/engine_audit_test.py` drives a 400 whose body carries a caller's number).
        #
        # THE OPERATOR LOG IS A DIFFERENT AUDIENCE AND USED TO GET THE SAME NOTHING. A
        # line reading `engine_error status=400 route=/call` says the vendor refused and
        # withholds the only facts that distinguish "our agent id is stale" from "our key
        # was revoked" — the vendor's own numeric code and the sentence beside it, both of
        # which their envelope always carries and both of which we were parsing past.
        # `_vendor_error_code` and `_vendor_error_message` are where the bounds that keep
        # each of them hard-rule-6-safe are argued; neither reaches the client body.
        #
        # `vendor_message` is NOT a key `REDACT_KEYS` matches, and that is deliberate
        # rather than lucky: a key containing `text`, `body` or `payload` would be
        # replaced wholesale by the formatter and this would have been an elaborate way
        # to log `[redacted]`. The value is redacted at the source instead, so it is safe
        # in `caplog.records` too — where the formatter has not run yet, and where
        # `tests/vendor_error_message_test.py` reads it precisely because an assertion
        # that only held after formatting would pass on a raw `log.warning` here.
        envelope = _error_envelope(response)
        vendor_error = _vendor_error_code(envelope)
        vendor_code = _vendor_error_name(envelope)
        vendor_reason = _vendor_reason(envelope)
        log.warning(
            "engine_error",
            extra={
                "engine": engine,
                # GET and PATCH share a route template (`/webhooks/{id}`), so the method is
                # what tells a failed read from a refused change.
                "method": method.upper(),
                "status": response.status_code,
                "route": route,
                "vendor_error": vendor_error,
                "vendor_code": vendor_code,
                "vendor_reason": vendor_reason,
                "vendor_message": _vendor_error_message(envelope),
            },
        )
        if response.status_code >= 500:
            # 5xx only: a 4xx is US getting the request wrong, and counting it would
            # page an operator for a bug no vendor can fix. The 429 rung above returns
            # before reaching here, deliberately — a throttle is the vendor working as
            # designed and has its own ladder (D-204).
            await record_engine_failure(
                engine, kind="server_error", route=route, error=f"HTTP {response.status_code}"
            )
        raise EngineRejectedError(
            status=response.status_code,
            vendor_error=vendor_error,
            refused_statuses=REQUEST_REFUSED_STATUSES | extra_refused_statuses,
            vendor_code=vendor_code,
            vendor_reason=vendor_reason,
            vendor_field=_vendor_error_field(envelope),
        )
    return response


async def vendor_request(
    client: httpx.AsyncClient,
    method: str,
    path: str,
    *,
    engine: str,
    route: str,
    absent_is_success: bool = False,
    extra_refused_statuses: frozenset[int] = frozenset(),
    parse_float: Callable[[str], Any] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """One vendor round trip, with the throttle ladder and the error normalization.

    `route` is the path TEMPLATE (`/Account/{auth_id}/numbers/{number}/application`) and is
    the only form of the path any log line here carries. The concrete `path` holds whatever
    the caller interpolated into it — a phone number on the carrier's number-binding routes,
    the account's auth id on every carrier route — and a log record is read raw by `caplog`,
    by any handler that is not our formatter, and by Sentry's breadcrumbs, so redacting it at
    format time is not enough (hard rule 6). It is required, not defaulted to `path`, so a
    new call site cannot log a concrete path by omission.

    `extra_refused_statuses` widens `REQUEST_REFUSED_STATUSES` for ONE call site, and only
    with a status that vendor's own documentation defines as a refusal of that request
    (ThinnestAI's `402` and `409`). The default set is unchanged
    for every other caller.

    `parse_float` is handed to `json.loads` for the success body, so a caller reading money
    can take every JSON number as `Decimal` and never pass it through a binary float.

    `absent_is_success` exists for `delete_agent` and for nothing else: the Protocol
    makes delete IDEMPOTENT, so "the object you asked me to remove is not here" is
    that method's postcondition rather than a failure. It is opt-in per call site
    because on every OTHER route a 404 is a real defect — `get_agent` raising on an
    unknown ref is a contract clause, and a path we got wrong 404s exactly the same
    way, which is how a wrong path gets FOUND.

    `client` is the adapter's own, already carrying its base URL, its credential and any
    version pin. This function never builds one, so it holds no vendor specifics and an
    adapter that has no credential still refuses in its own `_http()` before we are
    reached.
    """
    response = await _vendor_response(
        client,
        method,
        path,
        engine=engine,
        route=route,
        absent_is_success=absent_is_success,
        extra_refused_statuses=extra_refused_statuses,
        **kwargs,
    )
    if response is None:
        return {}
    if not response.content:
        # A successful DELETE may answer 204/empty. `response.json()` raises on an
        # empty body, and a delete that "failed" only because the vendor said
        # nothing is the worst possible lie on this particular path.
        return {}
    try:
        payload = json.loads(response.content, parse_float=parse_float)
    except ValueError:
        # A 2xx WITH A NON-JSON BODY (P2.2). The `>= 400` branch above raises first,
        # so what reaches here is a success status carrying something that is not
        # JSON: a WAF challenge, a proxy interstitial, a CDN maintenance page. Those
        # are the ordinary failure modes of an API behind an edge, and they are
        # indistinguishable from a real answer until the parse fails.
        #
        # `json.JSONDecodeError` is a `ValueError` — NOT a `ProblemError` and NOT an
        # `httpx.HTTPError` — so it is caught by nothing above.
        #
        # RAISED, never `{}`. An empty dict flows on to callers that read fields out of
        # it and fail somewhere further from the cause — and on `get_execution` it does
        # not fail at all: it produces a snapshot naming no call, priced at nothing, with
        # no transcript, which the pipeline writes as a failed call and the reconciliation
        # poller reads as settled forever. That was `cartesia._request`'s behaviour and
        # it is why this ladder is shared rather than described (D-240).
        log.warning(
            "engine_non_json_success",
            extra={"engine": engine, "status": response.status_code, "route": route},
        )
        raise unreadable_problem() from None
    return payload if isinstance(payload, dict) else {"data": payload}


#: The most audio one vendor answer may carry. A spoken preview line is tens of kilobytes;
#: ten megabytes is the vendor's own ceiling on a clone's source recording.
AUDIO_MAX_BYTES: Final = 10 * 1024 * 1024


async def vendor_audio_request(
    client: httpx.AsyncClient,
    method: str,
    path: str,
    *,
    engine: str,
    route: str,
    **kwargs: Any,
) -> tuple[bytes, str]:
    """`vendor_request` for a route that answers with audio rather than JSON: the bytes and
    their content type. A success that is not audio, or is empty or oversized, is refused as
    `engine_bad_response`, never handed on as a recording."""
    response = await _vendor_response(
        client,
        method,
        path,
        engine=engine,
        route=route,
        absent_is_success=False,
        extra_refused_statuses=frozenset(),
        max_bytes=AUDIO_MAX_BYTES,
        **kwargs,
    )
    content_type = (
        ("" if response is None else response.headers.get("content-type", "").split(";")[0])
        .strip()
        .lower()
    )
    body = b"" if response is None else response.content
    if not content_type.startswith("audio/") or not body or len(body) > AUDIO_MAX_BYTES:
        log.warning(
            "engine_audio_unusable",
            extra={"engine": engine, "route": route, "bytes": len(body)},
        )
        raise unreadable_problem()
    return body, content_type


__all__ = [
    "AUDIO_MAX_BYTES",
    "CPS_LIMIT_TYPE",
    "ENGINE_UNREACHABLE_CODE",
    "INSUFFICIENT_BALANCE_REASONS",
    "LINES_BUSY_CODE",
    "NUMBER_DAILY_LIMIT_CODE",
    "RECIPIENT_OPTED_OUT_CODE",
    "REQUEST_REFUSED_STATUSES",
    "REQUEST_TIMEOUT_S",
    "SCOPE_NOT_FOUND_CODES",
    "THROTTLE_BASE_S",
    "THROTTLE_MAX_ATTEMPTS",
    "THROTTLE_MAX_SLEEP_S",
    "THROTTLE_STATUS",
    "VENDOR_RESPONSE_MAX_BYTES",
    "EngineNumberDailyLimitError",
    "EngineRateLimitedError",
    "EngineRejectedError",
    "ThrottleScope",
    "assert_safe_vendor_path",
    "lines_busy_error",
    "number_daily_limit_error",
    "recipient_opted_out_error",
    "request_never_sent",
    "throttle_delay_s",
    "unreachable_error",
    "unreadable_answer",
    "unreadable_problem",
    "vendor_audio_request",
    "vendor_request",
]

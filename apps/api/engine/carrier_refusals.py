"""The phone company's refusals of a dial that name a cause, in our words, and the hold one of
them puts on a business's outbound calls.

Plivo's Make Call refuses an Indian dial with `400` for three causes that are about OUR set-up,
not the person being rung, and with `403` when every line the account may hold is in use
(VERIFIED-VENDOR-DOCS, read 11 Dec 2026: `https://www.plivo.com/docs/voice/api/calls.md`, India
errors; `https://www.plivo.com/docs/voice/concepts/account-limits.md`, concurrency):

* `403 {"error": "Concurrency Limit Breached"}`, or `Series Concurrency Limit Breached for 91140`
  / `91160` for the per-series pool: `carrier_lines_busy`, the same transient refusal our own
  line count raises, so a campaign contact waits for a line and keeps its attempt. Any other 403
  (the account's IP allowlist) stays `engine_rejected`, which an operator hears about.
* `from parameter is invalid. +91... is not associated with your account`: the caller id is not
  a number rented on the account.
* `... cannot place calls as its compliance application is not in 'accepted' status`.
* `... cannot place calls as its compliance application is 'suspended'`: the business's
  compliance id is barred after UCC complaints (`voice/concepts/ucc-management`, read 18 Dec
  2026: suspended on day 8, revoked for good on day 24 if still unanswered), so the business
  dials nothing more from its own numbers on this carrier until an operator clears it.

None of the three 400s is the person's doing, so none spends a campaign contact's attempt
(`agents.service.DIAL_NOT_PLACED_CODES`). The sentence is matched, never stored or logged: it
quotes the caller id.

THE HOLD IS THE BUSINESS'S OWN APPLICATION ROW (`number_applications`, account `plivo`) set to
`suspended`, the status the application poller already records when Plivo reports one, rather
than a second flag beside it. The poller does not lift it on its own (`check_papers`'
`keep_suspension`): an operator does, with Check or by recording the application by hand on the
client's New numbers page, once its complaints are answered.
"""

from __future__ import annotations

from typing import Any, Final
from uuid import UUID

from sqlalchemy import text

from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.db.base import uuid7
from apps.api.db.session import joined_tenant_session, tenant_session
from apps.api.engine.acting import acting_engine_name
from apps.api.engine.vendor_http import lines_busy_error

log = get_logger(__name__)

NUMBER_NOT_ON_ACCOUNT: Final = "carrier_number_not_on_account"
NUMBER_PAPERS_NOT_ACCEPTED: Final = "carrier_number_papers_not_accepted"
NUMBER_PAPERS_SUSPENDED: Final = "carrier_number_papers_suspended"

#: Dials refused for our set-up at the phone company: nothing rang, and not the person's doing.
SETUP_REFUSAL_CODES: Final = frozenset(
    {NUMBER_NOT_ON_ACCOUNT, NUMBER_PAPERS_NOT_ACCEPTED, NUMBER_PAPERS_SUSPENDED}
)

#: Lower-cased pieces of Plivo's `error` sentence, each naming one refusal. The suspended one is
#: asked first: it is the more specific of the two compliance sentences.
_PLIVO_400_PHRASES: Final[tuple[tuple[str, str], ...]] = (
    ("compliance application is 'suspended'", NUMBER_PAPERS_SUSPENDED),
    ("compliance application is not in 'accepted' status", NUMBER_PAPERS_NOT_ACCEPTED),
    ("is not associated with your account", NUMBER_NOT_ON_ACCOUNT),
)
#: In both the account-wide and the per-series line-limit sentences.
_PLIVO_LINES_PHRASE: Final = "concurrency limit breached"

_WORDS: Final[dict[str, tuple[str, str, str]]] = {
    NUMBER_NOT_ON_ACCOUNT: (
        "This number cannot call out",
        "The phone company does not have this number on our account, so nobody was called.",
        "We have been told and are fixing it.",
    ),
    NUMBER_PAPERS_NOT_ACCEPTED: (
        "This number cannot call out yet",
        "The phone company has not approved this number's business papers yet, so nobody was "
        "called.",
        "We have been told. Calls start once it is approved.",
    ),
    NUMBER_PAPERS_SUSPENDED: (
        "Calls from this number are stopped",
        "The phone company has stopped calls from this business's numbers after complaints, so "
        "nobody was called.",
        "We have been told and will be in touch.",
    ),
}

#: What an operator reads and does, per refusal. No number and no client name (hard rule 6).
_ALARM_DETAIL: Final[dict[str, str]] = {
    NUMBER_NOT_ON_ACCOUNT: "Plivo refused a dial because its caller id is not a number rented on "
    "our Plivo account. Every dial from that number fails until it is rented there again or the "
    "agent or campaign is given another number (runbook: carriers, Plivo).",
    NUMBER_PAPERS_NOT_ACCEPTED: "Plivo refused a dial because the caller id's compliance "
    "application is not accepted. Check the client's application on the New numbers page and in "
    "Plivo's console (runbook: carriers, Plivo).",
    NUMBER_PAPERS_SUSPENDED: "Plivo refused a dial because the business's compliance application "
    "is suspended after UCC complaints. Its outbound calls on Plivo are held. Answer the "
    "complaints in Plivo's UCC dashboard, then clear the hold with Check on the client's New "
    "numbers page (runbook: carriers, Plivo).",
}


def setup_refusal(code: str) -> ProblemError:
    title, detail, remediation = _WORDS[code]
    return ProblemError(
        kind="business_rule",
        code=code,
        title=title,
        detail=detail,
        remediation=remediation,
    )


def plivo_dial_refusal(status: int, envelope: dict[str, Any] | None) -> ProblemError | None:
    """`vendor_http.RefusalReader` for Plivo's Make Call. None leaves the refusal generic."""
    said = envelope.get("error") if envelope is not None else None
    if not isinstance(said, str):
        return None
    words = said.lower()
    if status == 403 and _PLIVO_LINES_PHRASE in words:
        return lines_busy_error()
    if status == 400:
        for phrase, code in _PLIVO_400_PHRASES:
            if phrase in words:
                return setup_refusal(code)
    return None


#: A client's papers or number refused for belonging to another sub-account (D-1126). Plivo's
#: sentences (`https://www.plivo.com/docs/numbers/compliance.md`, Error Handling;
#: `numbers/account-phone-numbers.md`, Update errors; `numbers/phone-numbers.md`, Buy errors;
#: read 11 Dec 2026), matched lower-cased, most specific first.
PAPERS_OTHER_ACCOUNT: Final = "carrier_papers_other_account"
NUMBER_TIED_TO_ACCOUNT: Final = "carrier_number_tied_to_account"
ACCOUNT_MISSING: Final = "carrier_account_missing"
#: Bought, and not usable: Plivo answered `pending` (`PlivoCarrier.buy`).
NUMBER_NOT_ACTIVE: Final = "carrier_number_not_active"
_PLIVO_ACCOUNT_PHRASES: Final[tuple[tuple[str, str], ...]] = (
    ("which was filed for its sub-account", NUMBER_TIED_TO_ACCOUNT),
    ("was filed for another sub-account", PAPERS_OTHER_ACCOUNT),
    ("there is no subaccount with auth_id", ACCOUNT_MISSING),
)
#: Operator-realm words: these are raised on the console's number and papers routes only. No
#: number, no client name, no vendor (they may still reach a client through Pip).
_ACCOUNT_WORDS: Final[dict[str, tuple[str, str]]] = {
    PAPERS_OTHER_ACCOUNT: (
        "These papers belong to another business's account at the phone company, so they "
        "cannot be used for this number. Nothing was changed.",
        "Use this client's own papers from its New numbers page.",
    ),
    NUMBER_TIED_TO_ACCOUNT: (
        "This number is tied to another business's papers at the phone company and cannot "
        "move. Nothing was changed.",
        "Keep it with that business, or release it and rent another for this one.",
    ),
    ACCOUNT_MISSING: (
        "This business's own account at the phone company is gone. Nothing was filed or bought.",
        "Check the client's phone-company account on its New numbers page (runbook: carriers).",
    ),
}


def account_refusal(code: str) -> ProblemError:
    """The refusal for a number or papers that belong to another client's sub-account."""
    detail, remediation = _ACCOUNT_WORDS[code]
    return ProblemError.business_rule(code, detail, remediation=remediation)


def number_not_active() -> ProblemError:
    """The phone company rented a number it will not let anybody use yet."""
    return ProblemError.business_rule(
        NUMBER_NOT_ACTIVE,
        "The phone company has not switched this number on, so it was not taken.",
        remediation="Check the client's documents on New numbers, then pick another number.",
    )


def plivo_papers_refusal(status: int, envelope: dict[str, Any] | None) -> ProblemError | None:
    """`vendor_http.RefusalReader` for buying, moving and filing for a client's sub-account."""
    said = envelope.get("error") if envelope is not None else None
    if status not in (400, 404) or not isinstance(said, str):
        return None
    words = said.lower()
    for phrase, code in _PLIVO_ACCOUNT_PHRASES:
        if phrase in words:
            return account_refusal(code)
    return None


_OWN_NUMBER_SQL: Final = (
    "SELECT EXISTS (SELECT 1 FROM phone_numbers WHERE e164 = :e AND released_at IS NULL)"
)

_HOLD_SQL: Final = (
    "INSERT INTO number_applications (id, tenant_id, account, status, filed_by, attempt, note, "
    "sent_at, checked_at) VALUES (:id, :tid, :account, 'suspended', 'hand', 1, :note, now(), "
    "now()) ON CONFLICT (tenant_id, account) DO UPDATE SET status = 'suspended', "
    "note = EXCLUDED.note, checked_at = now(), updated_at = now()"
)
_HOLD_NOTE: Final = (
    "Suspended at Plivo: a call was refused for it. Clear it once the UCC complaints are answered."
)

_HELD_SQL: Final = (
    "SELECT EXISTS (SELECT 1 FROM number_applications WHERE tenant_id = :tid "
    "AND account = :account AND status = 'suspended') "
    "AND EXISTS (SELECT 1 FROM phone_numbers WHERE e164 = :e AND released_at IS NULL)"
)


async def note_setup_refusal(exc: ProblemError, *, tenant_id: UUID, caller_id: str) -> None:
    """Tell an operator, and hold the business's outbound calls when its papers are suspended.

    Only the business's OWN number holds it: a refusal of one of our shared lines (a trial line)
    is our application's, which no client's row stands for, so it is alarmed and not held."""
    if exc.code not in SETUP_REFUSAL_CODES:
        return
    held = False
    if exc.code == NUMBER_PAPERS_SUSPENDED:
        async with tenant_session(tenant_id) as session:
            if await session.scalar(text(_OWN_NUMBER_SQL), {"e": caller_id}):
                await session.execute(
                    text(_HOLD_SQL),
                    {"id": uuid7(), "tid": tenant_id, "account": "plivo", "note": _HOLD_NOTE},
                )
                held = True
    log.warning(
        "carrier_dial_setup_refused",
        extra={"tenant_id": str(tenant_id), "code": exc.code, "held": held},
    )
    _alarm(exc.code, tenant_id)


def _alarm(code: str, tenant_id: UUID) -> None:
    """One literal per code, so the alarm index's guard can read each one."""
    detail, tenant = _ALARM_DETAIL[code], str(tenant_id)
    if code == NUMBER_PAPERS_SUSPENDED:
        alert("CORE_LOGIC", "carrier_number_papers_suspended", detail=detail, tenant_id=tenant)
    elif code == NUMBER_PAPERS_NOT_ACCEPTED:
        alert("CORE_LOGIC", "carrier_number_papers_not_accepted", detail=detail, tenant_id=tenant)
    else:
        alert("CORE_LOGIC", "carrier_number_not_on_account", detail=detail, tenant_id=tenant)


async def papers_hold(tenant_id: UUID, caller_id: str) -> ProblemError | None:
    """The refusal for a dial from the business's own number while its papers are held."""
    async with joined_tenant_session(tenant_id) as session:
        held = await session.scalar(
            text(_HELD_SQL), {"tid": tenant_id, "account": "plivo", "e": caller_id}
        )
    return setup_refusal(NUMBER_PAPERS_SUSPENDED) if held else None


async def calls_stopped(tenant_id: UUID, caller_id: str) -> ProblemError | None:
    """Why the engine in use places no call from this number while the phone company has stopped
    the business's papers, or None. Asked by business code, which may not name an adapter."""
    # Imported here: the adapter imports this module, and is only wanted when it is in use.
    from apps.api.engine import pipecat

    if acting_engine_name() != pipecat.PipecatEngine.name:
        return None
    return await pipecat.caller_id_held(tenant_id, caller_id)


__all__ = [
    "ACCOUNT_MISSING",
    "NUMBER_NOT_ACTIVE",
    "NUMBER_NOT_ON_ACCOUNT",
    "NUMBER_PAPERS_NOT_ACCEPTED",
    "NUMBER_PAPERS_SUSPENDED",
    "NUMBER_TIED_TO_ACCOUNT",
    "PAPERS_OTHER_ACCOUNT",
    "SETUP_REFUSAL_CODES",
    "account_refusal",
    "calls_stopped",
    "note_setup_refusal",
    "number_not_active",
    "papers_hold",
    "plivo_dial_refusal",
    "plivo_papers_refusal",
    "setup_refusal",
]

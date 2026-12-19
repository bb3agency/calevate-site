"""The work between the presses on a client's way to its new number (D-1117).

- `notify_new_number` (outbox, promised by `campaigns/new_numbers.tell_client`): one email to the
  account's owners and billing address, one item on its bell and, once its template is approved
  and named in the console, one WhatsApp message, about the step the operator
  pressed for. The step is read again when it is sent, so a client that has done it meanwhile is
  not written to.
- `check_number_application_now`: the same reading for one client, at once, when Plivo says one of
  its applications changed. The walk below stays the source of truth: Plivo's word only makes it
  sooner.
- `check_number_applications` (four times an hour): reads each application still being
  decided where it was filed, and once a day each one already decided, because an accepted one can
  be suspended later and its number then stops calling. A client is written to only by the
  answer itself (`new_number_papers._say_what_is_next`). It also promises the filing of a client
  that could be filed and is not.
- `send_number_papers` (outbox, promised by `campaigns/papers_by_itself.owe_papers` when a client
  pays, is verified or sends a certificate asked for): files its papers if every condition
  holds, else does nothing. A filing that does not get through is retried; papers the phone
  company will not take are kept as turned down, for a person (D-1134).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final
from uuid import UUID

from arq import Retry
from sqlalchemy import text
from whyb_shared.backoff import ladder_delay_s

from apps.api.campaigns.new_number_papers import check_papers, marked_tenant, record_refusal
from apps.api.campaigns.new_numbers import Journey, read_journey
from apps.api.campaigns.papers_by_itself import SEND_JOB, file_by_itself, owe_missed_papers
from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import WORKER_MAX_TRIES, job_try
from apps.api.core.settings import get_settings
from apps.api.core.transport import EmailPurpose, get_transport
from apps.api.db.session import admin_session, tenant_session
from apps.api.engine.carrier_refusals import PAPERS_OTHER_ACCOUNT
from apps.api.engine.number_papers import PapersStatus
from apps.api.notifications.preferences import post_bell
from apps.workers.account_closure import account_recipients
from apps.workers.auth_email import CONSOLE_BASE
from apps.workers.email_render import account_reason, product_email
from apps.workers.fleet_walk import WalkBudget, resumed_walk
from apps.workers.whatsapp import WhatsAppMessage, get_whatsapp_transport, resolve_destination

log = get_logger(__name__)

#: Minutes past each IST hour, free of every other walk over all clients.
CHECK_MINUTES: Final = frozenset({3, 14, 30, 52})
_RETRY_S: Final = (60.0, 300.0, 900.0)

#: Each client's applications due a reading: one being decided on every tick, one decided daily.
#: One being sent is left to the press that sends it until it must be over: not arrived yet, it
#: would be read as one the account does not hold, and offered for sending a second time.
_DUE_SQL: Final = (
    "SELECT account, status FROM number_applications WHERE tenant_id = :tid "
    "AND (filed_by <> 'hand' OR vendor_ref IS NOT NULL) "
    "AND (status IN ('submitted', 'unknown') "
    "OR (status = 'sending' AND sent_at < now() - interval '10 minutes') "
    "OR (status IN ('accepted', 'suspended') "
    "AND (checked_at IS NULL OR checked_at < now() - interval '20 hours')))"
)
#: A client's Plivo application that Plivo says has changed: every one we filed or recorded,
#: whatever its last reading, except one never sent or still being sent (left to its press, as
#: above).
_TOLD_SQL: Final = (
    "SELECT account, status FROM number_applications WHERE tenant_id = :tid "
    "AND account = 'plivo' AND (filed_by <> 'hand' OR vendor_ref IS NOT NULL) "
    "AND (status IN ('submitted', 'unknown', 'accepted', 'suspended', 'rejected', 'expired') "
    "OR (status = 'sending' AND sent_at < now() - interval '10 minutes'))"
)
_TURNED_DOWN: Final[frozenset[PapersStatus]] = frozenset({"rejected", "suspended", "expired"})

#: What a client calls each certificate.
CERTIFICATE_WORDS: Final = {
    "gst": "GST certificate",
    "registration": "Certificate of Incorporation or Udyam certificate",
}


def spoken(e164: str) -> str:
    """`+91 80 4567 8901`: as it is read off a page, not as it is dialled."""
    digits = e164.removeprefix("+91")
    if not e164.startswith("+91") or len(digits) != 10:
        return e164
    return f"+91 {digits[:2]} {digits[2:6]} {digits[6:]}"


#: The next step in the WhatsApp template's one slot for it: short, and nothing to fill in.
WHATSAPP_STEP: Final[dict[str, str]] = {
    "business": "Verify your business",
    "certificate": "Send one more certificate",
    "number": "Choose your number",
    "confirm": "Confirm your new number",
    "line": "Choose who answers it",
    "callers": "Send your callers to it",
}


def whatsapp_variables(journey: Journey) -> tuple[str, str]:
    """`owner_whatsapp_templates.json`, `new_number`: the business and its next step. No number."""
    return journey.client, WHATSAPP_STEP[journey.step]


async def _whatsapp(tenant_id: UUID, journey: Journey) -> bool:
    """To an owner who agreed to WhatsApp, once the approved template is named in the console."""
    settings = get_settings()
    template = settings.whatsapp_template_new_number
    if not settings.whatsapp_enabled or not template:
        return False
    async with tenant_session(tenant_id) as session:
        destination = await resolve_destination(session, tenant_id)
    if destination is None or destination.opt_in_at is None:
        return False
    sent = await get_whatsapp_transport().send(
        WhatsAppMessage(
            to_e164=destination.to_e164,
            template=template,
            locale=settings.whatsapp_template_locale,
            variables=whatsapp_variables(journey),
        )
    )
    return sent.delivered


def compose(journey: Journey) -> tuple[str, list[str], str] | None:
    """`(subject, lines, button)` for the client's turn; None when it is not its turn. Short lines,
    no company's name but ours."""
    number = spoken(journey.new_numbers[0].e164) if journey.new_numbers else ""
    keep = "Your number now keeps working until the new one is ready."
    match journey.step:
        case "business":
            lines = ["Your business needs a new phone number, rented in its own name."]
            if journey.old_numbers:
                lines.append(keep)
            lines.append("To start, we have to check your business.")
            return "Your business needs a new phone number", lines, "Start"
        case "certificate":
            assert journey.task is not None and journey.task.certificate_wanted is not None
            paper = CERTIFICATE_WORDS[journey.task.certificate_wanted]
            return (
                "One more paper for your phone number",
                [f"To rent your new number we need your {paper}.", "A clear PDF is best."],
                "Send it",
            )
        case "number" if journey.buys_for_itself:
            lines = ["Your business is approved for a phone number.", "Choose the one you want."]
            if journey.old_numbers:
                lines.append(keep)
            return "Choose your phone number", lines, "Choose a number"
        case "confirm":
            lines = [
                f"Your new number is {number}.",
                "Confirm it, so your agents may call from it.",
            ]
            if journey.old_numbers:
                lines.append("Keep giving people your old number until we write again.")
            return "Your new phone number is here", lines, "Confirm it"
        case "line":
            return (
                "Choose who answers your new number",
                [f"Nobody answers {number} yet."],
                "Choose who answers",
            )
        case "callers":
            return (
                "Your new number is answering",
                [
                    f"{number} is answering calls.",
                    "Point your existing number and your listings to it, then tell us. Your old "
                    "number stops after that.",
                ],
                "Move your callers",
            )
        case _:
            return None


async def notify_new_number(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    tenant_id = UUID(str(payload["tenant_id"]))
    async with tenant_session(tenant_id) as session:
        journey = await read_journey(session, tenant_id=tenant_id)
        composed = compose(journey) if journey.step == payload["step"] else None
        if composed is None:
            return "superseded"
        subject, lines, button = composed
        task = journey.task
        assert task is not None and task.told_at is not None
        await post_bell(
            session,
            tenant_id=tenant_id,
            kind="numbers",
            dedupe_key=f"new-number:{journey.step}:{task.told_at.isoformat()}",
            title=subject,
            detail=task.ask_note,
            href="/phone-number",
        )
        recipients = await account_recipients(session, tenant_id=tenant_id)
    if not recipients:
        alert("WORKER_DELIVERY", "new_number_notice_no_address", tenant_id=str(tenant_id))
        return "no_address"
    message = product_email(
        subject=subject,
        preheader=lines[0],
        heading=subject,
        lines=lines,
        cta=button,
        url=f"{CONSOLE_BASE}/c/{journey.slug}/phone-number",
        note=task.ask_note or None,
        reason=account_reason(journey.client),
    )
    transport = get_transport(EmailPurpose.NOTIFICATIONS)
    delivered = 0
    for address in recipients:
        delivered += bool(
            await asyncio.to_thread(
                transport.send, to=address, subject=subject, body=message.text, html=message.html
            )
        )
    # Retried only when nobody got it: a retry after a partial send mails twice.
    if not delivered:
        raise Retry(defer=ladder_delay_s(_RETRY_S, job_try(ctx)))
    # After the mail, which carries the same step: a message that fails is not worth a retry.
    delivered += await _whatsapp(tenant_id, journey)
    log.info(
        "new_number_notice_sent",
        extra={"tenant_id": str(tenant_id), "step": journey.step, "delivered": delivered},
    )
    return "sent"


async def check_number_applications(ctx: dict[str, Any]) -> str:
    """Read what the phone companies decided."""
    async with admin_session() as directory:
        tenants = [
            UUID(str(t))
            for t in (
                await directory.execute(
                    text("SELECT id FROM organizations WHERE deleted_at IS NULL ORDER BY id")
                )
            ).scalars()
        ]
    tally = _Tally()
    async for tenant_id in resumed_walk("number_applications", tenants, WalkBudget()):
        async with tenant_session(tenant_id) as session:
            due = (await session.execute(text(_DUE_SQL), {"tid": tenant_id})).all()
            await owe_missed_papers(session, tenant_id=tenant_id)
        await _read_each(tenant_id, due, tally)
    return _summed(ctx, tally)


async def check_number_application_now(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Plivo said one of its applications changed (`voice-runtime` `plivo_papers`): read that
    client's at once, whenever it was last read. An address that names no client of ours reads
    every one due, as the quarter-hourly walk does."""
    tenant_id = marked_tenant(str(payload.get("application") or ""))
    if tenant_id is None:
        return await check_number_applications(ctx)
    async with tenant_session(tenant_id) as session:
        told = (await session.execute(text(_TOLD_SQL), {"tid": tenant_id})).all()
    tally = _Tally()
    await _read_each(tenant_id, told, tally)
    return _summed(ctx, tally)


#: Refusals only a person can answer, as `send_papers` raises them. Anything else that stops a
#: filing (no answer, our keys, a sub-account to be made again) may pass, so it is retried.
_FOR_A_PERSON: Final = frozenset(
    {"number_papers_refused", "business_document_unavailable", PAPERS_OTHER_ACCOUNT}
)


async def send_number_papers(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """File this client's certificates where its number is rented, with nobody pressing."""
    tenant_id = UUID(str(payload["tenant_id"]))
    try:
        outcome: str = await file_by_itself(tenant_id)
    except ProblemError as exc:
        if exc.code == "number_papers_not_sendable":
            # An operator's press got there first.
            return "already_filed"
        if exc.code not in _FOR_A_PERSON:
            return _papers_not_sent(ctx, tenant_id, exc)
        await record_refusal(tenant_id, account="plivo", note=exc.detail or exc.title)
        alert(
            "CORE_LOGIC",
            "number_papers_not_taken",
            detail=(
                "a client's business documents could not be filed where its phone number is "
                f"rented ({exc.code}), and are not tried again by themselves. The reason is on "
                "the New numbers page: put it right and send them there."
            ),
            tenant_id=str(tenant_id),
        )
        return "refused"
    except Exception as exc:
        return _papers_not_sent(ctx, tenant_id, exc)
    if outcome == "unanswered" and job_try(ctx) < WORKER_MAX_TRIES:
        # Sent, and its answer lost: too soon to say it never arrived. After the last try the
        # quarter-hourly walk reads it.
        raise Retry(defer=ladder_delay_s(_RETRY_S, job_try(ctx)))
    log.info("number_papers_by_itself", extra={"tenant_id": str(tenant_id), "outcome": outcome})
    return outcome


def _papers_not_sent(ctx: dict[str, Any], tenant_id: UUID, exc: Exception) -> str:
    attempt = job_try(ctx)
    log.warning(
        "number_papers_not_sent",
        extra={"tenant_id": str(tenant_id), "error": type(exc).__name__, "attempt": attempt},
    )
    if attempt < WORKER_MAX_TRIES:
        raise Retry(defer=ladder_delay_s(_RETRY_S, attempt)) from exc
    alert(
        "WORKER_TERMINAL",
        "number_papers_not_sent",
        detail=(
            "a client paid and is verified, and its documents did not get through to the phone "
            "company. They are tried again tomorrow, or now from the New numbers page. If other "
            "clients' fail too, check our Plivo keys (runbook: carriers, Plivo)."
        ),
        tenant_id=str(tenant_id),
    )
    return "failed"


@dataclass(slots=True)
class _Tally:
    read: int = 0
    moved: int = 0
    failed: int = 0


async def _read_each(tenant_id: UUID, due: Sequence[Any], tally: _Tally) -> None:
    for account, before in due:
        try:
            state = await check_papers(tenant_id, account=account, keep_suspension=True)
        except ProblemError as exc:
            tally.failed += 1
            log.warning(
                "number_application_unread",
                extra={"tenant_id": str(tenant_id), "account": account, "code": exc.code},
            )
            continue
        tally.read += 1
        if state is None or state.status == before:
            continue
        if before == "suspended":
            # Not recorded (`keep_suspension`): the business stays held until an operator
            # clears it.
            alert(
                "CORE_LOGIC",
                "number_application_suspension_lifted",
                detail=(
                    "the phone company no longer lists a client's business documents as "
                    "suspended, but its outbound calls stay held. Once its complaints are "
                    "answered, press Check on its New numbers page to let it call again."
                ),
                tenant_id=str(tenant_id),
                account=str(account),
            )
            continue
        tally.moved += 1
        if state.status in _TURNED_DOWN:
            alert(
                "CORE_LOGIC",
                "number_application_turned_down",
                detail=(
                    "a client's business documents were turned down or withdrawn where its "
                    "phone number is rented, so a number cannot be rented for it, and one "
                    "already rented under them may stop calling. The reason is on the New "
                    "numbers page."
                ),
                tenant_id=str(tenant_id),
                account=str(account),
                status=state.status,
            )


def _summed(ctx: dict[str, Any], tally: _Tally) -> str:
    summary = {"read": tally.read, "moved": tally.moved, "failed": tally.failed}
    log.info("number_applications_checked", extra=summary)
    if tally.failed and job_try(ctx) < WORKER_MAX_TRIES:
        raise Retry(defer=ladder_delay_s(_RETRY_S, job_try(ctx)))
    return json.dumps(summary)


__all__ = [
    "CERTIFICATE_WORDS",
    "CHECK_MINUTES",
    "SEND_JOB",
    "check_number_application_now",
    "check_number_applications",
    "compose",
    "notify_new_number",
    "send_number_papers",
    "spoken",
]

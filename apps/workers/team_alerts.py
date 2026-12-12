"""Tell my team (D-904): send a team address its code, and tell the team about a caller, by
email or, through the client's own WhatsApp connection, on WhatsApp.

Both arrive through the OUTBOX (`apps/api/team_alerts/service.py` queues them in the
transaction that made the promise), so both may run more than once. The alert's dedupe is its
own row: `team_alerts.status = 'sent'` answers "already done" for any later run.

A send that fails is retried on the same short ladder as the hot-lead email, and an exhausted
ladder raises an alarm, because a team that was never told is the failure this exists to stop.

Hard rule 6: no address, number, name or problem text reaches a log line or an alert; ids and
the recipient's domain only. The FULL number goes in the alert body on purpose; the module
docstring of `team_alerts/service.py` records why.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final
from uuid import UUID

from arq import Retry
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.backoff import ladder_delay_s

from apps.api.billing.plans import IST
from apps.api.compliance.audit import write_audit
from apps.api.core.alerting import alert
from apps.api.core.brand import PRODUCT
from apps.api.core.console_links import CONSOLE_BASE
from apps.api.core.logging import get_logger
from apps.api.core.owner_text import shown_or
from apps.api.core.queue import WORKER_MAX_TRIES, job_try
from apps.api.core.transport import EmailPurpose, get_transport
from apps.api.crm.service import redacted_summary
from apps.api.db.session import tenant_session
from apps.api.forwarding.service import published_numbers
from apps.api.forwarding.testing import classify_caller
from apps.api.team_alerts import service as team_alert_service
from apps.api.team_alerts import whatsapp as team_whatsapp
from apps.workers.email_render import Email, alerts_reason, product_email

log = get_logger(__name__)

#: Same pacing as `notifications.RETRY_BACKOFF_S`: a person is waiting to ring a caller back.
RETRY_BACKOFF_S: Final[tuple[float, ...]] = (15.0, 45.0)
#: The code email has someone looking at a screen for it, so the auth email's ladder.
CODE_RETRY_BACKOFF_S: Final[tuple[float, ...]] = (10.0, 30.0)

ALERT_SUBJECT: Final = "A caller needs your team"
#: The phone line of a forwarded call that showed the business's own number (D-746) and gave
#: no call-back number: the number the network showed would ring the business itself.
HIDDEN_CALLER_PHONE: Final = "not shown, the call came through your own number"
CODE_SUBJECT: Final = "Your code for caller alerts"
_CODE_MINUTES: Final = int(team_alert_service.CODE_TTL.total_seconds() // 60)

_DESTINATION_COLUMNS: Final = (
    "tc.channel, tc.address, tc.whatsapp_credential_id, tc.whatsapp_template, "
    "tc.whatsapp_language, tc.whatsapp_number_id, tc.whatsapp_values"
)


@dataclass(frozen=True, slots=True)
class _Destination:
    channel: str
    address: str
    credential_id: UUID | None
    template: str | None
    language: str | None
    number_id: str | None
    slots: tuple[str, ...]


def _destination(row: Any) -> _Destination:
    return _Destination(
        channel=str(row[0]),
        address=str(row[1]),
        credential_id=row[2],
        template=row[3],
        language=row[4],
        number_id=row[5],
        slots=tuple(str(s) for s in (row[6] or [])),
    )


_ALERT_SQL: Final = (
    "SELECT ta.status, ta.trigger, ta.reasons, ta.call_id, ta.agent_id, "
    f"{_DESTINATION_COLUMNS}, tc.verified_at IS NOT NULL AND tc.removed_at IS NULL "
    "AND (tc.channel = 'email' OR tc.whatsapp_credential_id IS NOT NULL), "
    # The own-language summary while the English is still being written (D-931).
    "c.direction, c.from_e164, c.to_e164, COALESCE(c.started_at, c.created_at), "
    "COALESCE(c.summary, c.summary_local), "
    "a.name, o.name, o.slug, "
    "COALESCE(l.name, (SELECT lp.name FROM leads lp WHERE lp.agent_id = ta.agent_id "
    "  AND lp.phone_e164 = CASE WHEN c.direction = 'outbound' THEN c.to_e164 ELSE c.from_e164 END "
    "  AND lp.deleted_at IS NULL ORDER BY lp.updated_at DESC LIMIT 1)), "
    "c.caller_id_hidden, l.phone_e164, (c.trial_call OR c.paid_test_call) "
    "FROM team_alerts ta "
    "JOIN team_alert_contacts tc ON tc.id = ta.contact_id "
    "JOIN calls c ON c.id = ta.call_id "
    "JOIN agents a ON a.id = ta.agent_id "
    "JOIN organizations o ON o.id = ta.tenant_id "
    "LEFT JOIN leads l ON l.id = c.lead_id "
    "WHERE ta.id = :id FOR UPDATE OF ta"
)


async def send_team_contact_code(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Mail a team address the code that proves it is reachable."""
    attempt = job_try(ctx)
    tenant_id = UUID(str(payload["tenant_id"]))
    contact_id = UUID(str(payload["contact_id"]))
    code = str(payload.get("code", ""))
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT tc.verified_at IS NOT NULL, tc.removed_at IS NOT NULL, o.name, "
                    f"{_DESTINATION_COLUMNS} FROM team_alert_contacts tc JOIN organizations o "
                    "ON o.id = tc.tenant_id WHERE tc.id = :id"
                ),
                {"id": contact_id},
            )
        ).first()
        if row is None or row[0] or row[1] or not code:
            return "not_needed"
        business = str(row[2] or "your business")
        destination = _destination(row[3:])
        if destination.channel == "whatsapp":
            delivered = await _whatsapp(
                session,
                tenant_id,
                destination,
                {
                    "name": f"{_one_line(business)} caller alerts",
                    "phone": destination.address,
                    "why": f"Your code is {code}. Enter it within {_CODE_MINUTES} minutes.",
                    "link": CONSOLE_BASE,
                },
            )
        else:
            delivered = await _email(
                destination.address, compose_code(business, code), purpose=EmailPurpose.SECURITY
            )
    if delivered:
        log.info("team_contact_code_sent", extra={"contact_id": str(contact_id)})
        return "sent"
    log.warning(
        "team_contact_code_undelivered",
        extra={"contact_id": str(contact_id), "channel": destination.channel, "attempt": attempt},
    )
    if attempt < WORKER_MAX_TRIES:
        raise Retry(defer=ladder_delay_s(CODE_RETRY_BACKOFF_S, attempt))
    alert(
        "WORKER_DELIVERY",
        "team_contact_code_exhausted",
        detail=f"team address code undelivered after {attempt} attempt(s)",
        tenant_id=str(tenant_id),
        contact_id=str(contact_id),
    )
    return f"exhausted after {attempt}"


def compose_code(business: str, code: str) -> Email:
    name = _one_line(business)
    expiry = f"It expires in {_CODE_MINUTES} minutes."
    return product_email(
        subject=CODE_SUBJECT,
        preheader="Enter this code to receive caller alerts.",
        heading="Confirm this address",
        lines=[
            f"Someone at {name} added this address to hear about callers who need a person.",
            f"Enter this code on the Tell my team screen to start receiving caller alerts for "
            f"{name}.",
        ],
        code=(code, expiry),
        note=(
            "Didn't ask for this? You can ignore this email. Nothing will be sent here without "
            "the code."
        ),
        reason=f"You got this because someone at {name} added this address on {PRODUCT}.",
    )


async def deliver_team_alert(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Tell the team about one caller, once."""
    attempt = job_try(ctx)
    tenant_id = UUID(str(payload["tenant_id"]))
    alert_id = UUID(str(payload["alert_id"]))
    problem = str(payload.get("problem") or "")
    ids = {"tenant_id": str(tenant_id), "alert_id": str(alert_id)}

    async with tenant_session(tenant_id) as session:
        row = (await session.execute(text(_ALERT_SQL), {"id": alert_id})).first()
        if row is None:
            return "alert_missing"
        (
            status,
            trigger,
            reasons,
            call_id,
            agent_id,
            *destination_row,
            reachable,
            direction,
            from_e164,
            to_e164,
            at,
            summary,
            agent_name,
            business,
            slug,
            caller_name,
            caller_hidden,
            lead_phone,
            test_call,
        ) = row
        if status == "sent":
            return "duplicate"
        if status in ("failed", "cancelled"):
            return str(status)
        if not reachable:
            # The address was removed (or its verification undone) after the alert was queued.
            await _finish(session, alert_id, "cancelled", attempt)
            # The owner's own alert may have stood down for this one (`team_covers`).
            await team_alert_service.owner_after_team_failed(
                session, tenant_id=tenant_id, alert_id=alert_id, call_id=UUID(str(call_id))
            )
            return "cancelled"
        destination = _destination(destination_row)
        phone = await _caller_phone(
            session,
            direction=str(direction),
            from_e164=from_e164,
            to_e164=to_e164,
            hidden=bool(caller_hidden),
            lead_phone=lead_phone,
        )
        link = f"{CONSOLE_BASE}/c/{slug}/calls/{call_id}"
        if destination.channel == "whatsapp":
            why = "; ".join(
                ([TEST_CALL_WORDS] if test_call else [])
                + [line for line in (_reason_line(r) for r in reasons or []) if line]
                + ([f"Agent noted: {_one_line(problem)}"] if problem else [])
            )
            delivered = await _whatsapp(
                session,
                tenant_id,
                destination,
                {
                    "name": shown_or(caller_name, "not captured"),
                    "phone": phone or "not recorded",
                    "why": why or "Needs your team",
                    "link": link,
                },
            )
        else:
            message = compose_alert(
                business=str(business or "your business"),
                agent_name=str(agent_name or "Your agent"),
                caller_name=caller_name,
                phone=phone,
                at=at,
                reasons=list(reasons or []),
                problem=problem,
                summary=redacted_summary(summary) if trigger != "in_call" else None,
                link=link,
                test_call=bool(test_call),
            )
            delivered = await _email(destination.address, message, purpose=EmailPurpose.ALERTS)
        if delivered:
            await _finish(session, alert_id, "sent", attempt)
            await write_audit(
                session,
                action="team_alert.sent",
                actor_type="system",
                tenant_id=tenant_id,
                object_type="call",
                object_id=str(call_id),
                summary={
                    "alert_id": str(alert_id),
                    "agent_id": str(agent_id),
                    "attempts": str(attempt),
                },
            )
        elif attempt >= WORKER_MAX_TRIES:
            await _finish(session, alert_id, "failed", attempt)
            await team_alert_service.owner_after_team_failed(
                session, tenant_id=tenant_id, alert_id=alert_id, call_id=UUID(str(call_id))
            )
            await write_audit(
                session,
                action="team_alert.failed",
                actor_type="system",
                tenant_id=tenant_id,
                object_type="call",
                object_id=str(call_id),
                summary={
                    "alert_id": str(alert_id),
                    "agent_id": str(agent_id),
                    "attempts": str(attempt),
                },
            )
        else:
            await session.execute(
                text("UPDATE team_alerts SET attempts = :n, updated_at = now() WHERE id = :id"),
                {"n": attempt, "id": alert_id},
            )

    if delivered:
        log.info("team_alert_sent", extra={**ids, "attempts": attempt})
        return "sent"
    if attempt < WORKER_MAX_TRIES:
        raise Retry(defer=ladder_delay_s(RETRY_BACKOFF_S, attempt))
    alert(
        "WORKER_DELIVERY",
        "team_alert_exhausted",
        detail=f"team alert undelivered after {attempt} attempt(s)",
        **ids,
    )
    return f"exhausted after {attempt}"


async def _caller_phone(
    session: AsyncSession,
    *,
    direction: str,
    from_e164: str | None,
    to_e164: str | None,
    hidden: bool,
    lead_phone: str | None,
) -> str:
    """The number the team rings: the other party, except on a forwarded call that showed the
    business's own number (D-746), where it is the lead's number (filed under the call-back
    number the caller gave) or none. The pipeline marks `caller_id_hidden` only after the
    call, so an in-call alert classifies the shown number here, as the in-call actions do
    (`worker/engine_actions._tool_call`)."""
    if direction == "outbound":
        return str(to_e164 or "")
    if not hidden and from_e164:
        published = await published_numbers(session)
        hidden = classify_caller(from_e164, published=published) == "business_number_shown"
    if hidden:
        return str(lead_phone or HIDDEN_CALLER_PHONE)
    return str(from_e164 or "")


async def _finish(session: Any, alert_id: UUID, status: str, attempt: int) -> None:
    await session.execute(
        text(
            "UPDATE team_alerts SET status = CAST(:status AS varchar), attempts = :n, "
            "sent_at = CASE WHEN CAST(:status AS varchar) = 'sent' THEN now() ELSE sent_at END, "
            "updated_at = now() WHERE id = :id"
        ),
        {"status": status, "n": attempt, "id": alert_id},
    )


#: Said first about one of the business's own test calls, so the team does not ring back
#: the owner who was testing.
TEST_CALL_WORDS: Final = "This was a test call"


def _reason_line(reason: dict[str, Any]) -> str | None:
    """One reason as the team alert names it: the owner's words (`reason_label`) behind the
    kind's own lead-in."""
    kind = reason.get("kind")
    words = team_alert_service.reason_label(reason)
    if not words or kind == "in_call":
        return None
    if kind == "outcome":
        return f"Call ended as: {words}"
    if kind == "follow_up":
        return f"Follow-up: {words}"
    return words


def _fact(line: str) -> tuple[str, str]:
    """A reason line as a label and its value: "Budget band: over 50 lakh"."""
    label, found, value = line.partition(": ")
    return (label, value) if found else ("Why", line)


def compose_alert(
    *,
    business: str,
    agent_name: str,
    caller_name: str | None,
    phone: str,
    at: datetime | None,
    reasons: list[dict[str, Any]],
    problem: str,
    summary: str | None,
    link: str,
    test_call: bool = False,
) -> Email:
    """The alert, with the caller's full number: the address was verified by its owner and
    the team rings back from this email. The summary is redacted by the caller."""
    when = at.astimezone(IST).strftime("%d %b %Y, %I:%M %p IST") if at else "not recorded"
    agent, name = _one_line(agent_name), _one_line(business)
    facts = [
        ("Name", shown_or(caller_name, "not captured")),
        ("Phone", phone or "not recorded"),
        ("Call time", when),
        *(_fact(line) for line in (_reason_line(r) for r in reasons) if line),
    ]
    if problem:
        facts.append(("What the agent noted", _one_line(problem)))
    spoken = _without_blank_lines(summary) if summary else ""
    return product_email(
        subject=f"{ALERT_SUBJECT}: {agent}",
        preheader=f"{TEST_CALL_WORDS}: nobody is waiting."
        if test_call
        else f"A caller of {name} is waiting to hear from you.",
        heading=ALERT_SUBJECT,
        lines=[
            f"{agent} needs someone from your team to follow up with a caller.",
            *([f"{TEST_CALL_WORDS}: nobody is waiting."] if test_call else []),
            "Open the call to hear it and see the details.",
        ],
        facts=facts,
        detail=("Call summary", spoken) if spoken else None,
        cta="Open the call",
        url=link,
        reason=alerts_reason(name),
    )


async def _email(to: str, message: Email, *, purpose: EmailPurpose) -> bool:
    transport = get_transport(purpose)
    return await asyncio.to_thread(
        lambda: transport.send(to=to, subject=message.subject, body=message.text, html=message.html)
    )


async def _whatsapp(
    session: Any, tenant_id: UUID, destination: _Destination, values: dict[str, str]
) -> bool:
    """Through the client's own WhatsApp connection and template only (founder, 27 Oct)."""
    if destination.credential_id is None or not destination.template:
        return False
    return await team_whatsapp.send(
        session,
        tenant_id=tenant_id,
        credential_id=destination.credential_id,
        number_e164=destination.address,
        template=destination.template,
        language=destination.language,
        number_id=destination.number_id,
        body_values=[values.get(slot, "") for slot in destination.slots],
    )


def _one_line(value: str | None) -> str:
    return " ".join((value or "").split())


def _without_blank_lines(value: str) -> str:
    return "\n".join(line for line in value.splitlines() if line.strip())


__all__ = [
    "ALERT_SUBJECT",
    "compose_alert",
    "compose_code",
    "deliver_team_alert",
    "send_team_contact_code",
]

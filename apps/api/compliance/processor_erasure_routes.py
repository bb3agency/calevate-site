"""The copies a person must ask a vendor to delete, and what each vendor answered.

    GET  /v1/ops/vendor-deletions                                  what to ask for, and answers
    POST /v1/ops/vendor-deletions/{tenant_id}/{task_id}/sent       the request went out
    POST /v1/ops/vendor-deletions/{tenant_id}/{task_id}/answered   what the vendor said

An erasure deletes everything we hold and opens one task per vendor that keeps a copy we cannot
delete (`compliance/processor_erasure.py`). Code closes the `voice_engine` ones itself while we hold
that platform's key, so those are neither listed nor writable here: an operator ticking one would
record a deletion that has not happened. Once the key is gone nothing of ours can ask, and they
become a letter like the rest.

The cross-tenant read widens nothing: the directory comes from the `app.admin` session, and each
client's tasks are read inside its own `tenant_session()` under ordinary RLS. It includes deleted
clients, whose own erasure is exactly what opens the largest of these tasks.

No audit row on the read, as on the other operator work lists; each write makes one.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated, Final, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.compliance.audit import write_audit
from apps.api.compliance.processor_erasure import (
    MANUAL_ERASURE_ASK_AGENTS,
    MANUAL_ERASURE_ASK_CALLS,
    OVERDUE_AFTER_DAYS,
    record_answer,
    record_request_sent,
)
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import admin_db
from apps.api.core.errors import ProblemError
from apps.api.core.rbac import permission_meta
from apps.api.db.session import tenant_session

router = APIRouter(prefix="/v1/ops/vendor-deletions", tags=["ops"])

AdminSession = Annotated[AsyncSession, Depends(admin_db)]
Operator = Annotated[Principal, Depends(requires("ops:manage", realm="admin"))]

#: Answers stay on the list this long, so a compliance question is settled without a terminal.
ANSWERED_SHOWN_DAYS: Final = 90

ManualProcessor = Literal["voice_engine", "voice_engine_manual", "telephony", "speech", "llm"]


@dataclass(frozen=True, slots=True)
class _Ask:
    #: Who holds the copy, as an operator finds them.
    holder: str
    #: The letter, for one person's data and for everything of one client.
    one_person: str
    everything: str


_CALLS: Final = MANUAL_ERASURE_ASK_CALLS
_ALL: Final = (
    "Please permanently delete everything you hold for this customer of ours. Confirm in "
    "writing, with the date."
)
_ASKS: Final[dict[str, _Ask]] = {
    "voice_engine": _Ask(
        holder="The retired voice platform (closed 31 Dec 2026)",
        one_person=_CALLS,
        everything=MANUAL_ERASURE_ASK_AGENTS,
    ),
    "voice_engine_manual": _Ask(
        holder="Bolna", one_person=_CALLS, everything=MANUAL_ERASURE_ASK_AGENTS
    ),
    "telephony": _Ask(
        holder="The phone company",
        one_person=_CALLS,
        everything=(
            "Please permanently delete everything you hold for this customer of ours, which no "
            "longer rents a number: the calls and the business verification applications listed "
            "below, with the documents filed in them. Confirm in writing, with the date."
        ),
    ),
    "speech": _Ask(
        holder="The speech companies: Sarvam, and Cartesia and Gnani where a voice of theirs spoke",
        one_person=_ALL,
        everything=_ALL,
    ),
    "llm": _Ask(
        holder="The language model providers (Google, Azure OpenAI)",
        one_person=_ALL,
        everything=_ALL,
    ),
}


def _by_hand() -> list[str]:
    """The roles a person writes to: every one, since no platform deletes on our request."""
    return list(_ASKS)


class VendorDeletionOut(BaseModel):
    """One copy a vendor was, or must be, asked to delete."""

    model_config = ConfigDict(extra="forbid")

    task_id: UUID
    tenant_id: UUID
    client: str
    processor: ManualProcessor
    holder: str
    #: One caller's data, or everything of a client that left.
    scope: Literal["one_person", "everything"]
    #: The sentence to send.
    ask: str
    #: The vendor's own ids to quote. Empty where the vendor keys nothing on an id we hold.
    vendor_refs: list[str]
    status: Literal["open", "requested", "confirmed", "refused"]
    opened_at: datetime
    #: The day an unanswered task raises an alarm.
    due_at: datetime
    requested_at: datetime | None
    #: Where the erasure job emailed the request itself, and when; `None` while it has not.
    emailed_to: str | None
    emailed_at: datetime | None
    #: The erasure job began to email the request and cannot say whether it went: check the
    #: sender's mailbox, then send it by hand or record it as sent.
    email_unconfirmed: bool
    #: The vendor's ticket id, where it gave one.
    vendor_reference: str | None
    answered_at: datetime | None
    #: What the vendor wrote.
    note: str | None


class VendorDeletionsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Still to ask or still unanswered, oldest first.
    waiting: list[VendorDeletionOut]
    #: Answered in the last `answered_shown_days`, newest first.
    answered: list[VendorDeletionOut]
    answered_shown_days: int


class SentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Optional: a vendor that answers by email gives no ticket id.
    reference: str | None = Field(default=None, max_length=200)


class AnsweredIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: Literal["confirmed", "refused"]
    #: The proof: what they wrote, and where the message is kept.
    note: str = Field(min_length=3, max_length=2000)


_DIRECTORY: Final = text("SELECT id, name FROM organizations ORDER BY id")
_TASKS: Final = text(
    "SELECT id, processor, request_kind, status, vendor_refs, vendor_reference, note, "
    "opened_at, requested_at, answered_at, email_claimed_at, emailed_at, emailed_to "
    "FROM processor_erasure_tasks "
    "WHERE processor = ANY(:by_hand) AND (status IN ('open', 'requested') "
    "OR answered_at > now() - make_interval(days => :shown)) "
    # Unanswered first, so answers never push out a request somebody still has to send.
    "ORDER BY answered_at IS NOT NULL, opened_at, id LIMIT 500"
)


@router.get(
    "",
    response_model=VendorDeletionsOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Copies a vendor must be asked in writing to delete, and what was answered",
    description=(
        "One row for each erasure and each vendor whose copy no API of ours can delete, with "
        "the sentence to send and the vendor's ids to quote. Deletions our code asks for and "
        "confirms itself are not here."
    ),
)
async def read_vendor_deletions(directory: AdminSession, _: Operator) -> VendorDeletionsOut:
    rows: list[VendorDeletionOut] = []
    by_hand = _by_hand()
    for tenant_id, client in (await directory.execute(_DIRECTORY)).all():
        async with tenant_session(UUID(str(tenant_id))) as scoped:
            found = (
                await scoped.execute(_TASKS, {"by_hand": by_hand, "shown": ANSWERED_SHOWN_DAYS})
            ).all()
        for row in found:
            ask = _ASKS[row.processor]
            everything = row.request_kind == "tenant"
            rows.append(
                VendorDeletionOut(
                    task_id=row.id,
                    tenant_id=UUID(str(tenant_id)),
                    client=str(client),
                    processor=cast("ManualProcessor", row.processor),
                    holder=ask.holder,
                    scope="everything" if everything else "one_person",
                    ask=ask.everything if everything else ask.one_person,
                    vendor_refs=list(row.vendor_refs or []),
                    status=row.status,
                    opened_at=row.opened_at,
                    due_at=row.opened_at + timedelta(days=OVERDUE_AFTER_DAYS),
                    requested_at=row.requested_at,
                    emailed_to=row.emailed_to if row.emailed_at else None,
                    emailed_at=row.emailed_at,
                    email_unconfirmed=row.email_claimed_at is not None
                    and row.emailed_at is None
                    and row.status == "open",
                    vendor_reference=row.vendor_reference,
                    answered_at=row.answered_at,
                    note=row.note,
                )
            )
    waiting = [row for row in rows if row.answered_at is None]
    answered = [row for row in rows if row.answered_at is not None]
    waiting.sort(key=lambda row: row.opened_at)
    answered.sort(key=lambda row: row.answered_at or row.opened_at, reverse=True)
    return VendorDeletionsOut(
        waiting=waiting, answered=answered, answered_shown_days=ANSWERED_SHOWN_DAYS
    )


async def _assert_by_hand(session: AsyncSession, task_id: UUID) -> None:
    """A task of this client's that a person closes: anything else is not found."""
    processor = await session.scalar(
        text("SELECT processor FROM processor_erasure_tasks WHERE id = :id"), {"id": task_id}
    )
    if processor not in _by_hand():
        raise ProblemError.not_found("Deletion request")


def _already_moved(what: str) -> ProblemError:
    return ProblemError.conflict(
        "vendor_deletion_already_moved",
        what,
        remediation="Reload the list to see where it stands.",
    )


@router.post(
    "/{tenant_id}/{task_id}/sent",
    status_code=204,
    response_model=None,
    openapi_extra=permission_meta("ops:manage"),
    summary="Record that the written deletion request was sent (audited)",
)
async def mark_sent(
    tenant_id: UUID, task_id: UUID, body: SentIn, request: Request, principal: Operator
) -> None:
    reference = (body.reference or "").strip() or None
    async with tenant_session(tenant_id) as scoped:
        await _assert_by_hand(scoped, task_id)
        if not await record_request_sent(scoped, task_id=task_id, vendor_reference=reference):
            raise _already_moved("This request was already marked sent.")
        await write_audit(
            scoped,
            action="vendor_deletion.sent",
            actor=principal,
            tenant_id=tenant_id,
            object_type="processor_erasure_task",
            object_id=str(task_id),
            ip=client_request_ip(request),
            summary={"reference": reference},
        )


@router.post(
    "/{tenant_id}/{task_id}/answered",
    status_code=204,
    response_model=None,
    openapi_extra=permission_meta("ops:manage"),
    summary="Record what the vendor answered, with the proof (audited)",
    description=(
        "`confirmed`: the vendor wrote that the data is deleted. `refused`: it said it cannot. "
        "Final: an answer is never edited. Refused until the request is marked sent."
    ),
)
async def mark_answered(
    tenant_id: UUID, task_id: UUID, body: AnsweredIn, request: Request, principal: Operator
) -> None:
    async with tenant_session(tenant_id) as scoped:
        await _assert_by_hand(scoped, task_id)
        note = body.note.strip()
        if not await record_answer(scoped, task_id=task_id, outcome=body.outcome, note=note):
            raise _already_moved("This request is not waiting for an answer.")
        await write_audit(
            scoped,
            action="vendor_deletion.answered",
            actor=principal,
            tenant_id=tenant_id,
            object_type="processor_erasure_task",
            object_id=str(task_id),
            ip=client_request_ip(request),
            # The note is the vendor's words and stays on the task.
            summary={"outcome": body.outcome},
        )


__all__ = ["router"]

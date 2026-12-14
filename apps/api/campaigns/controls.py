"""What a client can do to a campaign besides launch it and pause it (D-773).

Edit and delete a draft, stop a campaign for good, copy one (optionally with the people it
never reached), add CRM leads to one, confirm a complaint-spike review, and the two
automatic pauses about money: out of credit and the monthly spending cap.

Every state change is a compare-and-swap on `campaigns.status` (BACKEND-PATTERNS §5); the
routes write the audit rows, except the automatic ones here, which have no route and write
their own as `system`.

THE TWO MONEY PAUSES BEHAVE DIFFERENTLY, ON PURPOSE.

* **Out of credit resumes by itself.** A top-up that takes the wallet back over zero is
  published by `billing.service.record_entry` as the `apply_inbound_credit_state` job,
  which already brings the client's answering agents back; it calls
  `resume_campaigns_after_credit` too, so one edge restarts both. The client paused
  nothing and decided nothing: they ran out, they paid, the calls continue.
* **The spending cap does not.** A cap is a brake the client (or their agreed plan) set on
  purpose, and raising it, or a new month starting, is a decision about money, not about
  whether to start ringing people again. A campaign that silently restarted at 09:00 on
  the 1st would be the surprise the cap exists to prevent. The client presses Resume, which
  is refused while the cap still binds.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from calevate_shared.call_script import CallScript
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents import caller_help
from apps.api.agents.lifecycle import assert_assignable
from apps.api.agents.opening_notices import queue_holder_opening_notices
from apps.api.callbacks.service import call_off_for_stopped_campaigns
from apps.api.campaigns import agent_move, improve, workspace
from apps.api.campaigns.business_window import validated_days
from apps.api.campaigns.engine_agent import end_campaign_agent
from apps.api.campaigns.service import (
    DEFAULT_RETRY_POLICY,
    add_contacts,
    create_campaign,
    set_campaign_status,
    validated_concurrency,
    validated_window,
)
from apps.api.campaigns.workspace import copy_workspace
from apps.api.compliance.audit import write_audit
from apps.api.compliance.registration import refuse_promotional_without_registration
from apps.api.compliance.service import (
    NO_CREDITS_REASON,
    SPEND_CAP_REASON,
    credits_exhausted,
    spend_capped,
)
from apps.api.core.errors import InvalidStatusTransitionError, ProblemError
from apps.api.core.logging import get_logger
from apps.api.db.base import uuid7
from apps.api.db.ownership import assert_visible
from apps.api.db.result import rowcount_of
from apps.api.db.transition import transition_status
from apps.api.ingest.service import normalize_phone
from apps.api.integrations import events as integration_events

log = get_logger(__name__)

#: The most leads one "add from my leads" request may add. The same ceiling as one CSV
#: upload (`routes.AddContactsIn`), so the two ways in cannot differ in what they allow.
MAX_LEADS_PER_ADD = 5000
#: The most contacts one removal may name.
MAX_CONTACTS_PER_REMOVE = 1000

#: The columns a draft edit may set, and nothing else: the SET clause is built from these
#: names only, never from a caller's keys.
_EDITABLE = (
    "name",
    "agent_id",
    "number_id",
    "classification",
    "concurrency",
    "calling_hours",
    "calling_days",
    "retry_policy",
    "purpose",
    "goal",
    "skip_recent_days",
)
_JSON_COLUMNS = frozenset({"calling_hours", "retry_policy"})

#: What may change after a campaign has started (founder, 16 Nov 2026). Who it calls for,
#: from which number and as which kind of call stay as launched: the compliance gate passed
#: on those, and the dispatcher re-reads the agent, the hours, the tries, the pace and who it
#: skips each tick.
STARTED_EDITABLE = frozenset(
    {
        "name",
        "agent_id",
        "calling_hours",
        "calling_days",
        "retry_policy",
        "concurrency",
        "skip_recent_days",
    }
)
STARTED_STATUSES = ("scheduled", "running", "paused", "cancelled", "completed")
#: Started and holding its agent: a new agent must take the script now, not at the next Start.
LIVE_STATUSES = ("scheduled", "running", "paused")

#: Contact statuses that mean "this person was never reached": still waiting, or the tries
#: ran out. `connected` was reached and `dnc_blocked` asked not to be called; `dialing` is a
#: call in progress. `no_answer` is in the CHECK and written by nothing, kept here so a row
#: carrying it is not silently dropped from a re-call.
UNREACHED_STATUSES = ("pending", "failed", "no_answer")
#: Finished sources, whose every unreached person may be called again.
REDO_ALL_FROM = ("completed", "cancelled")
#: What a paused source gives: only people whose tries ran out. Its `pending` people are
#: still its own, dialled when it is started again.
REDO_FROM_PAUSED = ("failed",)

AccountPauseReason = Literal["out_of_credit", "spend_cap"]


async def _status_or_404(session: AsyncSession, campaign_id: UUID) -> str:
    status = (
        await session.execute(
            text("SELECT status FROM campaigns WHERE id = :cid"), {"cid": campaign_id}
        )
    ).scalar()
    if status is None:
        raise ProblemError.not_found("Campaign")
    return str(status)


def _not_a_draft(status: str, action: str) -> ProblemError:
    return ProblemError.business_rule(
        "campaign_not_draft",
        f"Only a draft can be {action}. This campaign is {status}.",
        remediation=(
            "Cancel its start to turn it back into a draft."
            if status == "scheduled"
            else "Duplicate it to start a new draft from the same settings."
        ),
    )


@dataclass(frozen=True, slots=True)
class _Move:
    """A new agent for a campaign with a script: the script with its openings naming the new
    agent (None when none named the old one), the second opening under test naming it, and
    the note its version is saved with."""

    script: CallScript | None
    opening_b: str | None
    reason: str


async def _agent_move(session: AsyncSession, campaign_id: UUID, agent_id: UUID) -> _Move | None:
    """Refuse a new agent whose calls would be held in another language than the campaign's
    script (`campaigns/agent_move`), under the campaign's row lock so the script read is the
    one the move keeps. None when the agent is the same or there is no script."""
    row = (
        await session.execute(
            text(
                "SELECT agent_id, script, opening_b, "
                "settings_overrides->>'language_primary' AS language "
                "FROM campaigns WHERE id = :cid AND archived_at IS NULL FOR UPDATE"
            ),
            {"cid": campaign_id},
        )
    ).first()
    script = None if row is None else workspace.read_call_script(row.script)
    if row is None or script is None or row.agent_id == agent_id:
        return None
    was = await agent_move.read_voice(session, row.agent_id)
    new = await agent_move.read_voice(session, agent_id)
    # A campaign's own language is laid over whichever agent holds it (D-994).
    agent_move.refuse_unspoken_script(
        script_language=row.language or was.language,
        new_language=row.language or new.language,
        noun="campaign",
    )
    return _Move(
        script=agent_move.follow_agent_name(
            script, old_name=was.name, new_name=new.name, business=was.business
        ),
        opening_b=row.opening_b
        and agent_move.renamed(
            row.opening_b,
            old=was.name.strip(),
            new=new.name.strip(),
            keep=(was.business.strip(),),
        ),
        reason=agent_move.moved_reason(new.name),
    )


async def editable_values(
    session: AsyncSession, *, campaign_id: UUID, columns: Collection[str]
) -> dict[str, Any]:
    """The editable columns named, as stored, JSON as text so `put_back_values` writes back
    exactly what was there."""
    picked: list[str] = []
    for column in _EDITABLE:
        if column not in columns:
            continue
        picked.append(f"CAST({column} AS text) AS {column}" if column in _JSON_COLUMNS else column)
    if not picked:
        return {}
    row = (
        await session.execute(
            text(f"SELECT {', '.join(picked)} FROM campaigns WHERE id = :cid"),
            {"cid": campaign_id},
        )
    ).one()
    return dict(row._mapping)


async def put_back_values(
    session: AsyncSession, *, campaign_id: UUID, values: Mapping[str, Any]
) -> None:
    """Write back what `editable_values` read: an edit the engine refused keeps nothing."""
    assignments: list[str] = []
    for column in _EDITABLE:
        if column not in values:
            continue
        assignments.append(
            f"{column} = CAST(:{column} AS jsonb)"
            if column in _JSON_COLUMNS
            else f"{column} = :{column}"
        )
    if not assignments:
        return
    await session.execute(
        text(f"UPDATE campaigns SET {', '.join(assignments)}, updated_at = now() WHERE id = :cid"),
        {**{c: values[c] for c in values if c in _EDITABLE}, "cid": campaign_id},
    )


async def put_back_opening_test(
    session: AsyncSession, *, campaign_id: UUID, opening_b: str | None, started_at: datetime | None
) -> None:
    """The second opening under test as it was before an agent change the engine refused, and
    the moment its test began, so the calls already made still count."""
    await session.execute(
        text("UPDATE campaigns SET opening_b = :b, opening_test_started_at = :at WHERE id = :cid"),
        {"b": opening_b, "at": started_at, "cid": campaign_id},
    )


async def update_draft(
    session: AsyncSession,
    *,
    campaign_id: UUID,
    changes: dict[str, Any],
    made_by: UUID | None = None,
) -> list[str]:
    """Change a campaign's settings. Returns the names of the columns written.

    A draft takes every setting. Once started (scheduled, running, paused) only
    `STARTED_EDITABLE`: the agent, the calling hours, the retries and calls at once. A new
    agent on a started campaign must also be given the campaign's script, which the route
    does (`routes.update_campaign`). Every id is resolved under the caller's own RLS before it
    is stored (`db/ownership.py`), and the agent must still be assignable (D-440), as at create.
    A name changed on its own is a rename and goes through in any status (`rename_campaign`).

    A new agent keeps the campaign's script (D-992), refused when its calls would be held in
    another language; the openings, a second one under test included, then introduce the
    new agent, saved as a script version,
    and the notice weave is asked for any opening that no longer says the account's notices.
    """
    unknown = set(changes) - set(_EDITABLE)
    if unknown:
        raise ValueError(f"not editable: {sorted(unknown)}")
    if not changes:
        await _status_or_404(session, campaign_id)
        return []
    if set(changes) == {"name"}:
        await rename_campaign(session, campaign_id=campaign_id, name=str(changes["name"]))
        return ["name"]
    move: _Move | None = None
    if "agent_id" in changes:
        await assert_visible(session, "agent", changes["agent_id"])
        await assert_assignable(session, changes["agent_id"])
        move = await _agent_move(session, campaign_id, changes["agent_id"])
    if "number_id" in changes:
        await assert_visible(session, "phone_number", changes["number_id"])
    if "classification" in changes:
        await refuse_promotional_without_registration(
            session, classification=str(changes["classification"])
        )
    values = dict(changes)
    if values.get("calling_hours") is not None:
        values["calling_hours"] = validated_window(values["calling_hours"])
    if values.get("calling_days") is not None:
        values["calling_days"] = validated_days(values["calling_days"])
    if values.get("concurrency") is not None:
        values["concurrency"] = validated_concurrency(int(values["concurrency"]))

    assignments: list[str] = []
    params: dict[str, Any] = {"cid": campaign_id}
    for column in _EDITABLE:
        if column not in values:
            continue
        policy = values[column] if column == "retry_policy" else None
        if policy is not None and "spread" not in policy:
            # An edit of the tries and gaps that does not mention the spread keeps the
            # campaign's own choice rather than switching it off.
            assignments.append(
                "retry_policy = CAST(:retry_policy AS jsonb) "
                "|| jsonb_strip_nulls(jsonb_build_object('spread', retry_policy -> 'spread'))"
            )
            params[column] = json.dumps(values[column])
        elif column in _JSON_COLUMNS:
            assignments.append(f"{column} = CAST(:{column} AS jsonb)")
            params[column] = None if values[column] is None else json.dumps(values[column])
        else:
            assignments.append(f"{column} = :{column}")
            params[column] = values[column]
    result = await session.execute(
        text(
            f"UPDATE campaigns SET {', '.join(assignments)}, updated_at = now() "
            "WHERE id = :cid AND status = ANY(:statuses)"
        ),
        {
            **params,
            "statuses": ["draft", *STARTED_STATUSES]
            if set(values) <= STARTED_EDITABLE
            else ["draft"],
        },
    )
    if rowcount_of(result) == 0:
        status = await _status_or_404(session, campaign_id)
        if status in STARTED_STATUSES:
            raise ProblemError.business_rule(
                "campaign_started",
                "Once it has started, only the agent, the calling hours, the retries, "
                "calls at once and who it skips can change.",
                remediation="Duplicate it to change anything else.",
            )
        raise _not_a_draft(status, "edited")
    if {"purpose", "goal", "agent_id"} & set(values):
        # Why a campaign calls is part of what its agent does (`agents/caller_help`).
        owner = (
            await session.execute(
                text("SELECT tenant_id, agent_id FROM campaigns WHERE id = :cid"),
                {"cid": campaign_id},
            )
        ).one()
        await caller_help.queue_pass(session, tenant_id=owner[0], agent_id=owner[1])
    if move is not None:
        await session.execute(
            text("UPDATE campaigns SET opening_b = :b WHERE id = :cid"),
            {"b": move.opening_b, "cid": campaign_id},
        )
        if move.script is not None:
            # The owner's own move, so "put back" lands on this script, not the old name's.
            await workspace.save_script(
                session,
                campaign_id,
                move.script,
                author="owner",
                made_by=made_by,
                reason=move.reason,
            )
        tenant_id = (
            await session.execute(
                text("SELECT tenant_id FROM campaigns WHERE id = :cid"), {"cid": campaign_id}
            )
        ).scalar_one()
        await queue_holder_opening_notices(
            session, tenant_id=tenant_id, kind="campaign", holder_id=campaign_id
        )
    return [column for column in _EDITABLE if column in values]


async def rename_campaign(session: AsyncSession, *, campaign_id: UUID, name: str) -> None:
    """Rename a campaign in ANY status.

    The name is a label for the client's own lists: nothing dialled, scheduled or attested
    reads it, so changing it does not change what an authorised start or a running campaign
    means — unlike every other setting `update_draft` guards. `updated_at` is left alone on
    purpose: `crm/attention.stalled_campaigns` dates a stalled campaign by it and the
    dispatcher reads it as the completion instant, so a rename must not move either.
    """
    result = await session.execute(
        text("UPDATE campaigns SET name = :name WHERE id = :cid"),
        {"cid": campaign_id, "name": name},
    )
    if rowcount_of(result) == 0:
        raise ProblemError.not_found("Campaign")


async def remove_contacts(
    session: AsyncSession, *, campaign_id: UUID, contact_ids: list[UUID]
) -> int:
    """Take people never tried off a campaign, in any state. Returns how many were removed.

    Only contacts never tried: a row with an attempt is the record of a call that happened,
    which a later re-run of a repeating campaign still has to be able to show.
    """
    await _status_or_404(session, campaign_id)
    result = await session.execute(
        text(
            "DELETE FROM campaign_contacts WHERE campaign_id = :cid AND id = ANY(:ids) "
            "AND attempts = 0 AND status = 'pending'"
        ),
        {"cid": campaign_id, "ids": list(dict.fromkeys(contact_ids))},
    )
    return rowcount_of(result)


async def set_included(
    session: AsyncSession, *, campaign_id: UUID, contact_ids: list[UUID] | None, included: bool
) -> int:
    """Switch people on or off for dialling, in any state; `contact_ids=None` is everyone.

    Only the switch changes. A person switched on is still dialled by their own status: one
    reached, opted out or out of tries is not rung again, so "include everyone" never
    re-calls the whole list. Returns how many rows changed.
    """
    await _status_or_404(session, campaign_id)
    where = "" if contact_ids is None else " AND id = ANY(:ids)"
    # Someone the owner left out (`leave_out`) is put back only by `put_back`, so "switch
    # everyone on" cannot undo a list the owner made on purpose.
    result = await session.execute(
        text(
            "UPDATE campaign_contacts SET included = :on, updated_at = now() "
            f"WHERE campaign_id = :cid AND included <> :on AND left_out IS NULL{where}"
        ),
        {
            "cid": campaign_id,
            "on": included,
            **({} if contact_ids is None else {"ids": list(dict.fromkeys(contact_ids))}),
        },
    )
    return rowcount_of(result)


#: The most numbers one "Leave these people out" may name, and the most the list shows.
MAX_LEAVE_OUT = 1000


async def leave_out(
    session: AsyncSession, *, tenant_id: UUID, campaign_id: UUID, phones: list[str]
) -> dict[str, int]:
    """Leave these numbers out of this campaign only (W6.2): never dialled by it, whatever
    is uploaded later. The account's Do-not-call list is the legal control and is untouched.

    A number already on the list is switched off and marked `listed`. One not on it yet is
    stored switched off and marked `added`, so a later upload of it is a duplicate of this
    row (`add_contacts` dedupes on the number) and stays out. Answers how many were left
    out, how many were already out, and how many could not be read as a number."""
    status = await _status_or_404(session, campaign_id)
    if status in ("cancelled", "completed"):
        raise ProblemError.business_rule(
            "campaign_stopped",
            "This campaign has stopped, so nobody on it will be called.",
            remediation="Duplicate it to call a new list.",
        )
    seen: dict[str, None] = {}
    malformed = 0
    for raw in phones:
        phone = normalize_phone(raw)
        if phone is None:
            malformed += 1
            continue
        seen.setdefault(phone, None)
    numbers = list(seen)
    if not numbers:
        return {"left_out": 0, "already": 0, "malformed": malformed}
    already = int(
        (
            await session.execute(
                text(
                    "SELECT count(*) FROM campaign_contacts WHERE campaign_id = :cid "
                    "AND phone_e164 = ANY(:phones) AND left_out IS NOT NULL"
                ),
                {"cid": campaign_id, "phones": numbers},
            )
        ).scalar_one()
    )
    marked = rowcount_of(
        await session.execute(
            text(
                "UPDATE campaign_contacts SET included = false, left_out = 'listed', "
                "updated_at = now() WHERE campaign_id = :cid AND phone_e164 = ANY(:phones) "
                "AND left_out IS NULL"
            ),
            {"cid": campaign_id, "phones": numbers},
        )
    )
    added = rowcount_of(
        await session.execute(
            text(
                "INSERT INTO campaign_contacts (id, tenant_id, campaign_id, phone_e164, status, "
                "attempts, included, left_out, created_at, updated_at) "
                "SELECT u.id, :tid, :cid, u.phone, 'pending', 0, false, 'added', now(), now() "
                "FROM unnest(CAST(:ids AS uuid[]), CAST(:phones AS text[])) AS u(id, phone) "
                "ON CONFLICT (campaign_id, phone_e164) DO NOTHING"
            ),
            {
                "tid": tenant_id,
                "cid": campaign_id,
                "ids": [uuid7() for _ in numbers],
                "phones": numbers,
            },
        )
    )
    return {"left_out": marked + added, "already": already, "malformed": malformed}


async def put_back(session: AsyncSession, *, campaign_id: UUID, contact_ids: list[UUID]) -> int:
    """Undo `leave_out` for these people. Someone who was on the list is switched back on; a
    number that was only ever left out is removed, because nobody uploaded it to be called."""
    await _status_or_404(session, campaign_id)
    ids = list(dict.fromkeys(contact_ids))
    removed = rowcount_of(
        await session.execute(
            text(
                "DELETE FROM campaign_contacts WHERE campaign_id = :cid AND id = ANY(:ids) "
                "AND left_out = 'added' AND attempts = 0"
            ),
            {"cid": campaign_id, "ids": ids},
        )
    )
    restored = rowcount_of(
        await session.execute(
            text(
                "UPDATE campaign_contacts SET included = true, left_out = NULL, "
                "updated_at = now() WHERE campaign_id = :cid AND id = ANY(:ids) "
                "AND left_out IS NOT NULL"
            ),
            {"cid": campaign_id, "ids": ids},
        )
    )
    return removed + restored


async def left_out_people(
    session: AsyncSession, *, campaign_id: UUID, limit: int = MAX_LEAVE_OUT
) -> tuple[list[dict[str, Any]], int]:
    """The people left out of this campaign, newest first, and how many there are."""
    await _status_or_404(session, campaign_id)
    rows = (
        await session.execute(
            text(
                "SELECT id, phone_e164, name, left_out FROM campaign_contacts "
                "WHERE campaign_id = :cid AND left_out IS NOT NULL "
                "ORDER BY updated_at DESC, id LIMIT :n"
            ),
            {"cid": campaign_id, "n": limit},
        )
    ).all()
    total = int(
        (
            await session.execute(
                text(
                    "SELECT count(*) FROM campaign_contacts "
                    "WHERE campaign_id = :cid AND left_out IS NOT NULL"
                ),
                {"cid": campaign_id},
            )
        ).scalar_one()
    )
    people = [
        {"id": r[0], "phone_e164": r[1], "name": r[2], "on_list": r[3] == "listed"} for r in rows
    ]
    return people, total


async def delete_draft(session: AsyncSession, *, campaign_id: UUID) -> Literal["deleted"]:
    """Delete a draft that never dialled; refuse one with a history (`campaign_has_history`).

    A draft that never dialled and that no evidence row names is deleted, contacts and all
    (they cascade). A draft with a history (a repeating campaign that ran and was then
    unscheduled back to draft) cannot be: deleting it would orphan its calls
    (`calls.campaign_id` is no foreign key) or try to null the campaign pointer on an
    append-only evidence row (`preference_scrub_runs`), which the ledger trigger refuses.
    It is archived instead (`campaigns/archive`, F-10).

    The row is locked first, so a concurrent launch either finds it gone or waits.
    """
    row = (
        await session.execute(
            text(
                "SELECT c.status, c.launched_at IS NOT NULL "
                "  OR EXISTS (SELECT 1 FROM calls k WHERE k.campaign_id = c.id) "
                "  OR EXISTS (SELECT 1 FROM preference_scrub_runs p WHERE p.campaign_id = c.id) "
                "FROM campaigns c WHERE c.id = :cid FOR UPDATE OF c"
            ),
            {"cid": campaign_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Campaign")
    if row[0] != "draft":
        raise _not_a_draft(str(row[0]), "deleted")
    if row[1]:
        # F-10: a draft with a history is never deleted and no longer quietly cancelled
        # either; it is archived by the person who asked, through `campaigns/archive`.
        raise ProblemError.conflict(
            "campaign_has_history",
            "This campaign has already made calls, so it can't be deleted.",
            remediation="Archive it instead. Its calls and results are kept.",
        )
    await session.execute(
        text("DELETE FROM campaigns WHERE id = :cid AND status = 'draft'"), {"cid": campaign_id}
    )
    return "deleted"


async def stop_campaign(session: AsyncSession, *, campaign_id: UUID) -> bool:
    """Stop for good: running, paused or scheduled → cancelled. True when this call moved it.

    The people not yet called stay `pending` and are never dialled: the dispatcher claims
    only for `running` campaigns. A call already ringing finishes, and its result still
    lands on its contact. The repeat goes too (`schedule = NULL`), since a stopped campaign
    with a next Tuesday is not stopped. Idempotent like pause: stopping a stopped campaign
    answers success without a second audit row.

    Its waiting call-backs are called off in the same transaction, with a reason the owner
    reads on the Call-backs page and an audit row (D-914); one already ringing finishes.
    """
    moved = await transition_status(
        session,
        table="campaigns",
        entity="Campaign",
        row_id=campaign_id,
        to_status="cancelled",
        from_statuses=("running", "paused", "scheduled"),
        extra_set=(
            "schedule = NULL, auto_pause_reason = NULL, "
            "paused_by_maintenance_id = NULL, paused_by_heal_id = NULL"
        ),
    )
    if moved:
        tenant_id = (
            await session.execute(
                text("SELECT tenant_id FROM campaigns WHERE id = :cid"), {"cid": campaign_id}
            )
        ).scalar_one()
        await call_off_for_stopped_campaigns(
            session, tenant_id=UUID(str(tenant_id)), campaign_id=campaign_id
        )
        await end_campaign_agent(session, campaign_id=campaign_id)
        await integration_events.emit_campaign_status_changed(
            session, campaign_ids=[campaign_id], change="stopped"
        )
    return moved


async def duplicate_campaign(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    source_id: UUID,
    name: str | None,
    with_unreached: bool,
) -> tuple[UUID, int]:
    """A new draft from another campaign's settings; with `with_unreached`, also its
    contacts that were never reached. Returns the new id and how many contacts it got.

    The consent declaration is NOT copied: it is a statement the client makes about a list,
    and the gate asks for it again on the copy. The copilot's `campaign_clone` calls this.

    Re-calling needs the source to be finished (completed or stopped): while it runs, its
    own retries are still working through the same people. A paused source gives only the
    people whose tries ran out (`failed`, which nothing re-opens): the ones still waiting stay
    with it and are called when it is started again, so nobody is on two live lists.

    The re-call draft starts with what the source learned (`improve.carry_into_redo`): its
    best hours when measured, retries spread over the day, and the stronger opening when
    the test has named one.
    """
    row = (
        await session.execute(
            text(
                "SELECT name, agent_id, classification, number_id, dlt_template_id, "
                "concurrency, calling_hours, retry_policy, status, purpose, goal, "
                "skip_recent_days, calling_days FROM campaigns WHERE id = :cid"
            ),
            {"cid": source_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Campaign")
    if with_unreached and row[8] not in (*REDO_ALL_FROM, "paused"):
        raise ProblemError.business_rule(
            "campaign_still_running",
            "People can be called again once this campaign has finished or been stopped.",
            remediation="Let it finish its calls first, or stop it.",
        )
    prefix = "Call again: " if with_unreached else "Copy of "
    new_name = (name or f"{prefix}{row[0]}").strip()[:120]
    calling_hours = row[6] if isinstance(row[6], dict) else None
    retry_policy = row[7] if isinstance(row[7], dict) else None
    if with_unreached:
        calling_hours = await improve.redo_hours(session, source_id, calling_hours)
        retry_policy = {**(retry_policy or DEFAULT_RETRY_POLICY), "spread": True}
    campaign_id = await create_campaign(
        session,
        tenant_id=tenant_id,
        agent_id=UUID(str(row[1])),
        name=new_name,
        classification=str(row[2]),
        number_id=None if row[3] is None else UUID(str(row[3])),
        dlt_template_id=None if row[4] is None else UUID(str(row[4])),
        concurrency=int(row[5]),
        calling_hours=calling_hours,
        calling_days=list(row[12]) if row[12] is not None else None,
        retry_policy=retry_policy,
        purpose=row[9],
        goal=row[10],
    )
    # The copy skips the people its source skipped; a new campaign's default would quietly
    # change who it calls.
    await session.execute(
        text("UPDATE campaigns SET skip_recent_days = :days WHERE id = :cid"),
        {"days": row[11], "cid": campaign_id},
    )
    await copy_workspace(session, tenant_id=tenant_id, source_id=source_id, target_id=campaign_id)
    if not with_unreached:
        return campaign_id, 0
    await improve.redo_opening(session, source_id=source_id, target_id=campaign_id)
    unreached = UNREACHED_STATUSES if row[8] in REDO_ALL_FROM else REDO_FROM_PAUSED
    contacts = (
        await session.execute(
            text(
                # Someone left out of the old campaign is not someone it never reached.
                "SELECT phone_e164, name, custom FROM campaign_contacts "
                "WHERE campaign_id = :cid AND status = ANY(:unreached) AND left_out IS NULL "
                "ORDER BY created_at, id"
            ),
            {"cid": source_id, "unreached": list(unreached)},
        )
    ).all()
    result = await add_contacts(
        session,
        tenant_id=tenant_id,
        campaign_id=campaign_id,
        contacts=[
            {**(custom if isinstance(custom, dict) else {}), "phone": phone, "name": person}
            for phone, person, custom in contacts
        ],
    )
    return campaign_id, result["added"]


async def add_leads(
    session: AsyncSession, *, tenant_id: UUID, campaign_id: UUID, lead_ids: list[UUID]
) -> dict[str, int]:
    """Add CRM leads to a draft or scheduled campaign, from the leads' own records.

    The numbers are read here, server-side, so none passes through a browser or a model.
    Consent is unchanged: the campaign's own provenance declaration still covers the whole
    list and the launch gate still asks for it. `add_contacts` does the deduping, the
    India-only rule and the pre-launch status check, exactly as for a CSV.
    """
    rows = (
        await session.execute(
            text("SELECT phone_e164, name FROM leads WHERE id = ANY(:ids) AND deleted_at IS NULL"),
            {"ids": list(dict.fromkeys(lead_ids))},
        )
    ).all()
    result = await add_contacts(
        session,
        tenant_id=tenant_id,
        campaign_id=campaign_id,
        contacts=[{"phone": phone, "name": name} for phone, name in rows],
    )
    return {**result, "leads": len(rows)}


async def acknowledge_complaint_review(session: AsyncSession, *, campaign_id: UUID) -> bool:
    """Record that the client reviewed the opt-outs behind a complaint-spike pause.

    True when this call recorded it; False when it was already recorded (a second click).
    Refused when the campaign is not paused for a complaint spike, because there is
    nothing to confirm.
    """
    recorded = (
        await session.execute(
            text(
                "UPDATE campaigns SET complaint_reviewed_at = now(), updated_at = now() "
                "WHERE id = :cid AND status = 'paused' "
                "AND auto_pause_reason = 'complaint_spike' AND complaint_reviewed_at IS NULL "
                "RETURNING id"
            ),
            {"cid": campaign_id},
        )
    ).first()
    if recorded is not None:
        return True
    row = (
        await session.execute(
            text(
                "SELECT status, auto_pause_reason, complaint_reviewed_at FROM campaigns "
                "WHERE id = :cid"
            ),
            {"cid": campaign_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Campaign")
    if row[0] == "paused" and row[1] == "complaint_spike" and row[2] is not None:
        return False
    raise ProblemError.business_rule(
        "complaint_review_not_needed",
        "This campaign is not paused for a rise in opt-outs, so there is nothing to confirm.",
    )


async def assert_resumable(session: AsyncSession, *, tenant_id: UUID, campaign_id: UUID) -> None:
    """Refuse Resume while the reason for an automatic pause still holds.

    Not a compliance gate: the per-dial check is still the enforcement. These are the
    pauses whose cause a resume cannot clear, and resuming into one would only pause the
    campaign again on the next tick with the client none the wiser. The complaint-spike
    review is the founder's rule (D-773): the client must look at what the callers said
    before the calls continue.

    The row is locked so the review, the top-up resume and this read agree.
    """
    row = (
        await session.execute(
            text(
                "SELECT auto_pause_reason, complaint_reviewed_at, archived_at FROM campaigns "
                "WHERE id = :cid FOR UPDATE"
            ),
            {"cid": campaign_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Campaign")
    reason, reviewed_at, archived_at = row
    if archived_at is not None:
        # F-10: an archived campaign never dials; it is restored first (`campaigns/archive`).
        raise ProblemError.conflict(
            "campaign_archived",
            "This campaign is archived. Restore it first.",
            remediation="Restore the campaign, then resume it.",
        )
    if reason == "complaint_spike" and reviewed_at is None:
        raise ProblemError.business_rule(
            "complaint_review_required",
            "Too many people on this campaign asked not to be called. Review what they said "
            "and confirm before the calls continue.",
            remediation="Open the opt-outs on this campaign, read them, then confirm.",
        )
    if reason == "out_of_credit" and await credits_exhausted(session, tenant_id=tenant_id):
        raise ProblemError.business_rule(
            "no_credits",
            NO_CREDITS_REASON,
            remediation="Add credit. The campaign resumes by itself.",
        )
    if reason == "spend_cap" and await spend_capped(session, tenant_id=tenant_id):
        raise ProblemError.business_rule(
            "spend_cap",
            SPEND_CAP_REASON,
            remediation="Raise your monthly spending limit, then resume.",
        )


async def account_pause_reason(
    session: AsyncSession, *, tenant_id: UUID
) -> AccountPauseReason | None:
    """Should this account's running campaigns pause for money? The spending cap first,
    in the order `compliance.service.account_dial_blockers` asks them."""
    if await spend_capped(session, tenant_id=tenant_id):
        return "spend_cap"
    if await credits_exhausted(session, tenant_id=tenant_id):
        return "out_of_credit"
    return None


async def auto_pause(
    session: AsyncSession, *, tenant_id: UUID, campaign_id: UUID, reason: AccountPauseReason
) -> bool:
    """Pause a running campaign for a money reason. True when this call paused it.

    A CAS from `running`, so a campaign a person paused, stopped or that finished in the
    meantime is left alone. Audited as `system`: "who stopped the calls" has an answer
    whether it was a person or us.
    """
    try:
        paused = await set_campaign_status(
            session,
            campaign_id=campaign_id,
            to_status="paused",
            from_statuses=("running",),
            auto_pause_reason=reason,
        )
    except InvalidStatusTransitionError:
        return False
    if paused:
        await write_audit(
            session,
            action="campaign.paused",
            actor_type="system",
            tenant_id=tenant_id,
            object_type="campaign",
            object_id=str(campaign_id),
            summary={"reason": reason},
        )
        log.info("campaign_auto_paused", extra={"campaign_id": str(campaign_id), "reason": reason})
    return paused


async def resume_campaigns_after_credit(session: AsyncSession, *, tenant_id: UUID) -> list[UUID]:
    """Restart the campaigns this account's empty wallet paused. Returns the ones restarted.

    Called by the top-up job once it has re-read that the account is no longer out of
    credit. A set-based CAS on `paused` + `out_of_credit`, so a second run of the job, or a
    campaign the client stopped meanwhile, changes nothing. A campaign whose agent was
    archived while it waited stays paused: the client has to point it at another agent.
    """
    rows = (
        await session.execute(
            text(
                "UPDATE campaigns c SET status = 'running', auto_pause_reason = NULL, "
                "updated_at = now() "
                "WHERE c.status = 'paused' AND c.auto_pause_reason = 'out_of_credit' "
                "AND c.archived_at IS NULL "
                "AND EXISTS (SELECT 1 FROM agents a WHERE a.id = c.agent_id "
                "  AND a.status <> 'archived' AND a.deleted_at IS NULL) "
                "RETURNING c.id"
            )
        )
    ).all()
    resumed = [UUID(str(r[0])) for r in rows]
    await integration_events.emit_campaign_status_changed(
        session, campaign_ids=resumed, change="resumed", reason="credit_added"
    )
    for campaign_id in resumed:
        await write_audit(
            session,
            action="campaign.resumed",
            actor_type="system",
            tenant_id=tenant_id,
            object_type="campaign",
            object_id=str(campaign_id),
            summary={"reason": "credit_added"},
        )
    if resumed:
        log.info(
            "campaigns_resumed_after_credit",
            extra={"tenant_id": str(tenant_id), "count": len(resumed)},
        )
    return resumed


__all__ = [
    "MAX_CONTACTS_PER_REMOVE",
    "MAX_LEADS_PER_ADD",
    "MAX_LEAVE_OUT",
    "UNREACHED_STATUSES",
    "AccountPauseReason",
    "account_pause_reason",
    "acknowledge_complaint_review",
    "add_leads",
    "assert_resumable",
    "auto_pause",
    "delete_draft",
    "duplicate_campaign",
    "editable_values",
    "leave_out",
    "left_out_people",
    "put_back",
    "put_back_values",
    "remove_contacts",
    "resume_campaigns_after_credit",
    "stop_campaign",
    "update_draft",
]

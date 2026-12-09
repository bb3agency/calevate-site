"""Writing the business profile, and carrying every change to the client's agents (D-695).

A save replaces the sections it names, marks those setup steps done, and then brings
every agent of the client up to date IN THE SAME TRANSACTION, through the same fan-out a
knowledge publish uses (`kb/service._refresh_agents`' shape):

* the tenant's knowledge lock is taken FIRST, before any agent row (the D-689 deadlock
  fix: a knowledge publish holds this lock while it writes every agent row);
* each agent's [T0 FACTS] block is recompiled from the profile (`agents/t0.recompile_t0`),
  which mints a prompt version only when the block changed and re-publishes a live agent.
  Behind a staged script edit it re-publishes only where the prompt is the only place the
  facts are (Bolna), onto the applied script, never applying the edit;
* hours and contacts are agent CONFIGURATION too (the handover rota and the after-hours
  flag), so a live agent whose block did
  not change is re-published when one of them did;
* the languages are the STARTING reply languages of an agent created from now on
  (`agents/lifecycle.create_agent`, D-815); a save never rewrites an existing agent's own
  list, which the client changes on that agent;
* on an engine that keeps facts in its knowledge base (ThinnestAI, `agents/engine_facts`), a
  live agent whose block changed behind a staged script edit gets its new facts there,
  because there the facts are not part of the script.

The client never republishes anything by hand. An engine refusal fails the save whole,
exactly as a refused knowledge publish does, so our tables never claim facts the voice
platform does not hold.
"""

from __future__ import annotations

import json
from typing import Annotated, Any, Final, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.company_training import schedule_write
from apps.api.agents.languages import OfferedLanguage
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.db.base import uuid7
from apps.api.forwarding.service import assert_not_forwarded
from apps.api.tenancy.business_profile import (
    DAYS,
    MAX_BRANCHES,
    MAX_CONTACTS,
    MAX_FACTS,
    MAX_FAQS,
    MAX_LANGUAGES,
    MAX_SERVICES,
    MAX_STAFF,
    Branch,
    BusinessContactIn,
    BusinessFact,
    DayHours,
    Faq,
    Profile,
    ServiceItem,
    StaffMember,
    StepId,
    load_profile,
)
from apps.api.tenancy.models import PROFILE_STEPS
from apps.api.tenancy.onboarding import complete_onboarding_if_finished

log = get_logger(__name__)

#: Sections whose answers are compiled into [T0 FACTS].
FACT_STEPS: Final = frozenset(
    {"hours", "branches", "services", "faqs", "staff", "booking", "facts"}
)
#: Sections that are also agent configuration, so a live agent is re-published for them.
CONFIG_STEPS: Final = frozenset({"hours", "contacts"})
#: Sections the company training is written from (`lead_fields_draft.business_context`).
TRAINING_STEPS: Final = frozenset({"branches", "services", "faqs", "staff", "booking", "facts"})


def _whole_week(rows: list[DayHours]) -> list[DayHours]:
    seen: set[str] = set()
    for row in rows:
        if row.day in seen:
            raise ValueError(f"{row.day} appears twice.")
        seen.add(row.day)
        if not row.closed and not (row.opens and row.closes):
            raise ValueError(f"Give {row.day} an opening and a closing time, or mark it closed.")
    return rows


def _distinct_facts(rows: list[BusinessFact]) -> list[BusinessFact]:
    """Each slot answered once and each name used once: two "Delivery areas" lines would
    give an agent two answers to one question."""
    slots: set[str] = set()
    labels: set[str] = set()
    for row in rows:
        label = " ".join(row.label.split()).casefold()
        if not label:
            raise ValueError("Give each fact a name.")
        if not row.value.strip():
            raise ValueError(f"Write what callers are told about {row.label.strip()}.")
        if row.slot is not None and row.slot in slots:
            raise ValueError(f"{row.label} appears twice.")
        if label in labels:
            raise ValueError(f"{row.label} appears twice. Give each fact its own name.")
        if row.slot is not None:
            slots.add(row.slot)
        labels.add(label)
    return rows


class ProfilePatch(BaseModel):
    """The sections to replace. A section left out is untouched; a section sent is
    replaced whole (a deep merge would bring back a service the client deleted)."""

    model_config = ConfigDict(extra="forbid")

    hours: Annotated[list[DayHours], AfterValidator(_whole_week)] | None = Field(
        default=None, max_length=7
    )
    branches: list[Branch] | None = Field(default=None, max_length=MAX_BRANCHES)
    services: list[ServiceItem] | None = Field(default=None, max_length=MAX_SERVICES)
    faqs: list[Faq] | None = Field(default=None, max_length=MAX_FAQS)
    staff: list[StaffMember] | None = Field(default=None, max_length=MAX_STAFF)
    booking_rules: str | None = Field(default=None, max_length=2000)
    facts: Annotated[list[BusinessFact], AfterValidator(_distinct_facts)] | None = Field(
        default=None, max_length=MAX_FACTS
    )
    contacts: list[BusinessContactIn] | None = Field(default=None, max_length=MAX_CONTACTS)
    languages: list[OfferedLanguage] | None = Field(default=None, max_length=MAX_LANGUAGES)

    def sections(self) -> set[str]:
        """The sections this patch answers: setup steps, and `facts`, which is not a step
        of the wizard (every business answers the steps; its facts are its own)."""
        sent = self.model_fields_set
        names = {
            "hours": "hours",
            "branches": "branches",
            "services": "services",
            "faqs": "faqs",
            "staff": "staff",
            "booking_rules": "booking",
            "facts": "facts",
            "contacts": "contacts",
            "languages": "languages",
        }
        return {step for key, step in names.items() if key in sent}


_ENSURE_ROW: Final = (
    "INSERT INTO business_profiles (id, tenant_id) VALUES (:id, :tid) "
    "ON CONFLICT (tenant_id) DO NOTHING"
)


async def ensure_profile_row(session: AsyncSession, *, tenant_id: UUID) -> None:
    """Create the client's profile row on first write. Reads treat an absent row as an
    empty profile, so nothing creates one before the client answers something."""
    await session.execute(text(_ENSURE_ROW), {"id": uuid7(), "tid": tenant_id})


def hours_map(rows: list[DayHours]) -> dict[str, dict[str, str] | None]:
    by_day = {row.day: row for row in rows}
    out: dict[str, dict[str, str] | None] = {}
    for day in DAYS:
        row = by_day.get(day)
        if row is None:
            continue
        out[day] = None if row.closed else {"opens": str(row.opens), "closes": str(row.closes)}
    return out


def _tidied_facts(rows: list[BusinessFact]) -> list[BusinessFact]:
    """Each fact as one trimmed line of name and a trimmed value, so a re-save of the same
    words compares equal and mints nothing."""
    return [
        row.model_copy(update={"label": " ".join(row.label.split()), "value": row.value.strip()})
        for row in rows
    ]


def _dump(items: list[Any]) -> str:
    return json.dumps([item.model_dump(mode="json") for item in items])


#: One statement per column, spelled out: the column is never taken from a request.
_SET_SQL: Final[dict[str, str]] = {
    "hours": "UPDATE business_profiles SET hours = CAST(:v AS jsonb) WHERE tenant_id = :tid",
    "branches": "UPDATE business_profiles SET branches = CAST(:v AS jsonb) WHERE tenant_id = :tid",
    "services": "UPDATE business_profiles SET services = CAST(:v AS jsonb) WHERE tenant_id = :tid",
    "faqs": "UPDATE business_profiles SET faqs = CAST(:v AS jsonb) WHERE tenant_id = :tid",
    "staff": "UPDATE business_profiles SET staff = CAST(:v AS jsonb) WHERE tenant_id = :tid",
    "booking_rules": "UPDATE business_profiles SET booking_rules = :v WHERE tenant_id = :tid",
    "facts": "UPDATE business_profiles SET facts = CAST(:v AS jsonb) WHERE tenant_id = :tid",
    "languages": "UPDATE business_profiles SET languages = :v WHERE tenant_id = :tid",
}


async def _set(session: AsyncSession, tenant_id: UUID, column: str, value: Any) -> None:
    await session.execute(text(_SET_SQL[column]), {"v": value, "tid": tenant_id})


async def save_contacts(
    session: AsyncSession, *, tenant_id: UUID, contacts: list[BusinessContactIn]
) -> None:
    """Replace the client's escalation roster, keeping the identity of every contact sent
    back with its `id`, so each agent's handover list keeps pointing at the same people.

    A contact left out is deleted, and with it its place on every agent's list
    (`agent_handoff_members.contact_id` cascades). The agents' copies of each contact's
    name and number are refreshed in the same transaction: the dialling path reads them.
    """
    numbers = [c.phone_e164 for c in contacts]
    # A contact is where agents hand callers to a person; one that forwards to the Calevate
    # number would send them straight back (D-746).
    await assert_not_forwarded(session, numbers)
    if len(set(numbers)) != len(numbers):
        raise ProblemError.business_rule(
            "contact_duplicate_number",
            "The same phone number is listed twice.",
            remediation="Give each person their own number.",
        )
    by_phone = {
        str(row[1]): UUID(str(row[0]))
        for row in (
            await session.execute(
                text("SELECT id, phone_e164 FROM business_contacts WHERE tenant_id = :tid"),
                {"tid": tenant_id},
            )
        ).all()
    }
    existing = set(by_phone.values())
    explicit = {c.id for c in contacts if c.id is not None}
    if explicit - existing:
        raise ProblemError.not_found("Contact")
    # A contact sent without an id but with a number already on file IS that contact:
    # matching it keeps its place on every agent's list instead of silently dropping it.
    contacts = [
        c.model_copy(update={"id": by_phone[c.phone_e164]})
        if c.id is None and by_phone.get(c.phone_e164) not in (None, *explicit)
        else c
        for c in contacts
    ]
    kept = {c.id for c in contacts if c.id is not None}
    removed = existing - kept
    if removed:
        await session.execute(
            text("DELETE FROM business_contacts WHERE tenant_id = :tid AND id = ANY(:ids)"),
            {"tid": tenant_id, "ids": list(removed)},
        )
    for position, contact in enumerate(contacts):
        params = {
            "tid": tenant_id,
            "pos": position,
            "label": contact.label.strip(),
            "phone": contact.phone_e164,
            "note": (contact.note or "").strip() or None,
        }
        if contact.id is None:
            await session.execute(
                text(
                    "INSERT INTO business_contacts "
                    "(id, tenant_id, position, label, phone_e164, note) "
                    "VALUES (:id, :tid, :pos, :label, :phone, :note)"
                ),
                {**params, "id": uuid7()},
            )
        else:
            await session.execute(
                text(
                    "UPDATE business_contacts SET position = :pos, label = :label, "
                    "phone_e164 = :phone, note = :note, updated_at = now() "
                    "WHERE tenant_id = :tid AND id = :id"
                ),
                {**params, "id": contact.id},
            )
    await session.execute(
        text(
            "UPDATE agent_handoff_members m SET label = c.label, phone_e164 = c.phone_e164, "
            "updated_at = now() FROM business_contacts c "
            "WHERE c.id = m.contact_id AND m.tenant_id = :tid "
            "AND (m.label <> c.label OR m.phone_e164 <> c.phone_e164)"
        ),
        {"tid": tenant_id},
    )


def _fingerprint(profile: Profile) -> dict[str, Any]:
    """Each setup step's stored value, comparable before and after a save."""
    return {
        "hours": profile.hours,
        "branches": [b.model_dump() for b in profile.branches],
        "services": [s.model_dump() for s in profile.services],
        "faqs": [f.model_dump() for f in profile.faqs],
        "staff": [s.model_dump() for s in profile.staff],
        "booking": profile.booking_rules,
        "facts": [f.model_dump() for f in profile.facts],
        "contacts": [(c.id, c.label, c.phone_e164, c.note) for c in profile.contacts],
        "languages": profile.languages,
    }


async def save_profile(
    session: AsyncSession, *, tenant_id: UUID, patch: ProfilePatch, user_id: UUID | None
) -> tuple[set[str], int]:
    """Replace the sections in `patch` and bring every agent up to date.

    Returns (the steps answered, the number of agents that were updated).
    """
    from apps.api.kb.service import lock_tenant_knowledge

    await lock_tenant_knowledge(session, tenant_id=tenant_id)
    await ensure_profile_row(session, tenant_id=tenant_id)
    before = _fingerprint(await load_profile(session, tenant_id=tenant_id))
    sent = patch.model_fields_set
    if "hours" in sent:
        await _set(session, tenant_id, "hours", json.dumps(hours_map(patch.hours or [])))
    if "branches" in sent:
        await _set(session, tenant_id, "branches", _dump(patch.branches or []))
    if "services" in sent:
        await _set(session, tenant_id, "services", _dump(patch.services or []))
    if "faqs" in sent:
        await _set(session, tenant_id, "faqs", _dump(patch.faqs or []))
    if "staff" in sent:
        await _set(session, tenant_id, "staff", _dump(patch.staff or []))
    if "booking_rules" in sent:
        rules = (patch.booking_rules or "").strip() or None
        await _set(session, tenant_id, "booking_rules", rules)
    if "facts" in sent:
        await _set(session, tenant_id, "facts", _dump(_tidied_facts(patch.facts or [])))
    if "languages" in sent:
        languages: list[str] = []
        for tag in patch.languages or []:
            if tag not in languages:
                languages.append(tag)
        await _set(session, tenant_id, "languages", languages)
    if "contacts" in sent:
        await save_contacts(session, tenant_id=tenant_id, contacts=patch.contacts or [])
    steps = patch.sections()
    await session.execute(
        text(
            "UPDATE business_profiles SET setup_steps = setup_steps || CAST(:steps AS jsonb), "
            "setup_started_at = coalesce(setup_started_at, now()), "
            "updated_by = :uid, updated_at = now() WHERE tenant_id = :tid"
        ),
        {
            "steps": json.dumps(dict.fromkeys(steps & set(PROFILE_STEPS), "done")),
            "uid": user_id,
            "tid": tenant_id,
        },
    )
    after = _fingerprint(await load_profile(session, tenant_id=tenant_id))
    # Only what actually changed reaches the agents: re-saving a step unchanged mints no
    # prompt version and re-publishes nothing.
    changed = {step for step in after if after[step] != before[step]}
    updated = await apply_to_agents(session, tenant_id=tenant_id, changed=changed)
    if changed:
        # What the business sells may no longer match its agents' lead details (D-889).
        from apps.api.agents.field_suggestions import queue_account

        await queue_account(session, tenant_id=tenant_id)
    if "services" in changed:
        # Once it says what it sells, any business gets its core details named for it, once
        # (`agents/lead_fields.maybe_name_core_details`). Here, so every way a profile is
        # saved (the screen, Pip, onboarding) queues it.
        from apps.api.agents.lead_fields import maybe_name_core_details
        from apps.api.agents.starter_plans import maybe_write_starter_steps
        from apps.api.tenancy.profile_wording import maybe_write_profile_wording

        await maybe_name_core_details(session, tenant_id=tenant_id)
        # And each ready-made job's steps, rewritten whenever what it sells changes.
        await maybe_write_starter_steps(session, tenant_id=tenant_id)
        await maybe_write_profile_wording(session, tenant_id=tenant_id)
    if changed & TRAINING_STEPS:
        # Pip rewrites the company training from what the business now says (D-1034), and
        # the business copy (examples, capability profile) follows the same sections.
        from apps.api.tenancy.business_copy import queue_on_change

        await schedule_write(session, tenant_id, reason="profile_changed")
        await queue_on_change(session, tenant_id=tenant_id)
    # The save that completes the profile is what finishes an onboarding whose owner has
    # already joined (D-695).
    await complete_onboarding_if_finished(session, tenant_id=tenant_id)
    # Section names and a count only: the answers are the client's business detail and
    # the contacts are phone numbers (hard rule 6).
    log.info(
        "business_profile_saved",
        extra={"tenant_id": str(tenant_id), "sections": sorted(steps), "agents": updated},
    )
    return steps, updated


SetupAction = Literal["start", "skip", "dismiss"]


_SETUP_SQL: Final[dict[str, str]] = {
    "start": (
        "UPDATE business_profiles SET setup_started_at = coalesce(setup_started_at, now()), "
        "updated_at = now() WHERE tenant_id = :tid"
    ),
    # The latest hide: only evidence newer than it brings the list back (`setup_nudges`).
    "dismiss": (
        "UPDATE business_profiles SET setup_dismissed_at = now(), "
        "updated_at = now() WHERE tenant_id = :tid"
    ),
    # A step already answered stays answered: skipping it later changes nothing.
    "skip": (
        "UPDATE business_profiles SET setup_steps = CASE WHEN setup_steps ? :step "
        "THEN setup_steps ELSE setup_steps || jsonb_build_object(CAST(:step AS text), "
        "'skipped') END, setup_started_at = coalesce(setup_started_at, now()), "
        "updated_at = now() WHERE tenant_id = :tid"
    ),
}


async def record_setup(
    session: AsyncSession, *, tenant_id: UUID, action: SetupAction, step: StepId | None
) -> None:
    """Move the setup wizard's server-side progress. `skip` needs a step."""
    if action == "skip" and step is None:
        raise ProblemError.business_rule(
            "setup_step_required",
            "Pick the step you want to skip.",
            remediation="Choose a step, then press Skip again.",
        )
    await ensure_profile_row(session, tenant_id=tenant_id)
    params: dict[str, Any] = {"tid": tenant_id}
    if action == "skip":
        params["step"] = step
    await session.execute(text(_SETUP_SQL[action]), params)


# ------------------------------------------------------------------ the fan-out


_AGENT_STATE: Final = (
    "SELECT a.status, a.system_prompt_id IS NOT NULL, "
    "(a.system_prompt_id IS DISTINCT FROM a.live_prompt_id), pv.compiled_t0_context "
    "FROM agents a LEFT JOIN prompt_versions pv ON pv.id = a.system_prompt_id "
    "WHERE a.id = :aid AND a.deleted_at IS NULL"
)
#: The engine agents that speak for one agent and carry its business facts (D-1019): its
#: own while it holds one, its live lines' and its going campaigns', each with the holder
#: `sync_business_facts` files the knowledge claim under.
_FACT_HOLDERS: Final = (
    "SELECT engine_agent_ref, NULL::uuid, NULL::uuid FROM agents "
    "WHERE id = :aid AND engine_agent_ref IS NOT NULL "
    "UNION ALL SELECT engine_agent_ref, id, NULL::uuid FROM inbound_lines WHERE agent_id = :aid "
    "AND archived_at IS NULL AND published_at IS NOT NULL AND engine_agent_ref IS NOT NULL "
    "UNION ALL SELECT engine_agent_ref, NULL::uuid, id FROM campaigns WHERE agent_id = :aid "
    "AND archived_at IS NULL AND engine_agent_ref IS NOT NULL AND status = ANY(:holding)"
)


async def apply_to_agents(session: AsyncSession, *, tenant_id: UUID, changed: set[str]) -> int:
    """Bring every agent of the client up to the profile. Returns how many were touched.

    The caller holds the tenant's knowledge lock (`save_profile` takes it first).
    """
    if not changed:
        return 0
    from apps.api.agents.engine_facts import sync_business_facts
    from apps.api.agents.live_apply import queue_live_apply
    from apps.api.agents.service import CAMPAIGN_HOLDING_STATUSES
    from apps.api.agents.t0 import recompile_t0
    from apps.api.engine import acting_for, engine_for
    from apps.api.engine.hosted_platform import hosted_agent_limits
    from apps.api.kb.service import active_knowledge, knowledge_agents
    from apps.api.tenancy.business_profile import profile_fact_lines

    facts_changed = bool(changed & FACT_STEPS)
    config_changed = bool(changed & CONFIG_STEPS)
    knowledge = await active_knowledge(session, tenant_id=tenant_id)
    has_facts = bool(await profile_fact_lines(session, tenant_id=tenant_id)) or bool(knowledge)
    touched = 0
    config_reaches_live = False
    for agent_id in await knowledge_agents(session, tenant_id=tenant_id):
        row = (await session.execute(text(_AGENT_STATE), {"aid": agent_id})).first()
        if row is None:
            continue
        status, has_script, staged = str(row[0]), bool(row[1]), bool(row[2])
        live = status == "live"
        version: int | None = None
        # A scriptless agent gets its first prompt from the profile, as the old admin intake
        # did for the draft receptionist; an empty profile mints nothing.
        if facts_changed and (has_script or has_facts):
            version = await recompile_t0(
                session, tenant_id=tenant_id, agent_id=agent_id, knowledge=knowledge
            )
        if version is not None:
            touched += 1
        if not live or (version is not None and not staged):
            continue  # not on the phone, or `recompile_t0` already re-published it
        if config_changed:
            config_reaches_live = True
            if version is None:
                touched += 1
        elif version is not None:
            block = (await session.execute(text(_AGENT_STATE), {"aid": agent_id})).first()
            holders = (
                await session.execute(
                    text(_FACT_HOLDERS),
                    {"aid": agent_id, "holding": list(CAMPAIGN_HOLDING_STATUSES)},
                )
            ).all()
            for ref, line_id, campaign_id in holders:
                engine = engine_for(str(ref))
                if not hosted_agent_limits(engine).facts_in_knowledge:
                    continue
                with acting_for(str(ref)):
                    await sync_business_facts(
                        session,
                        engine,
                        agent_id=agent_id,
                        ref=str(ref),
                        facts=block[3] if block else None,
                        inbound_line_id=line_id,
                        campaign_id=campaign_id,
                    )
    if facts_changed:
        # The profile's lines are facts an agent may know by heart (D-896).
        from apps.api.agents.hot_facts import request_recompute

        await request_recompute(session, tenant_id=tenant_id)
    if config_reaches_live:
        # Hours and contacts are agent configuration read at publish time, so
        # the client's live agents are brought onto them by the live-apply seam, queued in
        # this transaction (D-720). The applied script is what is republished; a draft
        # waiting behind "Put it live" stays a draft.
        await queue_live_apply(
            session, scope="tenant", tenant_id=tenant_id, reason="business_profile"
        )
    return touched


__all__ = [
    "CONFIG_STEPS",
    "FACT_STEPS",
    "ProfilePatch",
    "SetupAction",
    "apply_to_agents",
    "ensure_profile_row",
    "hours_map",
    "record_setup",
    "save_contacts",
    "save_profile",
]

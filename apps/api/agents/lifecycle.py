"""The life of an agent: born a draft, activated, deactivated, archived, restored (D-440).

An agent is the object a business owner creates, trains and puts on their phone line, and
until this module existed it had no life of its own: `admin/service.create_organization`
minted exactly one per tenant, `publish_agent` moved it to `live`, and nothing in the tree
could move it back. `paused` was in the CHECK constraint and no code path wrote it.

WHAT THE FOUR STATES MEAN, and every one of them is enforced by a gate that already
existed rather than by a new one:

* `draft`    — being written. Never dialled, never answers: `check_dispatch` refuses
               `status <> 'live'` per contact, and the engine holds no agent for it at all.
* `live`     — the ACTIVE state. Published, verified against the engine, answering the
               numbers bound to it and dialable by a campaign.
* `paused`   — the INACTIVE state. Off the frontline and reversible: the row, the script,
               the numbers and the history all stay, and `activate` puts it back by
               republishing rather than by flipping a column.
* `archived` — retired. Never dialled, never assignable, and NOT deleted: `deleted_at` is
               the DPDP erasure column and writing it here would take the agent's own call
               history off every screen (migration e4b90d27c1f6 argues this at length).
               THE CLIENT CONSOLE CALLS THIS MOVE "DELETE" (D-527) — the founder's word,
               and the only word a business owner looks for when they are finished with
               an agent. The server vocabulary stays `archive` because the endpoint, the
               status, the audit action and the column all say it; what changed is the
               label and the fact that a WORKING agent is refused (see `archive_agent`).

WHY THE TRANSITIONS ARE A TABLE AND NOT A CHAIN OF `if`s. BACKEND-PATTERNS §5 asks for
"a central transition table + `INVALID_STATUS_TRANSITION` error", and `AGENT_TRANSITIONS`
below is the whole of the machine: which moves are legal is one dict, so a fifth state or
a new edge is one line in one place and no function carries a private opinion about it.

WHICH MOVER OWNS WHICH EDGE IS A SECOND QUESTION AND NEEDS A SECOND ANSWER — `AGENT_MOVERS`
— because two buttons end at `paused`. Deriving a mover's accepted sources from its TARGET
alone gave `restore` the `live -> paused` edge and `deactivate` the `archived -> paused`
one, which is a restore that silently switched a live agent off while its numbers went on
answering. The two tables are held together at import (`_assert_movers_partition_the_table`)
rather than by anybody remembering, so neither can grow an edge the other does not have.

WHY `activate` IS A PUBLISH AND NOT A COLUMN WRITE. "Active" is a claim about somebody
else's system — that the engine is holding this agent's script, its voice and the
truthful-answer directive — and D-64 made `publish_agent` prove that by reading the agent
back before any column says `live`. An activate that wrote `status = 'live'` directly would
be the exact defect that decision closed, one layer up. So this module never writes `live`;
it calls `publish_agent`, which earns it.

WHY `deactivate` AND `archive` REACH THE ENGINE. Taking an agent off the frontline has to
stop the phone ringing, and the phone is bound at the vendor: `phone_numbers.agent_id` is
our record of it and `bind_inbound_number` is what made it true (D-420). A paused agent
whose numbers still answer is a client's line still being picked up by an AI they switched
off — the same class of lie D-420 exists for, in the opposite direction. So both movers
release the agent's numbers, through the same function a publish uses.

WHAT THIS MODULE DELIBERATELY DOES NOT ADD: a per-agent concurrency knob. Multiple live
agents genuinely answer inbound in parallel — inbound is a per-number binding and the
vendor documents no inbound limit — but OUTBOUND parallelism is an ACCOUNT-level pool
(`engine/dial_lines.outbound_line_pool`: the engine's ceiling minus the inbound reserve,
clamped per tenant by the plan), and over-limit outbound is QUEUED by the vendor in a queue we can
neither see nor cancel. A number on an agent row would therefore be a promise nothing can
keep. The honest per-agent fact is how many numbers it answers, which is a count of
`phone_numbers`, and that is what the API returns.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from calevate_shared.config import OWN_KEY_ENGINES
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.call_handling import opening_waits_default
from apps.api.agents.company_training import schedule_first_write
from apps.api.agents.engine_choice import (
    refuse_choice_under_byok,
    require_engine_choice,
)
from apps.api.agents.languages import (
    account_languages,
    default_extra_languages,
    new_agent_language,
    published_extra_languages,
)
from apps.api.agents.models import (
    AGENT_DIRECTIONS,
    AgentDirection,
    AgentPurpose,
    AgentStatus,
    is_published,
)
from apps.api.agents.own_model import refuse_own_model_choice
from apps.api.agents.service import (
    INBOUND_SILENCE_TRUTHFUL_ANSWER,
    publish_agent,
    publishes_where_it_works,
    refuse_call_cap_out_of_range,
    retire_in_call_actions,
    route_inbound_numbers,
    route_line_numbers,
    write_ai_line,
)
from apps.api.agents.starters import JobChoice, apply_starter, direction_for, starter_jobs
from apps.api.agents.voice_pick import voice_gender
from apps.api.agents.voice_tuning import (
    DEFAULT_STUDIO_MODEL,
    fit_speed,
    is_studio_voice,
)
from apps.api.agents.write_guard import archived_refusal
from apps.api.compliance.disclosure import (
    ai_disclosure_for,
    bundled_disclosure_line,
    caller_memory_notice_for,
    is_default_ai_disclosure,
    recording_notice_for,
)
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.transition import transition_status
from apps.api.engine import get_engine
from apps.api.tenancy.business_copy import Capabilities, capabilities_for
from apps.api.tenancy.lifecycle import assert_account_open

log = get_logger(__name__)

#: THE STATE MACHINE, as one table (BACKEND-PATTERNS §5). Read it as "from → the states it
#: may reach". Everything else in this module derives from it.
#:
#: `archived -> paused` and NOT `archived -> live` is the one edge worth arguing. Coming
#: back from the archive must not put an agent on the phone in the same request: the engine
#: may have been reconfigured, deleted or drifted while the agent sat retired, and the only
#: thing that can establish what it is holding is a publish with its read-back. So a
#: restore returns the agent to the INACTIVE state and the owner activates it deliberately,
#: which runs that proof.
#:
#: `live -> archived` WAS AN EDGE AND IS NOT ANY MORE (D-527, the founder's rule stated in
#: his own words: *"if it is working it cannot be deleted unless it is decommissioned"*).
#: Retiring is what the console now calls DELETING, and a delete is the one control on the
#: agents screen a person presses by accident — so it may not, in one click, be the thing
#: that stops a business's phone being answered. Switching off is that decision, and it is
#: taken on its own, with its own button and its own audit row. What the removed edge costs
#: is one extra click on a retirement, which nobody does twice a year; what it buys is that
#: no single click on this screen can take a working line down.
#:
#: `draft -> paused` is "Ready, not taking calls" (D-838): published so it can be tried in
#: the chat, answering and placing no calls (`prepare_agent`).
AGENT_TRANSITIONS: dict[AgentStatus, frozenset[AgentStatus]] = {
    "draft": frozenset({"live", "paused", "archived"}),
    "live": frozenset({"paused"}),
    "paused": frozenset({"live", "archived"}),
    "archived": frozenset({"paused"}),
}

#: THE ONE STATE A CAMPAIGN MAY NOT NAME. Everything else is assignable, deliberately: a
#: client assembles a campaign draft — list, template, number, window — while the agent it
#: will use is still being written, and `campaigns/service.launch_blockers` refuses the
#: LAUNCH with `agent_not_live` until it is published. Archived is different in kind: there
#: is no state of the world in which that campaign becomes launchable, so binding it is a
#: dead end the client cannot diagnose, and the founder's rule is that an archived agent is
#: never assignable.
ASSIGNABLE_STATUSES: frozenset[AgentStatus] = frozenset(
    status for status in AGENT_TRANSITIONS if status != "archived"
)


#: WHICH MOVER OWNS WHICH IN-EDGE, and why `AGENT_TRANSITIONS` alone cannot say.
#:
#: The table answers "is this move legal". A mover has to answer a different question —
#: "is this move MINE" — and the two stop having the same answer the moment two buttons
#: end at one state. `deactivate` and `restore` BOTH finish at `paused`, one from `live`
#: and one from `archived`, so deriving a mover's accepted sources from its TARGET handed
#: each of them the other's edge. Both halves shipped and both were wrong:
#:
#: * **Restore on a LIVE agent returned 200 and wrote `paused`.** Restore releases no
#:   numbers — it has none to release — so our record said the agent was switched off
#:   while the voice platform went on answering every line bound to it. That is precisely
#:   the lie D-420 exists for, produced by the one button whose promise is that it is the
#:   safe, reversible half of the archive.
#: * **Deactivate on an ARCHIVED agent let it out of the archive**, under the wrong audit
#:   action (`agent.deactivated` for what was a restore) and without clearing
#:   `archived_at` — so it landed on `ck_agents_archived_at_matches_status` as an
#:   IntegrityError nobody authored rather than a refusal anybody can read. The constraint
#:   is what turned a silent un-archiving into a loud 500; it is not what should have
#:   stopped it.
#:
#: PARTITION, NOT A SECOND LIST. `_assert_movers_partition_the_table` below runs at import
#: and fails unless these edges are EXACTLY the edges of `AGENT_TRANSITIONS`: a mover
#: cannot claim an edge the table forbids, and an edge added to the table cannot be left
#: without a mover to make it. That is the property the target-keyed derivation was
#: protecting (D-104 — one rule, one spelling, no stale copy); what it could not do was
#: tell two movers apart, and this can do both.
AGENT_MOVERS: dict[str, tuple[frozenset[AgentStatus], AgentStatus]] = {
    "activate": (frozenset({"draft", "paused"}), "live"),
    "prepare": (frozenset({"draft"}), "paused"),
    "deactivate": (frozenset({"live"}), "paused"),
    "archive": (frozenset({"draft", "paused"}), "archived"),
    "restore": (frozenset({"archived"}), "paused"),
}


def _sources_for(mover: str) -> tuple[AgentStatus, ...]:
    """The states `mover` accepts, sorted so the CAS predicate is stable across runs."""
    sources, _ = AGENT_MOVERS[mover]
    return tuple(sorted(sources))


def _owners(
    movers: Mapping[str, tuple[frozenset[AgentStatus], AgentStatus]],
) -> dict[tuple[AgentStatus, AgentStatus], list[str]]:
    """`{edge: the movers claiming it}` — a LIST, because the duplicates are the finding."""
    owners: dict[tuple[AgentStatus, AgentStatus], list[str]] = {}
    for mover, (sources, target) in sorted(movers.items()):
        for source in sources:
            owners.setdefault((source, target), []).append(mover)
    return owners


def _assert_movers_partition_the_table(
    transitions: Mapping[AgentStatus, frozenset[AgentStatus]] | None = None,
    movers: Mapping[str, tuple[frozenset[AgentStatus], AgentStatus]] | None = None,
) -> None:
    """Every legal edge is made by EXACTLY ONE mover — checked at import, not in prose.

    A PARTITION and not a set equality, and the difference is the whole defect: two movers
    claiming one edge leaves the edge covered, the vocabularies agreeing and both dicts
    looking right, while the button that should refuse the move makes it instead. Set
    equality was this function's first draft and it passed on the shipped bug.

    Both arguments are injectable for `check_redaction_exposure`'s reason: a registry
    nobody can take away in a test is one nobody can prove still sees anything.
    """
    table = AGENT_TRANSITIONS if transitions is None else transitions
    owned = AGENT_MOVERS if movers is None else movers
    legal = frozenset((source, target) for source, targets in table.items() for target in targets)
    owners = _owners(owned)
    unowned = sorted(legal - set(owners))
    illegal = sorted(set(owners) - legal)
    shared = sorted((edge, names) for edge, names in owners.items() if len(names) > 1)
    if unowned or illegal or shared:
        raise AssertionError(
            "AGENT_MOVERS and AGENT_TRANSITIONS disagree about the agent lifecycle. "
            f"Claimed by no mover: {unowned}. "
            f"Claimed but not legal: {illegal}. "
            f"Claimed by more than one mover: {shared}."
        )


_assert_movers_partition_the_table()


# Only rows this tenant can see AND that the erasure path has not taken. `transition_status`
# applies it to the CAS and to the discriminating SELECT, which is what makes "erased" and
# "never existed" one answer instead of a 409 naming a status the caller may not know.
_VISIBLE = "deleted_at IS NULL"


@dataclass(frozen=True, slots=True)
class LifecycleResult:
    """What a transition did, so a route can audit the MOVE rather than the button press.

    `changed=False` is the idempotent answer — the agent already held the state asked for —
    and it is the reason this is a value rather than `None`: an audit row written for a
    second click would claim a decision nobody took, and `integrations/routes.py`'s
    `deactivate_endpoint` skips its ledger write on exactly this signal.
    """

    agent_id: UUID
    status: AgentStatus
    changed: bool
    #: How many of this agent's numbers the engine was told to stop answering. Zero on a
    #: draft (nothing was ever bound) and on an engine that cannot route numbers at all.
    numbers_released: int


def purpose_for_business(caps: Capabilities) -> AgentPurpose:
    """A new agent's purpose: `support` only for a business judged to sell nothing to its
    callers (a free app helping its registered users, a helpline); otherwise `sales`.

    Unjudged reads `sales`, by the capability profile's UNKNOWN rule: `support` withdraws the
    tone-only move to `interested`, and only a judged False withdraws anything.
    """
    return "support" if caps.sells.applies is False else "sales"


async def create_agent(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    name: str,
    direction: AgentDirection,
    language_primary: str | None,
    languages_extra: Sequence[str] | None = None,
    max_call_duration_s: int | None = None,
    starter: JobChoice | None = None,
    created_by: UUID | None = None,
) -> UUID:
    """Mint a DRAFT agent with the compliance floor already satisfied, and return its id.

    **THE ONE INSERT INTO `agents` ON ANY PATH THAT PRODUCES AN AGENT A CLIENT USES.** It
    used to live inline in `admin/service._write_tenant_root`, which was fine while a tenant
    got exactly one agent and nobody else could make another; the moment a client can create
    their own, a second INSERT is a second place that decides what a new agent is born with
    — and four of those columns are hard rule 5. `_write_tenant_root` now calls this, so the
    receptionist a new client is born with and the fifth agent they create at 11pm are the
    same object.

    THIS SENTENCE USED TO SAY "THE ONE INSERT INTO `agents` IN THIS REPOSITORY" AND THAT WAS
    NOT TRUE WHEN IT WAS WRITTEN: `scripts/restore_drill.py::_seed` inserts two agent rows
    into a scratch database so a restored copy can be compared against its source. That one
    is legitimate and now says so where it can be checked rather than where it can be
    believed — `scripts/check_compliance_invariants.py::AGENT_STATE_WRITERS` registers every
    writer of an agent's existence or status with its reason, and fails the build on a third.
    A prose claim of uniqueness is worth exactly as much as the enumeration behind it.

    **CREATION IS NOT A ROUTE AROUND THE FLOOR.** All THREE sentences are written here, from
    the language templates, and never taken from the caller: `ai_disclosure_line`,
    `recording_notice_line` and `caller_memory_notice_line` are NOT NULL with non-empty
    CHECKs, whether they are volunteered is the account's two switches (D-1021),
    `caller_memory_enabled` starts FALSE
    (D-506) and the legacy bundle is composed from the first pair by its own function. The memory
    sentence is on file from the first second of an agent's life even though nothing speaks
    it yet, which is the whole of D-507's argument for a column with no switch: turning
    memory on must never be the moment somebody discovers there is nothing to say. There is no
    argument to this function that can produce an agent without an AI disclosure on file,
    which is what the dial gate reads and what the truthful answer needs something to say.
    Wording a disclosure differently is a separate, reviewed surface — not a field on the
    create form, because the create form is the one place a client is not yet thinking
    about TRAI.

    **NO SCRIPT UNLESS THE OWNER PICKED A JOB, AND THAT IS THE POINT OF `draft`.**
    `publish_agent` refuses an agent with no prompt version by name (`agent_has_no_script`),
    so an agent created without a `starter` cannot be activated until somebody writes what
    it says; seeding a placeholder is the defect `_assert_has_a_script` exists to have
    removed. A `starter` (D-705) is not a placeholder: the owner chose a job, and
    `agents/starters.apply_starter` writes that job's ready-made script for the account's
    business type through the builder's own save, plus the type's captured details, in this
    transaction. The agent is still a draft and still needs publishing; `direction` must
    be the job's (`starters.direction_for`).

    The tenant must still be OPEN, for `publish_agent`'s reason one step earlier: an agent
    created against a churned or erased account is a row on a retention clock, and the
    account that cannot take a publish should not be manufacturing things to publish.

    `languages_extra` is the reply languages after the main one; None gives the default
    (`languages.default_extra_languages`: the business profile's languages when it lists
    any, else Telugu then English; founder 18 Oct 2026, D-815). `language_primary` None
    gives `languages.new_agent_language`: the profile's first language this account may
    choose, else the language most of its agents speak, else the platform default.
    """
    await assert_account_open(session, tenant_id=tenant_id)
    if direction not in AGENT_DIRECTIONS:
        # Unreachable through the API, whose schema is the same Literal — and asked anyway,
        # because this is also the function `admin/service` and any future importer call,
        # and `ck_agents_direction_enum` refusing it would surface as an IntegrityError
        # nobody authored.
        raise ProblemError(
            kind="validation",
            code="agent_direction_invalid",
            title="Unrecognised calling direction",
            detail=f"An agent's direction must be one of: {', '.join(AGENT_DIRECTIONS)}.",
        )
    if starter is not None:
        direction_for(starter, direction)

    # `assert_account_open` above has already 404'd an invisible or absent tenant, so this
    # read cannot be empty; `str()` is for the type, not for a case.
    org = (
        await session.execute(
            text("SELECT o.name, o.vertical_template FROM organizations o WHERE o.id = :tid"),
            {"tid": tenant_id},
        )
    ).one()
    business, vertical_template = org[0], org[1]
    account = await account_languages(session, tenant_id)
    business_languages = list(account.business)
    if language_primary is None:
        language_primary = new_agent_language(account, tenant_id=tenant_id)
    # No voice yet, so the voice's gender is not known (`ai_disclosure_for`); choosing one
    # re-renders the sentence (`_rerender_ai_line`).
    ai_line = ai_disclosure_for(language=language_primary, business=str(business), name=name)
    recording_line = recording_notice_for(language=language_primary)
    # Sentence three, in the agent's own language and written whether or not memory is on
    # (D-507). The column is NOT NULL with a non-empty CHECK and has no server default, so
    # omitting it here is an IntegrityError on every create — which is how this was found.
    memory_line = caller_memory_notice_for(language=language_primary)
    refuse_call_cap_out_of_range(max_call_duration_s)
    purpose = purpose_for_business(await capabilities_for(session, tenant_id))
    agent_id = uuid7()
    await session.execute(
        text(
            "INSERT INTO agents (id, tenant_id, name, direction, language_primary, "
            "languages_extra, "
            "disclosure_line, ai_disclosure_line, recording_notice_line, "
            "caller_memory_notice_line, "
            "max_call_duration_s, opening_waits_for_caller, purpose, "
            "status, engine, created_at, updated_at) VALUES (:id, :tid, :name, :dir, :lang, "
            ":extra, :bundle, :ai_line, :rec_line, :mem_line, :cap, :waits, :purpose, "
            "'draft', :engine, now(), now())"
        ),
        {
            "id": agent_id,
            "tid": tenant_id,
            "name": name,
            "dir": direction,
            "lang": language_primary,
            "extra": published_extra_languages(
                language_primary,
                default_extra_languages(language_primary, business_languages, tenant_id=tenant_id)
                if languages_extra is None
                else languages_extra,
                tenant_id=tenant_id,
            ),
            # Whether the sentences are volunteered is the account's switch (D-1021), so a
            # new agent follows it from its first call; both sentences are on file.
            "bundle": bundled_disclosure_line(
                ai_disclosure_line=ai_line, recording_notice_line=recording_line
            ),
            "ai_line": ai_line,
            "rec_line": recording_line,
            "mem_line": memory_line,
            "cap": max_call_duration_s,
            # By direction (D-871); the owner changes it on the agent's Settings.
            "waits": opening_waits_default(direction),
            "purpose": purpose,
            "engine": get_settings().engine,
        },
    )
    if starter is not None:
        await apply_starter(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            job=starter,
            vertical_template=vertical_template,
            business=str(business),
            created_by=created_by,
            language=language_primary,
        )
        if "call_new_leads" in starter_jobs(starter):
            # The job "Call new leads instantly" means "this agent calls new leads", and the
            # "Call new leads" Follow-up is the one place that says who does.
            from apps.api.follow_ups.service import make_new_lead_caller

            await make_new_lead_caller(
                session, tenant_id=tenant_id, agent_id=agent_id, user_id=created_by
            )
    # The client's first agent is when Pip writes the company training, in the background
    # (D-1034); here, so every way an agent is made (first run, the console, Pip, admin)
    # queues it.
    await schedule_first_write(session, tenant_id)
    log.info(
        "agent_created",
        extra={
            "agent_id": str(agent_id),
            "tenant_id": str(tenant_id),
            "direction": direction,
            "language_primary": language_primary,
            "purpose": purpose,
            "starter": None if starter is None else list(starter_jobs(starter)),
        },
    )
    return agent_id


async def first_body_from_facts(
    session: AsyncSession, *, tenant_id: UUID, agent_id: UUID, created_by: UUID | None
) -> int | None:
    """Give a new agent with no script its first prompt from the business profile and the
    published knowledge, as a profile change does for every scriptless agent
    (`tenancy/profile_service`). Nothing is written when the business has told us nothing, so
    `publish_agent` still refuses an agent that would know nothing (`agent_has_no_script`).
    Returns the version written, or None."""
    # Deferred: `agents/t0` and `kb/service` import `agents/service`, which imports this.
    from apps.api.agents.t0 import recompile_t0
    from apps.api.kb.service import active_knowledge
    from apps.api.tenancy.business_profile import profile_fact_lines

    knowledge = await active_knowledge(session, tenant_id=tenant_id)
    if not knowledge and not await profile_fact_lines(session, tenant_id=tenant_id):
        return None
    return await recompile_t0(
        session,
        tenant_id=tenant_id,
        agent_id=agent_id,
        knowledge=knowledge,
        created_by=created_by,
    )


async def _check_engine_choice(
    session: AsyncSession,
    *,
    republish: bool,
    held: tuple[str | None, str | None],
    voice: tuple[bool, str | None],
    model: tuple[bool, str | None],
) -> None:
    """Refuse an engine-catalogue choice before the column write.

    A live or ready agent is checked by the republish that follows (`publish_agent`); a
    draft is checked here, so it cannot store a voice that would refuse its first
    publish. `held` is the row's current (voice, model); `voice`/`model` are (sent, value).

    A NEW voice is checked here on every agent, published or not: the republish keeps the
    voice an agent holds even when it is no longer offered (D-880), so it cannot tell a
    voice kept from one chosen just now, and only an offered voice may be chosen.

    Clearing a choice is allowed: the adapter sends `null`, which puts the vendor agent back
    on its default (`engine/thinnest.ThinnestEngine._agent_body`). A cleared VOICE on a live
    agent is then refused by its republish (`engine_choice.VOICE_REQUIRED`), because the
    vendor's default voice bills at a band that is not on sale; a cleared model is not.
    """
    refuse_choice_under_byok(
        get_engine(),
        voice_id=voice[1] if voice[0] else None,
        model_id=model[1] if model[0] else None,
    )
    if model[0] and model[1] is not None:
        # A model of OUR key (D-764) is checked here even on a live agent: its republish
        # would otherwise fall back to the default without saying so.
        refuse_own_model_choice(get_engine(), model[1])
    new_voice = voice[0] and voice[1] is not None and voice[1] != held[0]
    if republish and not new_voice:
        return
    if not any(sent and value is not None for sent, value in (voice, model)):
        return
    await require_engine_choice(
        session,
        get_engine(),
        voice_id=voice[1] if voice[0] else held[0],
        # The held model is the engine's own only where the engine has models of its own.
        model_id=model[1]
        if model[0]
        else None
        if get_engine().name in OWN_KEY_ENGINES
        else held[1],
        held_voice_id=held[0],
    )


@publishes_where_it_works
async def update_agent(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    agent_id: UUID,
    name: str | None = None,
    direction: AgentDirection | None = None,
    language_primary: str | None = None,
    languages_extra: Sequence[str] | None = None,
    llm_model: str | None = None,
    set_llm_model: bool = False,
    engine_voice_id: str | None = None,
    set_engine_voice_id: bool = False,
    engine_model_id: str | None = None,
    set_engine_model_id: bool = False,
    purpose: AgentPurpose | None = None,
) -> None:
    """Edit the fields that describe WHAT an agent is.

    Returns nothing: the caller re-reads the agent to answer with, and a boolean nobody
    consults is a value the next reader has to work out the meaning of.

    All of them ride on `AgentConfig` — name, direction, language and the chosen model reach the
    vendor's agent object — so a live or ready agent is republished, as it stands, in the same
    transaction. That is the ordering `set_call_cap` and `set_caller_memory` already use and
    the reason it is safe: the column write happens first, the engine push second, so a vendor
    failure rolls the row back with it and our record never claims a configuration the engine was
    not sent.

    DIRECTION IS THE ONE THAT RINGS A PHONE. Republishing runs `route_inbound_numbers`,
    which BINDS this agent's numbers when it answers inbound and RELEASES them when it does
    not — so switching a `both` agent to `outbound` here actually stops it picking up,
    rather than only stopping our screens saying it does.

    An ARCHIVED agent is refused. Its script, its numbers and its history stay readable —
    that is what archiving is — but editing what a retired agent *is* changes a record
    somebody may be reading as evidence of what it was.

    `None` on a field leaves it alone, for `DisclosureIn`'s reason: a screen with three
    inputs sends whichever one moved, and a PATCH that could only send all three would make
    renaming an agent a read-modify-write race against a direction change.

    ⚠ **`llm_model` BREAKS THAT RULE AND NEEDS TWO ARGUMENTS FOR IT** (D-454). Its column
    is nullable and its NULL is a meaning — "inherit the account default" — so `None`
    cannot also stand for "leave it alone" without making the two requests
    indistinguishable. `set_llm_model` is what separates them, and it is a separate
    parameter rather than a sentinel value because a sentinel would have to travel through
    `AgentUpdateIn` and into the OpenAPI document as a type no generated client can spell.

    `purpose` is the one field the voice platform never sees: it is read after the call
    (`workers/pipeline.after_call_status`) and by the screens' wording, so changing only it
    republishes nothing.
    """
    # COLUMN NAMES, not a name->value map, which is what this was: nothing has ever read
    # the values (the log line prints `sorted(supplied)` and the emptiness check reads the
    # keys), and holding them made "supplied" unable to express the one field whose
    # supplied value is legitimately NULL.
    supplied = [
        column
        for column, value in (
            ("name", name),
            ("direction", direction),
            ("language_primary", language_primary),
            ("languages_extra", languages_extra),
            ("purpose", purpose),
        )
        if value is not None
    ]
    if set_llm_model:
        # Named here rather than by the comprehension above, because "the caller asked for
        # NULL" is a supplied field and `value is not None` cannot see it.
        supplied.append("llm_model")
    # The engine-catalogue choices carry `llm_model`'s tri-state for its reason: NULL is
    # "the engine's default", a value of its own.
    if set_engine_voice_id:
        supplied.append("engine_voice_id")
    if set_engine_model_id:
        supplied.append("engine_model_id")
    if not supplied:
        # A body that names nothing is a client bug, and answering 200 for it would write
        # an audit row describing a decision nobody took (`DisclosureIn._at_least_one`).
        raise ProblemError(
            kind="validation",
            code="agent_update_empty",
            title="Nothing to change",
            detail=(
                "Change at least one thing — the name, the direction, the main "
                "language, the language model, the voice or what the agent is for."
            ),
        )

    # The knowledge lock before the row lock, for `_lock_knowledge_first`'s reason: a live
    # agent is republished below.
    await _lock_knowledge_first(session, tenant_id=tenant_id)
    # SELECT FOR UPDATE before the write, not a bare CAS, because two things have to be
    # decided from one read: whether the agent is archived (a refusal with its own name)
    # and whether it is live (a republish). A CAS could carry the first and not the second.
    row = (
        await session.execute(
            text(
                "SELECT status, engine_agent_ref, engine_voice_id, engine_model_id, "
                "language_primary, name, studio_voice_speed FROM agents "
                "WHERE id = :aid AND deleted_at IS NULL FOR UPDATE"
            ),
            {"aid": agent_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Agent")
    if str(row[0]) == "archived":
        raise archived_refusal("edited")
    republish = is_published(row[0]) and supplied != ["purpose"]
    # The screen sends the whole reply-language list whenever any of it moved, so a main
    # language that arrives is not necessarily a new one.
    language_changed = language_primary is not None and language_primary != str(row[4])
    await _check_engine_choice(
        session,
        republish=republish,
        held=(row[2], row[3]),
        voice=(set_engine_voice_id, engine_voice_id),
        model=(set_engine_model_id, engine_model_id),
    )
    becomes_studio = (
        set_engine_voice_id and is_studio_voice(engine_voice_id) and not is_studio_voice(row[2])
    )

    # ONE STATEMENT WITH `coalesce`, NOT AN ASSEMBLED ASSIGNMENT LIST. Building
    # `SET name = :name, ...` from the fields that were supplied is the obvious shape and
    # it puts a computed fragment into `text()`, which `scripts/check_raw_sql.py` refuses on
    # principle — 493 statements in this tree run as a NOBYPASSRLS role and an injection
    # here is a `SET LOCAL` away from every account, so the rule is that the whole string is
    # typed in our source. `coalesce(:col, col)` says exactly what the signature says —
    # NULL leaves the column alone — with every column named literally.
    #
    # No rowcount check: the row is held FOR UPDATE above, so a concurrent delete cannot
    # commit before this statement runs and zero rows is not a state this can reach.
    await session.execute(
        text(
            "UPDATE agents SET name = coalesce(:name, name), "
            "direction = coalesce(:direction, direction), "
            "purpose = coalesce(:purpose, purpose), "
            "language_primary = coalesce(:language_primary, language_primary), "
            # The reply languages after the main one. Sent: replaced. Not sent: kept, less a
            # new main language, which is never also an extra one.
            "languages_extra = CASE WHEN :set_languages_extra "
            "THEN CAST(:languages_extra AS text[]) "
            "ELSE array_remove(languages_extra, CAST(:language_primary AS text)) END, "
            # NOT `coalesce`, and this is the one column where it would be wrong: a NULL
            # here is the caller ASKING for NULL, so `coalesce(:llm_model, llm_model)`
            # would silently turn "clear my choice" into "change nothing". The CASE reads
            # the second parameter — the same distinction `set_llm_model` carries all the
            # way from the request body — with both columns still named literally, which
            # is what `scripts/check_raw_sql.py` requires of every statement here.
            "llm_model = CASE WHEN :set_llm_model THEN CAST(:llm_model AS text) "
            "ELSE llm_model END, "
            "engine_voice_id = CASE WHEN :set_engine_voice_id "
            "THEN CAST(:engine_voice_id AS text) ELSE engine_voice_id END, "
            "engine_model_id = CASE WHEN :set_engine_model_id "
            "THEN CAST(:engine_model_id AS text) ELSE engine_model_id END, "
            # No default emotion (D-983): Sonic 3.6 adapts emotion and pacing to the words
            # "without SSML tags or explicit instructions" (docs.cartesia.ai tts-models/latest,
            # read 12 Nov 2026); D-843's `calm` held a whole call in one tone.
            # D-977, D-983: a voice that becomes a Studio one goes on `sonic-3.6`, unless an
            # operator set a model, so it never speaks the key's own `sonic-3`.
            "studio_voice_model = CASE WHEN CAST(:studio_default_model AS text) IS NOT NULL "
            "AND studio_voice_model IS NULL "
            "THEN CAST(:studio_default_model AS text) ELSE studio_voice_model END, "
            # D-884: the agent's speed follows it to the new voice, fitted to that rung's
            # range (`voice_tuning.fit_speed`), so the next publish sends a value it takes.
            "studio_voice_speed = CASE WHEN :set_engine_voice_id "
            "THEN CAST(:fitted_speed AS numeric) ELSE studio_voice_speed END, "
            "updated_at = now() WHERE id = :aid AND deleted_at IS NULL"
        ),
        {
            "name": name,
            "direction": direction,
            "purpose": purpose,
            "language_primary": language_primary,
            "set_languages_extra": languages_extra is not None,
            "languages_extra": (
                published_extra_languages(language_primary, languages_extra, tenant_id=tenant_id)
                if language_primary is not None and languages_extra is not None
                else list(languages_extra or ())
            ),
            "llm_model": llm_model,
            "set_llm_model": set_llm_model,
            "engine_voice_id": engine_voice_id,
            "set_engine_voice_id": set_engine_voice_id,
            "engine_model_id": engine_model_id,
            "set_engine_model_id": set_engine_model_id,
            "studio_default_model": DEFAULT_STUDIO_MODEL if becomes_studio else None,
            "fitted_speed": fit_speed(
                Decimal(str(row[6])) if row[6] is not None else None,
                studio=is_studio_voice(engine_voice_id),
            ),
            "aid": agent_id,
        },
    )
    if language_changed:
        assert language_primary is not None
        await _rewrite_notices(
            session, tenant_id=tenant_id, agent_id=agent_id, language=language_primary
        )
    elif name is not None or set_engine_voice_id:
        await _rerender_ai_line(
            session, tenant_id=tenant_id, agent_id=agent_id, old_name=str(row[5]), old_voice=row[2]
        )
    if republish:
        await publish_agent(session, tenant_id=tenant_id, agent_id=agent_id, take_calls=False)
    log.info(
        "agent_updated",
        extra={
            "agent_id": str(agent_id),
            "tenant_id": str(tenant_id),
            # Field NAMES, not values: an agent's name is a client's business copy and
            # there is nothing an operator does with it in a log line (hard rule 6's
            # neighbourhood).
            "fields": sorted(supplied),
            "republished": republish,
            "notices_rewritten": language_changed,
        },
    )


async def _rewrite_notices(
    session: AsyncSession, *, tenant_id: UUID, agent_id: UUID, language: str
) -> None:
    """Write the three notice sentences in the agent's new main language (D-838).

    From the templates `create_agent` uses, so a language change leaves the agent as a new
    agent in that language would be born, every sentence non-empty (hard rule 5). The
    toggles are left alone: which notices are SPOKEN is the owner's choice and does not
    change with the language. A sentence an experiment promoted is replaced too, because
    it was written in the old language.
    """
    business, name, voice_id, body = (
        await session.execute(
            text(
                "SELECT o.name, a.name, a.engine_voice_id, "
                "(SELECT pv.body FROM prompt_versions pv "
                "WHERE pv.id = COALESCE(a.live_prompt_id, a.system_prompt_id)) FROM agents a "
                "JOIN organizations o ON o.id = a.tenant_id WHERE a.id = :aid AND o.id = :tid"
            ),
            {"tid": tenant_id, "aid": agent_id},
        )
    ).one()
    ai_line = ai_disclosure_for(
        language=language,
        business=str(business),
        name=str(name),
        gender=await voice_gender(session, voice_id),
        body=None if body is None else str(body),
    )
    recording_line = recording_notice_for(language=language)
    await session.execute(
        text(
            "UPDATE agents SET ai_disclosure_line = :ai_line, "
            "recording_notice_line = :rec_line, caller_memory_notice_line = :mem_line, "
            "disclosure_line = :bundle, updated_at = now() "
            "WHERE id = :aid AND deleted_at IS NULL"
        ),
        {
            "aid": agent_id,
            "ai_line": ai_line,
            "rec_line": recording_line,
            "mem_line": caller_memory_notice_for(language=language),
            "bundle": bundled_disclosure_line(
                ai_disclosure_line=ai_line, recording_notice_line=recording_line
            ),
        },
    )


async def _rerender_ai_line(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    agent_id: UUID,
    old_name: str,
    old_voice: str | None,
) -> None:
    """Re-render the AI sentence after a rename or a new voice, when it is still the default
    (D-865): the default introduces the agent by name and, in Hindi, speaks in its voice's
    gender. A sentence a person wrote, or one an experiment promoted, is not the default for
    the old name and is left alone. The legacy bundle follows only where it still is the
    default bundle of the two sentences. The caller's republish puts a live agent on the new
    sentence, and refuses there if it no longer fits the greeting (D-846)."""
    row = (
        await session.execute(
            text(
                "SELECT a.ai_disclosure_line, a.recording_notice_line, "
                "a.language_primary, a.name, a.engine_voice_id, o.name, "
                "(SELECT pv.body FROM prompt_versions pv "
                "WHERE pv.id = COALESCE(a.live_prompt_id, a.system_prompt_id)) FROM agents a "
                "JOIN organizations o ON o.id = a.tenant_id WHERE a.id = :aid AND o.id = :tid"
            ),
            {"aid": agent_id, "tid": tenant_id},
        )
    ).one()
    line, recording, language, name, voice, business = (
        str(row[0]),
        str(row[1]),
        str(row[2]),
        str(row[3]),
        row[4],
        str(row[5]),
    )
    body = None if row[6] is None else str(row[6])
    if not is_default_ai_disclosure(
        line, language=language, business=business, name=old_name, body=body
    ):
        return
    gender = await voice_gender(session, voice)
    fresh = ai_disclosure_for(
        language=language, business=business, name=name, gender=gender, body=body
    )
    if fresh == line.strip():
        return
    await write_ai_line(session, agent_id=agent_id, old=line, fresh=fresh, recording=recording)
    log.info(
        "agent_ai_line_rerendered",
        extra={
            "agent_id": str(agent_id),
            "renamed": old_name != name,
            "voice_changed": old_voice != voice,
        },
    )


async def activate_agent(
    session: AsyncSession, *, tenant_id: UUID, agent_id: UUID
) -> LifecycleResult:
    """Put the agent on the frontline: `draft`/`paused` → `live`, BY PUBLISHING.

    This function writes no status. `publish_agent` does, and only after it has created or
    updated the agent at the engine and read it back to prove the engine is holding the
    script, the opening line and the truthful-answer directive (D-64). An activate that set
    `status = 'live'` itself would be a claim about the vendor derived from a fact about us,
    which is precisely what that decision removed.

    So every refusal a publish can raise is a refusal this can raise, by design and with
    better wording than a lifecycle-only check could invent: no script (`agent_has_no_script`),
    a closed account, an engine that does not host agents, a read-back that proved the
    change did not land.

    ALREADY LIVE IS SUCCESS AND PUBLISHES NOTHING (RFC 9110 §9.2.2). The caller's intent —
    be on the frontline — already holds. Re-pushing the configuration is a different intent
    with its own endpoint, and doing it here would make a double-clicked button hit the
    vendor twice.
    """
    await _lock_knowledge_first(session, tenant_id=tenant_id)
    status = await _locked_status(session, agent_id)
    if status == "archived":
        raise archived_refusal("activated")
    if status == "live":
        return LifecycleResult(agent_id=agent_id, status="live", changed=False, numbers_released=0)
    # `draft` and `paused` are what is left, and `AGENT_TRANSITIONS` says both may go live.
    # There is deliberately no third branch asserting that: it could not execute today, and
    # a defensive arm nothing can reach is a suppression in the report rather than a guard.
    # What keeps this honest when a FIFTH state is added is
    # `agent_lifecycle_test.test_activate_accepts_exactly_the_states_the_table_admits`,
    # which fails the moment the table and these two branches stop agreeing.
    await publish_agent(session, tenant_id=tenant_id, agent_id=agent_id)
    return LifecycleResult(agent_id=agent_id, status="live", changed=True, numbers_released=0)


async def prepare_agent(
    session: AsyncSession, *, tenant_id: UUID, agent_id: UUID
) -> LifecycleResult:
    """ "Ready, not taking calls" (D-838): publish the agent so it can be tried in the chat,
    without putting it on the phone. `draft` → `paused`; a `paused` agent is republished as
    it stands, so the chat tries the script it has now.

    `paused` with an engine agent IS the ready state, rather than a fifth status: it is
    published and read back like any agent, no number is bound to it
    (`publish_agent(take_calls=False)`), the dial gate places calls only for `live`, and
    switching it on later is `activate`, which asks the go-live checks and the compliance
    gate as it always did. A fifth status would have needed every reader of the column to
    learn it, for a state that differs from `paused` in nothing a caller can tell.

    A live agent is already published and is left alone: taking it off the phone is
    `deactivate`, which releases its numbers.
    """
    await _lock_knowledge_first(session, tenant_id=tenant_id)
    status = await _locked_status(session, agent_id)
    if status == "archived":
        raise archived_refusal("made ready")
    if status == "live":
        return LifecycleResult(agent_id=agent_id, status="live", changed=False, numbers_released=0)
    moved = False
    if status == "draft":
        moved = await transition_status(
            session,
            table="agents",
            entity="Agent",
            row_id=agent_id,
            to_status="paused",
            from_statuses=_sources_for("prepare"),
            visible_where=_VISIBLE,
        )
    await publish_agent(
        session,
        tenant_id=tenant_id,
        agent_id=agent_id,
        take_calls=False,
        first_publish=status == "draft",
    )
    return LifecycleResult(agent_id=agent_id, status="paused", changed=moved, numbers_released=0)


async def deactivate_agent(
    session: AsyncSession, *, tenant_id: UUID, agent_id: UUID
) -> LifecycleResult:
    """Take the agent off the frontline: `live` → `paused`, and stop the phone ringing.

    Reversible by design — the row, the script, the numbers and the history all stay, and
    `activate` republishes rather than flipping a column back.

    THE ENGINE RELEASE IS THE HALF THAT MATTERS. `check_dispatch` already refuses to DIAL a
    non-live agent on the very next tick, so outbound stops by itself; inbound does not,
    because an incoming call is answered by whatever the vendor has bound to the number and
    nothing in our database is consulted. Without the release, "paused" would mean "stops
    calling out, still picks up" — which is not what any owner pressing this means.

    `tenant_id` is taken and deliberately unused: the session is already RLS-scoped to it,
    so naming it in a predicate would prove nothing (`db/ownership.py`). It stays in the
    signature because every mover in this module takes it and because the ROUTE needs it
    for the audit row — a signature that varied per transition would make the caller
    remember which of four functions wants which arguments.
    """
    del tenant_id
    # ARCHIVED IS ITS OWN REFUSAL, and it is read under the lock rather than left to the
    # CAS. The CAS is what makes the rule true — `from_statuses` is `('live',)`, so an
    # archived row is never updated — but the answer it produces on its own is "cannot
    # move from archived to paused", which is both the wrong action to offer and the
    # wording every OTHER archived refusal in this module deliberately does not use.
    if await _locked_status(session, agent_id) == "archived":
        raise archived_refusal("deactivated")
    moved = await transition_status(
        session,
        table="agents",
        entity="Agent",
        row_id=agent_id,
        to_status="paused",
        from_statuses=_sources_for("deactivate"),
        visible_where=_VISIBLE,
    )
    # The in-call actions stay on the engine agent (D-981): a paused agent with an engine
    # agent is "ready" (D-838/D-876), and the live apply and the drift sweep put back
    # whatever a ready agent lacks, so retiring them here only made switch-off and the
    # sweeps disagree, and switching back on wait for them. No caller reaches a paused
    # agent: its numbers are released here and `check_dispatch` refuses to dial it.
    released = await _release_inbound_numbers(session, agent_id=agent_id) if moved else 0
    return LifecycleResult(
        agent_id=agent_id, status="paused", changed=moved, numbers_released=released
    )


async def archive_agent(
    session: AsyncSession, *, tenant_id: UUID, agent_id: UUID
) -> LifecycleResult:
    """Retire the agent: `draft`/`paused` → `archived`. The console's DELETE (D-527).

    WHAT SURVIVES, and it is the whole reason this is not `deleted_at`: the agent row, its
    prompt versions, its extraction schema, every `calls` row that references it
    (`calls.agent_id` is ON DELETE RESTRICT for exactly this) and its audit trail. What
    stops is dialling — `check_dispatch` refuses `status <> 'live'` — and answering, which
    is the number release below.

    **A WORKING AGENT IS REFUSED, AND THIS FUNCTION USED TO ACCEPT ONE.** `live` was a
    source until D-527: archiving did the deactivation's work in the same move, on the
    argument that a two-click retirement is one somebody abandons halfway. That argument
    survives for a button labelled *Archive*, which nobody presses in a hurry, and does
    not survive the founder's instruction that the control be a DELETE on every row of the
    roster: a delete beside every agent, one click from ending a live phone line, is the
    accident this refusal exists to make impossible. Switching off is now the separate,
    deliberate decision it always was for every other purpose — and the console offers it
    as the next step, so the extra click costs a person nothing but a moment's attention.

    **THE REFUSAL IS BY NAME, NOT BY THE CAS.** `from_statuses` is already `('draft',
    'paused')`, so a live row is never updated whatever this branch does; what the CAS
    cannot do is say WHICH state it found or what to press instead. `invalid_status_
    transition` on the one control a client uses to tidy up their account is a dead end
    (the same reasoning `deactivate_agent` and `restore_agent` state for their own
    hand-written refusals).

    **WHAT HAPPENS AT THE VOICE PLATFORM, AND WHAT DELIBERATELY DOES NOT.** The numbers are
    released (below), which is the half that matters: inbound is answered by whatever the
    vendor has bound to a number and nothing in our database is consulted, so a retired
    agent whose bindings survived would go on picking up. The vendor's AGENT OBJECT is left
    standing, and `VoiceEngine.delete_agent` is deliberately NOT called here — deleting an
    agent at Bolna destroys all of its batches and executions with it
    (VERIFIED-VENDOR-DOCS: `bolna-findings/mirror/pages/api-reference/agent/v2/delete.md`
    lines 7 and 10, read 4 Sep 2026), and those executions are the vendor-side record of
    calls we hold a retention obligation over (SECURITY-COMPLIANCE §4). An object nothing
    is bound to cannot be rung, `check_dispatch` refuses to dial it and
    `assert_assignable` refuses to put it on a campaign, so what is left standing is
    unreachable rather than loose. What it COSTS to leave standing is UNKNOWN in the strict
    sense — the mirrored vendor documentation carries no per-agent standing charge that a
    search of it found, and no reading of their live pricing page has been made from here
    (`www.bolna.ai` is egress-blocked). The one caller of `delete_agent` stays what it was:
    `agents/service.py`'s orphan compensator, whose subject is an agent minted seconds ago
    that has never taken a call.

    `archived_at` is stamped by the transition itself, in the same UPDATE as the status,
    because `ck_agents_archived_at_matches_status` makes the pair inseparable — there is no
    moment at which one is written and the other is not.

    IT REFUSES WHILE A CAMPAIGN IS STILL DIALLING THROUGH THIS AGENT, and `deactivate`
    deliberately does not. The dispatcher's per-contact gate refuses a non-live agent, but
    it refuses it CONTACT BY CONTACT: the campaign stays `running`, claims its next batch
    every tick, is refused, refunds and reschedules — for ever, showing the client a
    campaign that says "running" and calls nobody, with nothing on the screen to say why
    (`campaigns/service.launch_blockers` is the reason that state has a name, and it only
    runs at launch). Retiring an agent is not urgent enough to be worth manufacturing that;
    pausing it IS, because deactivate is the emergency brake and an incident is the worst
    possible time to be told to go and tidy up a campaign first.
    """
    # THE LOCK COMES FIRST, AND WITHOUT IT THE CHECK BELOW IS DECORATIVE. Counting
    # campaigns is a read, and a read under READ COMMITTED proves nothing about the
    # instant after it: a campaign launch that had already read this agent as `live`
    # commits its `status = 'running'` a moment later and the count never saw it. Measured,
    # not theorised — two interleaved transactions produced
    # `OUTCOME agent='archived' campaign='running'`, which is precisely the zombie this
    # function's docstring says it refuses to manufacture.
    #
    # `FOR UPDATE` here conflicts with the `FOR SHARE` that
    # `agents/lifecycle.hold_agent_for_campaign_start` takes on the two paths that write
    # `campaigns.status = 'running'`, so the two orders both end consistently: a launch in
    # flight makes this block until it commits, and the count then runs on a NEW snapshot
    # (per-statement, READ COMMITTED) and sees the running campaign it must refuse; an
    # archive in flight makes the launch block and read `archived`, which its own gate
    # names. EITHER HALF ALONE IS A NO-OP — a lock nobody conflicts with is a lock.
    #
    # Archive is the mover that did not take this, while `activate`, `deactivate` and
    # `restore` all did; taking it here also makes `agents` the FIRST row every one of
    # these paths locks, which is what keeps the ordering deadlock-free against
    # `update_agent` (agents → engine) and `launch_campaign` (agents → campaigns).
    #
    # The tenant's knowledge lock comes before even that (`_lock_knowledge_first`): the
    # withdrawal below takes it, and taken after the row it deadlocks a knowledge publish.
    await _lock_knowledge_first(session, tenant_id=tenant_id)
    if await _locked_status(session, agent_id) == "live":
        raise ProblemError.conflict(
            "agent_is_live",
            "This agent is working right now, so it cannot be deleted yet.",
            remediation=(
                "Switch it off first — that stops it answering and releases the numbers "
                "it picks up — and then delete it."
            ),
        )
    await assert_agent_retirable(session, agent_id=agent_id)
    moved = await transition_status(
        session,
        table="agents",
        entity="Agent",
        row_id=agent_id,
        to_status="archived",
        from_statuses=_sources_for("archive"),
        extra_set="archived_at = now()",
        visible_where=_VISIBLE,
    )
    released = await _release_inbound_numbers(session, agent_id=agent_id) if moved else 0
    if moved:
        ref = await _engine_agent_ref(session, agent_id)
        await retire_in_call_actions(agent_id=agent_id, ref=ref)
        # Its copies of the client's knowledge go with it (D-689): the vendor agent object
        # stays standing (see above), so its documents would otherwise stay billed and
        # claimed. Best effort; `restore_agent` republishes it, knowledge included. Imported
        # here: `kb.service` imports `agents.t0`, which imports `agents.service`.
        from apps.api.kb.service import withdraw_agent_knowledge

        await withdraw_agent_knowledge(session, tenant_id=tenant_id, agent_id=agent_id)
    return LifecycleResult(
        agent_id=agent_id, status="archived", changed=moved, numbers_released=released
    )


async def restore_agent(
    session: AsyncSession, *, tenant_id: UUID, agent_id: UUID
) -> LifecycleResult:
    """Bring an agent back out of the archive: `archived` → `paused`, BY REPUBLISHING it.

    INACTIVE, NOT ACTIVE, and the edge is argued at `AGENT_TRANSITIONS`. `paused` is the
    ready state (D-838), and archiving withdrew the agent's copies of the client's knowledge
    (`archive_agent`), so the restore republishes it (`publish_agent(take_calls=False)`,
    which carries the account's knowledge, D-689) in the same transaction as the move. The
    agent is never committed ready without that publish: a refused or failed publish rolls
    the move back, the agent stays archived, and the publish's own problem is the answer.
    We do not commit the move and publish afterwards because a ready agent the engine holds
    without its knowledge is exactly the state this prevents, and a fifth "restoring"
    status would need every reader of the column to learn it (`prepare_agent` argues the
    same about a ready status).

    No number is bound and the go-live checks are not asked: the owner switches it on next,
    deliberately.

    A RESTORE OF AN AGENT THAT IS NOT ARCHIVED IS REFUSED BY NAME, and this is the one
    refusal in the module that could not be left to the transition primitive. `restore` and
    `deactivate` share a target, so the primitive's own wording for a live agent is "cannot
    move from live to paused" — a sentence that describes the move deactivate makes every
    day, offered to somebody who pressed Restore. Worse, that move is one this function
    does not do the work for: it releases no numbers, so applying it would leave our record
    saying `paused` while the voice platform went on answering the agent's lines. So the
    state is read under the row lock and anything but `archived` (or `paused`, which is the
    intent already holding) is a conflict that says what to press instead.
    """
    # Knowledge lock before the row lock, as every publishing mover takes them.
    await _lock_knowledge_first(session, tenant_id=tenant_id)
    status = await _locked_status(session, agent_id)
    if status not in ("archived", "paused"):
        raise ProblemError.conflict(
            "agent_not_archived",
            f"This agent is {status}, not archived, so there is nothing to restore.",
            remediation=(
                "Restore only brings an agent back out of the archive. To take a live "
                "agent off the frontline, use Deactivate."
            ),
        )
    moved = await transition_status(
        session,
        table="agents",
        entity="Agent",
        row_id=agent_id,
        to_status="paused",
        from_statuses=_sources_for("restore"),
        # Cleared in the SAME statement that moves the status: the CHECK forbids a
        # non-archived row carrying an archival timestamp, so this is not tidiness.
        extra_set="archived_at = NULL",
        visible_where=_VISIBLE,
    )
    if moved:
        # After the move: the publish refuses to write an archived row.
        await publish_agent(session, tenant_id=tenant_id, agent_id=agent_id, take_calls=False)
    return LifecycleResult(agent_id=agent_id, status="paused", changed=moved, numbers_released=0)


async def assert_assignable(session: AsyncSession, agent_id: UUID) -> None:
    """Refuse an ARCHIVED agent as the subject of a campaign (the founder's rule).

    Called AFTER `db.ownership.assert_visible`, which is the tenancy question and answers
    404 for a neighbour's id; this is the lifecycle question and answers 409 for one of the
    caller's own. Splitting them keeps "not yours" and "retired" from collapsing into one
    message that is wrong for both.

    Everything except `archived` passes — see `ASSIGNABLE_STATUSES` for why a draft agent is
    deliberately still assignable and where its launch is refused instead.
    """
    status = (
        await session.execute(
            text("SELECT status FROM agents WHERE id = :aid AND deleted_at IS NULL"),
            {"aid": agent_id},
        )
    ).scalar()
    if status is None:
        raise ProblemError.not_found("Agent")
    if str(status) not in ASSIGNABLE_STATUSES:
        raise archived_refusal("used by a campaign")


async def hold_agent_for_campaign_start(session: AsyncSession, agent_id: UUID) -> None:
    """Hold this agent's row in SHARE mode until the caller's transaction ends.

    THE OTHER HALF OF `archive_agent`'S CAMPAIGN CHECK, and neither half works alone.
    `_assert_no_campaign_is_dialling` counts running and scheduled campaigns before it
    retires an agent; a campaign start reads the agent's status before it writes
    `running`. Both are reads, so under READ COMMITTED they interleave cleanly and the
    pair commits a state neither would have allowed: an `archived` agent with a `running`
    campaign, which the dispatcher then refuses contact by contact for ever while the
    client's screen says "running". Measured on two real transactions, not reasoned about.

    A LOCK AND NOT A RULE, deliberately. The rule is `assert_assignable` (the founder's
    "an archived agent is never assignable") and `launch_blockers`' `agent_archived`, and
    both already say the right sentence to the right person — a second refusal here would
    be a second wording of one rule, and `launch_blockers` is deliberately exhaustive
    rather than fail-fast, so raising from a lock would collapse its list into one 409.
    This function's whole job is to make those existing answers TRUE at the moment they
    are given.

    `FOR SHARE` and not `FOR UPDATE`: two campaigns starting against one agent do not
    conflict with each other and must not serialise, while `archive_agent`'s `FOR UPDATE`
    conflicts with both. `NOWAIT` is deliberately not used — the correct behaviour of a
    launch that meets an archive in flight is to WAIT and then be refused by name, not to
    fail with a lock error the client cannot act on.

    No row is a no-op, not a 404: whether this agent exists is the caller's own question
    and every caller already asks it (`assert_assignable`, `launch_blockers`'
    `agent_missing`). Answering it twice, in two vocabularies, is the drift this avoids.

    THE COST, stated because it is real: the agent row stays share-locked for the rest of
    the launch transaction, which includes the DNC scrub over `campaign_contacts`. An
    archive, deactivate or publish of that agent waits for it. That is the correct
    behaviour — retiring an agent halfway through its own campaign launch is the thing
    being prevented — and it is bounded by a transaction that already had to finish.
    """
    await session.execute(
        text("SELECT 1 FROM agents WHERE id = :aid AND deleted_at IS NULL FOR SHARE"),
        {"aid": agent_id},
    )


async def assert_agent_retirable(session: AsyncSession, *, agent_id: UUID) -> None:
    """`archive_agent`'s refusals that read no lock: a campaign still dialling through the
    agent, or a live Inbound line speaking for it. Read-only, so a planner can ask it
    before offering the delete."""
    await _assert_no_campaign_is_dialling(session, agent_id=agent_id)
    await _assert_no_line_is_answering(session, agent_id=agent_id)


async def _assert_no_campaign_is_dialling(session: AsyncSession, *, agent_id: UUID) -> None:
    """Refuse to retire an agent a live campaign is still working through.

    `running` and `scheduled` only. A `draft` campaign has dialled nobody and a
    `completed`/`cancelled` one is finished, so neither can produce the zombie above; a
    `scheduled` campaign is counted because it fires through the same launch path at its
    start time and would then become a running one nobody can explain.

    A `PAUSED` CAMPAIGN IS THE ONE THAT NEEDED A SECOND GUARD, NOT A WIDER ONE HERE. It has
    stopped, so archiving over it is right — but Resume is a bare CAS with no gate, so
    "pause the campaign, archive the agent, press Resume" reached the same zombie through a
    different door. Counting paused campaigns here would have closed it by making an agent
    with one abandoned campaign unretirable for ever, which is the worse trade;
    `campaigns/service.assert_agent_still_assignable` closes it at the resume instead, with
    the client's two real remedies named (D-440).
    """
    blocking = (
        await session.execute(
            text(
                "SELECT count(*) FROM campaigns "
                "WHERE agent_id = :aid AND status IN ('running', 'scheduled')"
            ),
            {"aid": agent_id},
        )
    ).scalar()
    if blocking:
        raise ProblemError.conflict(
            "agent_has_active_campaigns",
            f"This agent is still being used by {blocking} running or scheduled "
            "campaign(s), so it cannot be archived.",
            remediation=(
                "Pause or cancel those campaigns first — or switch the agent off with "
                "Deactivate, which stops it immediately and keeps it restorable."
            ),
        )


async def _assert_no_line_is_answering(session: AsyncSession, *, agent_id: UUID) -> None:
    """Refuse to retire an agent a live Inbound line still speaks for.

    A live line answers through its own engine agent while the agent it speaks for may
    never have been published itself (D-997), so the number release below, which starts
    from the agent's own engine ref, reaches none of the line's numbers. Releasing them
    here instead would leave a line that says it is live and answers nobody, the zombie
    `_assert_no_campaign_is_dialling` refuses for campaigns. A draft line is not counted:
    it answers nobody, and `publish_line` refuses to put it live for a deleted agent.
    """
    live = (
        await session.execute(
            text(
                "SELECT count(*) FROM inbound_lines "
                "WHERE agent_id = :aid AND archived_at IS NULL AND published_at IS NOT NULL"
            ),
            {"aid": agent_id},
        )
    ).scalar_one()
    if live:
        raise ProblemError.conflict(
            "agent_has_live_lines",
            f"This agent is answering on {live} live Inbound line(s), so it cannot be deleted yet.",
            remediation=(
                "Choose another agent for those lines, or delete the lines, and then delete "
                "this agent."
            ),
        )


async def _engine_agent_ref(session: AsyncSession, agent_id: UUID) -> str | None:
    ref = (
        await session.execute(
            text("SELECT engine_agent_ref FROM agents WHERE id = :aid"), {"aid": agent_id}
        )
    ).scalar()
    return str(ref) if ref else None


async def _lock_knowledge_first(session: AsyncSession, *, tenant_id: UUID) -> None:
    """Take the tenant's knowledge lock before this transaction locks any agent row.

    A knowledge publish holds `kb/service.lock_tenant_knowledge` and then writes every agent
    row; a mover that held its agent row and then took the knowledge lock (the republish's
    `engine_facts.sync_business_facts`, archiving's `withdraw_agent_knowledge`) closed a
    cycle that PostgreSQL broke by aborting one side. Taken first, the mover waits for the
    publish instead, and the later takes are re-entrant.
    """
    # Imported here: `kb.service` imports `agents.t0`, which imports `agents.service`.
    from apps.api.kb.service import lock_tenant_knowledge

    await lock_tenant_knowledge(session, tenant_id=tenant_id)


async def _locked_status(session: AsyncSession, agent_id: UUID) -> str:
    """This agent's status under a row lock, or a 404 — the read every mover starts from.

    `FOR UPDATE` for `_load_agent`'s reason: activate reads a status and then publishes,
    which is a read-then-write over `engine_agent_ref`, and two of them interleaving
    manufacture an orphan agent at the vendor that we are billed for and cannot address.
    """
    row = (
        await session.execute(
            text("SELECT status FROM agents WHERE id = :aid AND deleted_at IS NULL FOR UPDATE"),
            {"aid": agent_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Agent")
    return str(row[0])


async def _has_live_line_numbers(session: AsyncSession, *, agent_id: UUID) -> bool:
    found = await session.execute(text(_LIVE_LINES_WITH_NUMBERS_SQL), {"aid": agent_id})
    return found.first() is not None


async def _release_inbound_numbers(session: AsyncSession, *, agent_id: UUID) -> int:
    """Tell the engine this agent answers nothing, and report how many numbers moved.

    Through `route_inbound_numbers` rather than a loop of its own: that function already
    owns the capability check, the per-number alarm and the hard-rule-6 logging, and a
    second implementation of "stop answering" is the copy that would miss one of the three.
    `answers=False` is the release arm it was built with — an agent republished as
    `outbound` uses the same path for the same reason.

    A failure here alarms and does NOT undo the transition, which is `route_inbound_numbers`'
    own contract: the client asked for this agent to be off, our record says it is off, and
    a named alarm per number tells an operator exactly which line is still answering. What
    is not acceptable is neither, which is what happened before this call existed.
    """
    ref = (
        await session.execute(
            text("SELECT engine_agent_ref FROM agents WHERE id = :aid"), {"aid": agent_id}
        )
    ).scalar()
    if not ref and not await _has_live_line_numbers(session, agent_id=agent_id):
        # Neither an engine agent of its own nor a live line's: nothing at the engine can
        # be answering for this agent, so there is no vendor call worth making.
        return 0
    # The release arm never reads `ref`: an agent whose live lines hold the engine agents
    # (D-1019) releases their numbers all the same.
    routing = await route_inbound_numbers(
        session, get_engine(), agent_id=agent_id, ref=str(ref or ""), answers=False
    )
    return routing.released


# --- the account closing and reopening (D-538's open half) -----------------------------
#
# Closing an account leaves its agents `live` and their rows untouched, so that an undo
# inside the grace window puts the client back exactly as they were. What must stop is the
# phone being answered, and that is a carrier fact: so the close DETACHES every number from
# its agent and the reopen re-attaches the ones a live answering agent held. Detach, not
# release: whether a client's number is released or ported is theirs to say (FLOWS §9), and
# a released number cannot be taken back.

#: Every agent of this account that has numbers attached, its own and its lines' alike
#: (a line's numbers carry its agent). Whether the agent holds an engine agent of its own is
#: not asked (D-1019): a live line's engine agent answers its numbers either way. Paused and
#: archived agents are included: their numbers should already be detached, and detaching a
#: number twice costs a round trip, while skipping one that a failed release left attached
#: costs a caller reaching a closed business.
_ACCOUNT_NUMBER_AGENTS_SQL = (
    "SELECT DISTINCT a.id, a.engine_agent_ref FROM agents a "
    "JOIN phone_numbers n ON n.agent_id = a.id ORDER BY a.id"
)

#: The agents whose numbers a reopen re-attaches: live, and not silenced for running without
#: the truthful-answer rule — that silence is an unbind of its own, and a reopen must not
#: undo it (`agents/service.reconcile_inbound_truthful_answer`). With whether each answers
#: as itself, which only an agent holding its own engine agent can.
_ACCOUNT_ANSWERING_AGENTS_SQL = (
    "SELECT id, engine_agent_ref, direction IN ('inbound', 'both') FROM agents "
    "WHERE status = 'live' AND deleted_at IS NULL AND archived_at IS NULL "
    "AND inbound_silence_reason IS DISTINCT FROM :truthful ORDER BY id"
)

#: One agent's live lines that hold numbers, which a reopen points back at their own
#: engine agents.
_LIVE_LINES_WITH_NUMBERS_SQL = (
    "SELECT l.id FROM inbound_lines l WHERE l.agent_id = :aid AND l.archived_at IS NULL "
    "AND l.published_at IS NOT NULL AND EXISTS (SELECT 1 FROM phone_numbers n "
    "WHERE n.inbound_line_id = l.id AND n.released_at IS NULL) ORDER BY l.created_at, l.id"
)


@dataclass(frozen=True, slots=True)
class AccountNumbers:
    """What closing or reopening an account did to its numbers at the carrier."""

    #: Numbers detached (close) or attached (reopen).
    moved: int
    #: Numbers the carrier could not be reached about. Each raised its own alarm.
    failed: int
    #: Numbers not attempted because the carrier cannot route numbers at all.
    unsupported: int


async def release_account_numbers(session: AsyncSession) -> AccountNumbers:
    """Detach every number of the account `session` is scoped to from its agent.

    A failure alarms per number (`engine_inbound_binding_failed`) and does NOT undo the
    close, `route_inbound_numbers`' contract: the account is closed either way, and the
    worker's session read refuses the call that still arrives.
    """
    engine = get_engine()
    moved = failed = unsupported = 0
    for agent_id, ref in (await session.execute(text(_ACCOUNT_NUMBER_AGENTS_SQL))).all():
        # The release arm never reads `ref` (`_apply_inbound_bindings`): a detach names the
        # number, so an agent without an engine agent of its own releases its lines' too.
        routing = await route_inbound_numbers(
            session, engine, agent_id=UUID(str(agent_id)), ref=str(ref or ""), answers=False
        )
        moved += routing.released
        failed += routing.failed
        unsupported += routing.unsupported
    return AccountNumbers(moved=moved, failed=failed, unsupported=unsupported)


async def restore_account_numbers(session: AsyncSession) -> AccountNumbers:
    """Re-attach the numbers of every live answering agent of the reopened account.

    Not a republish: the account was closed, not the agents, and the engine still holds
    what was last published and verified for each of them.
    """
    engine = get_engine()
    moved = failed = unsupported = 0
    rows = (
        await session.execute(
            text(_ACCOUNT_ANSWERING_AGENTS_SQL), {"truthful": INBOUND_SILENCE_TRUTHFUL_ANSWER}
        )
    ).all()
    for agent_id, ref, answers_itself in rows:
        aid = UUID(str(agent_id))
        if ref and answers_itself:
            routings = [
                await route_inbound_numbers(
                    session, engine, agent_id=aid, ref=str(ref), answers=True
                )
            ]
        else:
            # No engine agent of its own to answer with (D-1019), or it does not answer as
            # itself: only its live lines' numbers go back, each to its line's engine agent.
            lines = (
                await session.execute(text(_LIVE_LINES_WITH_NUMBERS_SQL), {"aid": aid})
            ).scalars()
            routings = [
                await route_line_numbers(session, line_id=UUID(str(line_id)))
                for line_id in list(lines)
            ]
        for routing in routings:
            moved += routing.bound
            failed += routing.failed
            unsupported += routing.unsupported
    return AccountNumbers(moved=moved, failed=failed, unsupported=unsupported)


__all__ = [
    "AGENT_TRANSITIONS",
    "ASSIGNABLE_STATUSES",
    "AccountNumbers",
    "LifecycleResult",
    "activate_agent",
    "archive_agent",
    "assert_agent_retirable",
    "assert_assignable",
    "create_agent",
    "deactivate_agent",
    "first_body_from_facts",
    "hold_agent_for_campaign_start",
    "prepare_agent",
    "release_account_numbers",
    "restore_account_numbers",
    "restore_agent",
    "update_agent",
]

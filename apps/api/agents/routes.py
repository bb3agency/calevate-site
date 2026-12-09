"""Agent endpoints. Reads are client-realm; publish is admin-only.

D-21 draws the control boundary and it is enforced here: clients CAN see their agents,
but editing an extraction schema is admin-only, because a schema change regenerates
prompt hints and needs a regression run — that routes through us, which is the
managed-service moat, not an oversight.

WHY THIS ROUTER HAS NO PREFIX
-----------------------------
It carries paths in two spaces — the client realm's `/v1/agents` reads and ONE admin
mutation under `/v1/admin/tenants/{tenant_id}/...` — so a shared prefix could only
describe one of them. The new admin path
does not collide with anything on `admin/routes.py`: its `/tenants/{tenant_id}/...`
routes all take a different literal third segment (`kb`, `numbers`, `margin`, ...).

WHY PUBLISH NAMES ITS TENANT IN THE PATH
----------------------------------------
It used to be `POST /v1/agents/{agent_id}/publish`, inferring the tenant from
`Principal.tenant_id`, and in that shape it was **un-callable** — verified against the
live app, not reasoned about:

- WITHOUT `X-Impersonate-Org`: 401. Its `Depends(db)` resolves through `tenant_of` ->
  `current_any`, which without the impersonation header falls through to the CLIENT
  verifier and rejects an admin token ("not valid for this realm").
- WITH the header: 403, AT THE TIME. The principal resolved, but D-22 made impersonation
  READ-ONLY and `requires()` refused every `MUTATING_PERMISSIONS` entry — `agents:write`
  included — whenever that header was present. ⚠ D-587 reversed that half, so this route
  IS now reachable with the header; the fix below was never about the refusal and does
  not change.

So its `assert principal.tenant_id is not None` was unreachable code guarding a door
nobody could reach. The fix was NOT to loosen the rule but to stop inferring the tenant:
name it in the path and enter its RLS scope explicitly, which is what makes the act
self-documenting whichever session the operator happens to be holding — exactly as
`admin/routes.py` does above `approve_kb` ("the tenant is named in the PATH rather than
inferred from a session, which makes every approval self-documenting in the audit log")
and as `agents/prompt_routes.py` already does at
`/v1/admin/tenants/{tenant_id}/agents/{agent_id}/prompt`. Publish now sits beside it.

⚠ The path changed, so the OpenAPI snapshot and the generated TS client are stale
until someone regenerates them (`pnpm gen:api`) — deliberately not done here.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, cast, get_args
from uuid import UUID

from calevate_shared.engine import LlmTier
from calevate_shared.extraction import OutcomeTag
from calevate_shared.lead_fields import with_core
from fastapi import APIRouter, Depends, Query, Request
from fastapi import status as http_status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.config import JsonDict
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents import lifecycle, roster, script_builder, starters
from apps.api.agents.business_fit import business_fit
from apps.api.agents.call_rules import OPENING_LINE_MAX_CHARS

# The languages the product sells, imported rather than respelled. `OfferedLanguage` and
# not the bare `Literal`: same OpenAPI enum, and a refusal written for the person holding
# the request — pydantic's own "Input should be 'te-IN', ..." is dropped by the validation
# handler on purpose (`core/errors._LIBRARY_PHRASINGS`), so a bare Literal here refuses
# `xx-IN` with a field name and no reason.
from apps.api.agents.languages import (
    LANGUAGE_LABELS,
    MAX_REPLY_LANGUAGES,
    Language,
    OfferedLanguage,
    account_languages,
    client_language_tags,
    default_extra_languages,
    new_agent_language,
    reply_languages_refusal,
)
from apps.api.agents.lead_fields import has_business_fields, starting_business_fields
from apps.api.agents.llm_tiers import engine_model_from_client, resolve_agent_tier
from apps.api.agents.models import (
    CALL_CAP_MAX_S,
    CALL_CAP_MIN_S,
    AgentDirection,
    AgentPurpose,
    AgentStatus,
)
from apps.api.agents.publishing import (
    ACCOUNT_NOTICE_RESPONSES,
    audit_action_for,
    set_account_notices,
    set_caller_has_screen,
    set_caller_memory,
)
from apps.api.agents.schemas import AgentOut
from apps.api.agents.service import publish_agent
from apps.api.agents.starter_plans import stored_plans
from apps.api.agents.starters import StarterJob
from apps.api.compliance.audit import write_audit
from apps.api.compliance.call_notices import read_account_notices
from apps.api.compliance.caller_memory import CALLER_MEMORY_ATTESTATION, CALLER_MEMORY_ATTESTATIONS
from apps.api.compliance.disclosure import truthful_answer_promise
from apps.api.core.auth import assert_view_as_may, client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import admin_db, db
from apps.api.core.errors import ProblemError
from apps.api.core.rbac import permission_meta
from apps.api.db.session import tenant_session
from apps.api.engine import engine_capabilities
from apps.api.tenancy.core_labels import core_labels

#: The four outcome tags, zero-filled into every `AgentStatsOut.outcomes` so a screen never
#: has to guard a missing key. Derived from the contract's Literal, never retyped (D-104):
#: `crm/models.OUTCOME_TAGS` renders the CHECK from the same type, so this map and the
#: column cannot come to disagree about what an outcome is.
OUTCOME_TAGS: tuple[str, ...] = get_args(OutcomeTag)

# No prefix — see the module docstring: the reads and the admin mutation live in
# different path spaces.
router = APIRouter(tags=["agents"])

Session = Annotated[AsyncSession, Depends(db)]
# Reads the tenant DIRECTORY cross-tenant so the audit row can be written on it; it
# unlocks no agent rows. The publish itself runs under `tenant_session`, in that
# tenant's own RLS scope.
AdminSession = Annotated[AsyncSession, Depends(admin_db)]


class PublishOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: UUID
    #: Null for an agent that holds no engine agent of its own (D-1019): it answers and calls
    #: through its live inbound lines and running campaigns.
    engine_agent_ref: str | None
    status: str


@router.get(
    "/v1/agents",
    response_model=list[AgentOut],
    openapi_extra=permission_meta("agents:read"),
    summary="This account's agents — active, inactive, draft, or the archive",
    description=(
        "`status` selects one bucket: `live` (active — on the frontline), `paused` "
        "(inactive — switched off, reversible), `draft` (being written, never published) "
        "or `archived` (retired).\n\n"
        "**Omitting `status` returns everything EXCEPT archived agents.** The archive is "
        "history: it grows without limit while the working roster does not, so a default "
        "of 'everything' would let retired agents push live ones past the page bound. Ask "
        "for `status=archived` to read it."
    ),
)
async def list_agents(
    session: Session,
    # Bounded (D-302), at the service's own ceiling rather than at a number retyped here:
    # the query and its bound moved together, and two spellings of a page limit is how a
    # route comes to promise a page the reader will not serve.
    limit: int = Query(roster.AGENT_ROSTER_LIMIT, ge=1, le=roster.AGENT_ROSTER_LIMIT),
    status: AgentStatus | None = Query(None),
    principal: Principal = Depends(requires("agents:read")),
) -> list[AgentOut]:
    """One roster query, one optional bucket (D-440) — `service.list_agents`, which is
    where the ordering and the archive default are argued.

    THE DEFAULT HIDES THE ARCHIVE, and the `description` above says so in the OpenAPI so
    the UI does not have to discover it.
    """
    agents = await roster.list_agents(session, limit=limit, status=status)
    return [_for_reader(agent, principal) for agent in agents]


def _for_reader(agent: AgentOut, principal: Principal) -> AgentOut:
    """The row as this person may read it: only an operator is told which engine it is on."""
    return agent if principal.realm == "admin" else agent.model_copy(update={"engine": None})


class StarterPreviewOut(BaseModel):
    """One ready-made agent as the "pick a job" screen shows it before creating (D-705)."""

    model_config = ConfigDict(extra="forbid")

    job: StarterJob
    #: The calling direction this job creates the agent with.
    direction: AgentDirection
    #: A name to prefill; the owner may change it. `POST /v1/agents` still takes `name`.
    name_suggestion: str
    #: The script's steps, as short titles in call order.
    step_titles: list[str]
    #: True when those steps were written for this business; false shows the job's own
    #: steps until they are (they are written once the business says what it sells).
    steps_written: bool
    #: The labels of the details the agent captures into each lead.
    captured_details: list[str]


class StartersOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The business type these starters are written for: the account's own, or `custom`
    #: when the account has none the catalogue knows.
    vertical: str
    #: False when a new agent would capture only the core details: a custom business whose
    #: owner has not kept the details drafted for it yet (Settings, Lead details).
    business_details: bool
    starters: list[StarterPreviewOut]


@router.get(
    "/v1/agents/starters",
    response_model=StartersOut,
    openapi_extra=permission_meta("agents:read"),
    summary="Preview the ready-made agents for this account's business type",
    description=(
        "What `POST /v1/agents` with `starter` would create, for YOUR account's business "
        "type: the suggested name, the script's step titles and the details the agent "
        "captures. There is no opening line here: it is written for the business after the "
        "agent is created (D-965). `job` narrows it to one job; omitted, every job is "
        'returned ("Answer my calls" first). Every job is open on a free trial: a test call '
        "rings the owner from any ready agent (D-853, D-855). Nothing is created by this read."
    ),
)
async def list_starters(
    session: Session,
    job: StarterJob | None = Query(None),
    principal: Principal = Depends(requires("agents:read")),
) -> StartersOut:
    """Read-only, and only ever for the caller's own account: the business type comes from
    the account row under the caller's RLS session, never from the request."""
    assert principal.tenant_id is not None  # client realm; `requires()` resolves it
    org = (
        await session.execute(
            text("SELECT name, vertical_template FROM organizations WHERE id = :tid"),
            {"tid": principal.tenant_id},
        )
    ).first()
    if org is None:
        raise ProblemError.not_found("Account")
    vertical = starters.vertical_of(org[1])
    # What a new agent of THIS account captures: the core, then the account's own business
    # fields (`agents/lead_fields`), the same set `starters.apply_starter` writes.
    business = await starting_business_fields(
        session, tenant_id=principal.tenant_id, vertical=None if org[1] is None else str(org[1])
    )
    named = await core_labels(session, tenant_id=principal.tenant_id)
    labels = [field.label for field in with_core(business, named)]
    own_details = await has_business_fields(
        session, tenant_id=principal.tenant_id, vertical=None if org[1] is None else str(org[1])
    )
    jobs = starters.STARTER_JOBS if job is None else (job,)
    fit = await business_fit(session, principal.tenant_id)
    plans = await stored_plans(
        session, tenant_id=principal.tenant_id, shapes=starters.JOB_STEP_COUNTS
    )
    return StartersOut(
        vertical=vertical,
        business_details=own_details,
        starters=[
            StarterPreviewOut(
                job=each.job,
                direction=starters.JOB_DIRECTION[each.job],
                name_suggestion=each.name_suggestion,
                step_titles=[step.title for step in each.planned(plans.get(each.job)).steps],
                steps_written=each.job in plans,
                captured_details=labels,
            )
            for each in (starters.starter_for(vertical, j, fit) for j in jobs)
        ],
    )


class AgentStatsOut(BaseModel):
    """What one agent has actually done — the numbers a roster card shows (D-440).

    A SEPARATE ROUTE FROM THE ROSTER, deliberately. The roster is opened on every
    navigation and reads a handful of small rows; this aggregates `calls`, which is the
    biggest table a tenant owns and the one that only ever grows. Folding it into
    `AgentOut` would make the cheapest screen in the product pay for the most expensive
    query on every render, and nothing about an agent's identity depends on it.

    Lifetime figures, not a window. A window is a second decision (how long? whose
    timezone?) that every caller would then have to agree with, and "this agent has taken
    4,102 calls" is the number a business owner asked for. `last_call_at` is what answers
    "is this one still being used", which is the question a window was standing in for.
    """

    model_config = ConfigDict(extra="forbid")

    agent_id: UUID
    status: AgentStatus
    calls_total: int
    calls_inbound: int
    calls_outbound: int
    #: Calls the engine reported as `completed`. NOT "successful" — a completed call may
    #: have gone badly; it is the one that connected and ran to its end, as opposed to
    #: `no_answer`, `busy`, `voicemail` or `failed`.
    calls_connected: int
    #: Keyed by every value of `OUTCOME_TAGS` and zero-filled, so a screen can index it
    #: without guarding. A call the post-call pipeline has not tagged (or could not) is in
    #: `calls_total` and in none of these — the difference is calls awaiting extraction.
    #: NO DEFAULT, deliberately: a field with one is `outcomes?:` in the generated client,
    #: and every screen then guards a value the server always sends.
    outcomes: dict[str, int]
    #: LAST ACTIVE. When this agent's most recent call started (as every call list shows it),
    #: falling back to when we filed it — a queued dial that never rang still says the
    #: agent was used. NULL means it has never taken a call.
    last_call_at: datetime | None


@router.get(
    "/v1/agents/stats",
    response_model=list[AgentStatsOut],
    openapi_extra=permission_meta("agents:read"),
    summary="Call counts, outcomes and last-active for each of this account's agents",
)
async def agent_stats(
    session: Session,
    limit: int = Query(200, ge=1, le=200),
    _: Principal = Depends(requires("agents:read")),
) -> list[AgentStatsOut]:
    """One row per agent INCLUDING the archived ones, which is the opposite default to the
    roster above and is not an inconsistency.

    The roster answers "what can I work with", so the archive is noise. This answers "what
    has happened", and an archived agent's history is the largest part of the answer — a
    client who retired their old receptionist last week still needs the 4,000 calls it took
    to be somewhere. Nothing here is unbounded either way: it is one row per agent, and the
    agent list is what the `LIMIT` bounds.

    TWO QUERIES, NOT ONE, and the reason is which columns the tag counts would force into a
    GROUP BY. Counting outcomes in the first statement means naming each tag in a
    `FILTER (WHERE outcome_tag = '...')`, which retypes a vocabulary that already exists as
    a `Literal` (D-104) — the second statement groups by the tag instead, so the four names
    appear nowhere in this file's SQL and a fifth outcome needs no edit here at all.

    LEFT JOINed from `agents`, so an agent that has never taken a call is a row of zeroes
    rather than a gap the caller has to interpret.
    """
    totals = (
        await session.execute(
            text(
                "SELECT a.id, a.status, count(c.id), "
                "count(c.id) FILTER (WHERE c.direction = 'inbound'), "
                "count(c.id) FILTER (WHERE c.direction = 'outbound'), "
                "count(c.id) FILTER (WHERE c.status = 'completed'), "
                # When the call STARTED, as every call list shows it (L3-18): the end time
                # put the same call two minutes apart on one screen.
                "max(coalesce(c.started_at, c.created_at)) "
                "FROM agents a LEFT JOIN calls c ON c.agent_id = a.id "
                "AND c.forwarding_test_id IS NULL "
                "WHERE a.deleted_at IS NULL "
                "GROUP BY a.id, a.status, a.created_at "
                "ORDER BY a.created_at LIMIT :limit"
            ),
            {"limit": limit},
        )
    ).all()
    tagged = (
        await session.execute(
            text(
                "SELECT c.agent_id, c.outcome_tag, count(*) FROM calls c "
                "WHERE c.outcome_tag IS NOT NULL AND c.forwarding_test_id IS NULL "
                "GROUP BY c.agent_id, c.outcome_tag"
            )
        )
    ).all()
    by_agent: dict[UUID, dict[str, int]] = {}
    for agent_id, tag, count in tagged:
        by_agent.setdefault(agent_id, {})[str(tag)] = int(count)
    return [
        AgentStatsOut(
            agent_id=row[0],
            status=row[1],
            calls_total=int(row[2]),
            calls_inbound=int(row[3]),
            calls_outbound=int(row[4]),
            calls_connected=int(row[5]),
            outcomes={tag: by_agent.get(row[0], {}).get(tag, 0) for tag in OUTCOME_TAGS},
            last_call_at=row[6],
        )
        for row in totals
    ]


class AgentLanguageOut(BaseModel):
    tag: Language
    name: str
    #: The languages a new agent with this main language also replies in unless its creator
    #: chooses others: the business profile's languages, else the default pair
    #: (`languages.default_extra_languages`), after the main one, at most three.
    default_extra: list[Language]


class AgentLanguagesOut(BaseModel):
    #: In the order a picker shows them: the platform's starting language first, then the
    #: rest of the languages this account may choose.
    languages: list[AgentLanguageOut]
    #: The main language a new agent of this account starts in (`languages.new_agent_
    #: language`): the business profile's first language, else the one most of its agents
    #: speak, else the platform's starting language. Every pre-filled picker reads this.
    new_agent_language: Language


@router.get(
    "/v1/agents/languages",
    response_model=AgentLanguagesOut,
    openapi_extra=permission_meta("agents:read"),
    summary="The languages this account's agents may speak",
    description=(
        "What every language picker offers and what `language_primary` and "
        "`reply_languages` accept for this account right now."
    ),
)
async def agent_languages(
    session: Session,
    principal: Principal = Depends(requires("agents:read")),
) -> AgentLanguagesOut:
    """Server-decided, so a language held back by the console (D-855) is never drawn, and
    the defaults a screen pre-fills are the create path's own, not re-derived in the
    browser."""
    tenant_id = principal.tenant_id
    assert tenant_id is not None  # client realm; `requires()` resolves it
    account = await account_languages(session, tenant_id)
    return AgentLanguagesOut(
        languages=[
            AgentLanguageOut(
                tag=cast("Language", tag),
                name=LANGUAGE_LABELS[tag],
                default_extra=[
                    cast("Language", extra)
                    for extra in default_extra_languages(tag, account.business, tenant_id=tenant_id)
                ],
            )
            for tag in client_language_tags(tenant_id)
        ],
        new_agent_language=cast("Language", new_agent_language(account, tenant_id=tenant_id)),
    )


@router.get(
    "/v1/agents/{agent_id}",
    response_model=AgentOut,
    openapi_extra=permission_meta("agents:read"),
)
async def get_agent(
    agent_id: UUID, session: Session, principal: Principal = Depends(requires("agents:read"))
) -> AgentOut:
    """ONE row, by id, under the caller's own RLS session — so a neighbour's agent id and
    an id nobody minted are the same 404 (hard rule 1)."""
    agent = await roster.agent_by_id(session, agent_id)
    if agent is None:
        raise ProblemError.not_found("Agent")
    return _for_reader(agent, principal)


# --- the agent's life: create, edit, activate, deactivate, archive, restore (D-440) ----
#
# CLIENT REALM, `org:manage`, WHICH IS THE OWNER'S PERMISSION — and that is the decision,
# argued the same way `set_disclosure` argues it below. An agent is the object a business
# owner builds and trains; the calls it makes go out under THEIR DLT Principal Entity and
# their identity, and whether their receptionist is on the line at 6pm on a Sunday is not a
# support ticket. `agents:write` would have been the neighbouring choice and is wrong here
# for the same reason it was wrong for the disclosure toggles: it is admin-only, so we
# would be deciding a client's roster for them and could not show them the control.
# (It used to carry a second reason — impersonation was read-only, so an operator could
# not do it on their behalf either. D-587 removed that half: an operator CAN change these
# on a support call, recorded as themselves.)
#
# WHAT DOES NOT MOVE TO THE CLIENT. The extraction schema stays admin-only (D-21's
# managed-service moat: a schema change regenerates prompt hints and needs a regression
# run), and so do the prompt-version, voice and experiment surfaces in this module's
# sibling routers. The `POST .../publish` route below is unchanged — an operator publishing
# on a client's behalf — and the two doors reach the SAME function: `publish_agent` is what
# earns `live`, here and there, so there is one definition of going live rather than two
# that drift.
#
# NOTHING HERE CAN REACH THE COMPLIANCE FLOOR. Creation writes both notices from the
# language templates and cannot be told otherwise; activation is `publish_agent`, which
# appends the truthful-answer directive through `compose_engine_prompt` and REFUSES a
# publish whose read-back shows the engine has lost it; and every transition is written to
# the hash-chained ledger. There is no argument, body field or state in this section that
# produces an agent without an AI disclosure on file.


#: The OpenAPI shape of `reply_languages`. The bounds are checked by
#: `reply_languages_refusal`, not by `Field(min_length=…)`, so the refusal is a sentence
#: for the person sending it rather than the library's.
_REPLY_LANGUAGES_SCHEMA: JsonDict = {
    "minItems": 1,
    "maxItems": MAX_REPLY_LANGUAGES,
    "uniqueItems": True,
}


def _check_reply_languages(languages: list[OfferedLanguage] | None, primary: str | None) -> None:
    """Refuse a `reply_languages` that cannot be sent. Its first language IS the main
    language, so a `language_primary` sent beside it must be that one."""
    if languages is None:
        return
    refusal = reply_languages_refusal(languages)
    if refusal is not None:
        raise ValueError(refusal)
    if primary is not None and primary != languages[0]:
        raise ValueError(
            "The first reply language is the agent's main language; send the same one "
            "in both, or send only the reply languages."
        )


class AgentCreateIn(BaseModel):
    """A new agent, in the three facts a business owner actually has at creation time.

    NO DISCLOSURE FIELDS, deliberately. Both sentences are generated from the language
    templates by `lifecycle.create_agent` and are not accepted from the caller: the create
    form is the one place a client is not yet thinking about TRAI, and a free-text field
    called "AI disclosure" on it is how an agent ends up announcing "Hi there!". Changing
    the wording is a reviewed surface, not a text input on the new-agent screen.

    NO SCRIPT FIELD either. Without `starter` the agent is born with no script and
    `publish_agent` refuses to activate it by name (`agent_has_no_script`). With `starter`
    (D-705) the owner picked a job and the agent is born with that job's ready-made script
    for the account's business type, still a draft for them to review.
    """

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    #: "Answer my calls" (`answer_calls`, inbound), "Call new leads instantly"
    #: (`call_new_leads`, outbound) or "Call my list" (`call_leads`, outbound). The job
    #: sets `direction`; an explicit direction that contradicts it is
    #: refused with `starter_direction_mismatch`. Omitted: an empty draft, as before.
    starter: StarterJob | None = None
    #: Omitted: the starter's job decides it, or `inbound` with no starter, because D-38
    #: says the receptionist is the headline capability and an agent that can only be
    #: called is the safe default (an `outbound` default would make "I clicked create" the
    #: first step of a dialling motion). Nullable rather than defaulted to `inbound` so the
    #: generated client does not demand a direction the starter already sets.
    direction: AgentDirection | None = None
    #: Omitted: the business profile's first language this account may choose, else the
    #: platform default (`languages.default_primary_language`), resolved at creation.
    language_primary: OfferedLanguage | None = None
    #: The languages the agent replies in, in order, at most four; the first is its main
    #: language and the one it falls back to. Omitted: the business profile's languages, else
    #: the main language, then the platform's starting language and English
    #: (`languages.default_extra_languages`).
    reply_languages: list[OfferedLanguage] | None = Field(
        default=None, json_schema_extra=_REPLY_LANGUAGES_SCHEMA
    )
    #: The cost-runaway guard. `null` means the platform default (600s), never unlimited.
    max_call_duration_s: int | None = Field(default=None, ge=CALL_CAP_MIN_S, le=CALL_CAP_MAX_S)
    #: The owner's own first words, with `starter` only. Omitted or blank: one is written for
    #: this business after creation (D-965), never a line kept for every business.
    opening_line: str | None = Field(default=None, max_length=OPENING_LINE_MAX_CHARS)

    @model_validator(mode="after")
    def _name_is_not_blank(self) -> AgentCreateIn:
        # `min_length` counts characters, so "   " passes it and reaches a NOT NULL column
        # as an agent nobody can find in a list. Stripped here rather than in the service
        # so the stored name and the validated name are the same string.
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("name must not be blank")
        _check_reply_languages(self.reply_languages, self.language_primary)
        if self.opening_line is not None:
            self.opening_line = self.opening_line.strip() or None
        if self.opening_line is not None and self.starter is None:
            raise ValueError("opening_line needs a starter: an agent with no script has none")
        return self

    @property
    def main_language(self) -> OfferedLanguage | None:
        """The agent's main language: the first reply language, else `language_primary`;
        None when neither was sent, for `lifecycle.create_agent` to resolve."""
        return self.reply_languages[0] if self.reply_languages else self.language_primary

    @property
    def extra_languages(self) -> list[OfferedLanguage] | None:
        """The reply languages after the main one; None when none were sent (the default)."""
        return self.reply_languages[1:] if self.reply_languages is not None else None


class AgentUpdateIn(BaseModel):
    """What an owner may change about an existing agent. An OMITTED field is left alone.

    `DisclosureIn`'s shape and for its reason: a screen with three inputs sends whichever
    one moved, and a PATCH that could only send all three would make renaming an agent a
    read-modify-write race against a direction change.

    ⚠ **`llm_tier` IS THE ONE FIELD WHERE `null` IS A VALUE AND NOT AN ABSENCE** (D-454),
    because it is the only one whose column is nullable and whose NULL MEANS something:
    "inherit the account's default". On every other field here `null` and "omitted" are
    the same request, so the model can read them the same way; on this one they are
    opposite requests — clear my choice, versus do not touch it — and a model that could
    not tell them apart would leave an owner unable to go back to the account default
    once they had chosen. `model_fields_set` is Pydantic v2's answer to exactly this and
    is what `set_llm_tier` below reads: it carries which keys the CLIENT SENT, so an
    explicit `"llm_tier": null` is distinguishable from a body that never mentioned it.
    The rejected alternative was a sentinel default (`UNSET = object()`), which works but
    puts a non-JSON-schema type in the OpenAPI document and therefore in every generated
    client.
    """

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    direction: AgentDirection | None = None
    language_primary: OfferedLanguage | None = None
    #: The languages the agent replies in, in order, at most four; the first becomes its
    #: main language. Omitted: unchanged (a new `language_primary` alone keeps the others).
    reply_languages: list[OfferedLanguage] | None = Field(
        default=None, json_schema_extra=_REPLY_LANGUAGES_SCHEMA
    )
    #: The agent's own AI model TIER (D-680); `null` clears it and the agent follows the
    #: account default. The server resolves the tier to a model (`agents/llm_tiers.py`) —
    #: a client never sends or reads a model id.
    llm_tier: LlmTier | None = None
    #: A voice and a model from the voice platform's OWN catalogue
    #: (`GET /v1/agents/engine-catalogue`), on a platform that supplies its own. `null`
    #: clears the choice, with `llm_tier`'s tri-state; checked by `agents/engine_choice.py`.
    engine_voice_id: str | None = Field(default=None, min_length=1, max_length=128)
    engine_model_id: str | None = Field(default=None, min_length=1, max_length=128)
    #: What the agent is for: `sales` or `support`. Changing only this republishes nothing.
    purpose: AgentPurpose | None = None

    @property
    def main_language(self) -> OfferedLanguage | None:
        """The main language to set: the first reply language, else `language_primary`."""
        return self.reply_languages[0] if self.reply_languages else self.language_primary

    @property
    def extra_languages(self) -> list[OfferedLanguage] | None:
        """The reply languages after the main one; None leaves them as they are."""
        return self.reply_languages[1:] if self.reply_languages is not None else None

    @property
    def set_llm_tier(self) -> bool:
        """Did the caller actually name `llm_tier`? See the class docstring."""
        return "llm_tier" in self.model_fields_set

    @property
    def set_engine_voice_id(self) -> bool:
        return "engine_voice_id" in self.model_fields_set

    @property
    def set_engine_model_id(self) -> bool:
        return "engine_model_id" in self.model_fields_set

    @model_validator(mode="after")
    def _at_least_one(self) -> AgentUpdateIn:
        if self.name is not None:
            self.name = self.name.strip()
            if not self.name:
                raise ValueError("name must not be blank")
        _check_reply_languages(self.reply_languages, self.language_primary)
        if (
            self.name is None
            and self.direction is None
            and self.main_language is None
            and self.purpose is None
            and not self.set_llm_tier
            and not self.set_engine_voice_id
            and not self.set_engine_model_id
        ):
            raise ValueError(
                "send at least one of name, direction, language_primary, reply_languages, "
                "llm_tier, engine_voice_id, engine_model_id, purpose"
            )
        return self


class AgentLifecycleOut(BaseModel):
    """The result of a lifecycle move, as the screen that pressed the button needs it.

    NAMED `AgentLifecycleOut` AND NOT `LifecycleOut`, which is what it was called for an
    hour. `admin/routes.py` already has a `LifecycleOut` (the TENANT lifecycle), and two
    models of the same name in one app make FastAPI qualify BOTH in the OpenAPI document —
    so the admin console's generated type silently renamed itself to
    `apps__api__admin__routes__LifecycleOut` and every screen using it broke, from a change
    in a different module. The collision is invisible until the snapshot is regenerated,
    which is why it is recorded here rather than just fixed.
    """

    model_config = ConfigDict(extra="forbid")

    agent_id: UUID
    status: AgentStatus
    #: False when the agent was ALREADY in this state — the second click, or the retry of
    #: a request whose response was lost. A success, not a conflict (RFC 9110 §9.2.2), and
    #: the signal the audit ledger keys off so a double-click writes one entry.
    changed: bool
    #: How many of this agent's numbers the voice platform was told to stop answering.
    #: Zero on an agent that was never published and on an engine that cannot route
    #: numbers; always zero on activate and restore, which bind nothing by themselves.
    numbers_released: int


async def _agent_row(session: AsyncSession, agent_id: UUID) -> AgentOut:
    """The freshly-written agent, read back through the ONE roster query.

    Read back rather than composed from the request body, so a create and a subsequent
    `GET` cannot disagree about a single field — the generated disclosure sentences and the
    server-composed `opening_line` are not in the body at all.
    """
    agent = await roster.agent_by_id(session, agent_id)
    if agent is None:  # pragma: no cover - written in this transaction, under this session
        raise ProblemError.not_found("Agent")
    return agent


@router.post(
    "/v1/agents",
    response_model=AgentOut,
    status_code=http_status.HTTP_201_CREATED,
    openapi_extra=permission_meta("org:manage"),
    summary="Create an agent (starts as a draft)",
    description=(
        "The agent is created in `draft`: it takes no calls and places none until it is "
        "activated. Without `starter` it has no script of its own: it carries what the "
        "business profile and the published knowledge say, and its calls take their script "
        "from the inbound lines and campaigns that use it. With nothing on file yet it "
        "cannot be activated.\n\n"
        "Send `starter` (`answer_calls`, `call_new_leads` or `call_leads`) to start from a "
        "ready-made agent "
        "for your business type: its script and the details it captures are filled in for "
        "you to review (`GET /v1/agents/starters` previews them). The job "
        "sets the calling direction; a `direction` that contradicts it is refused with "
        "`starter_direction_mismatch`.\n\n"
        "Both opening notices — the AI disclosure and the recording notice — are written "
        "for you from the chosen language and start switched off, so a new agent opens "
        "with its own opening line (part of its script). They cannot be supplied here: "
        "every agent on this platform has an AI disclosure on file, and no field on this "
        "form can change that. Switching a notice on adds it after the opening line; it "
        "never replaces the opening line."
    ),
)
async def create_agent_route(
    payload: AgentCreateIn,
    session: Session,
    request: Request,
    principal: Principal = Depends(requires("org:manage")),
) -> AgentOut:
    """Mint a draft agent for the caller's own tenant."""
    assert principal.tenant_id is not None  # client realm; `requires()` resolves it
    direction: AgentDirection = payload.direction or "inbound"
    if payload.starter is not None:
        # Only a direction the caller SENT can contradict the job.
        direction = starters.direction_for(payload.starter, payload.direction)
    agent_id = await lifecycle.create_agent(
        session,
        tenant_id=principal.tenant_id,
        name=payload.name,
        direction=direction,
        language_primary=payload.main_language,
        languages_extra=payload.extra_languages,
        max_call_duration_s=payload.max_call_duration_s,
        starter=payload.starter,
        created_by=principal.user_id,
    )
    if payload.opening_line is not None:
        # The owner's own words, under the same checks as changing the line on the Script page.
        await script_builder.replace_opening_line(
            session,
            tenant_id=principal.tenant_id,
            agent_id=agent_id,
            opening_line=payload.opening_line,
            created_by=principal.user_id,
            notes="Opening line written at creation",
        )
    # A starter's ready-made script stays as written: a job's own script is written on its
    # Inbound line or campaign, not rewritten on the agent (D-1005).
    if payload.starter is None:
        # Staff with no script of its own (founder, 16 Nov 2026): it carries what the
        # business knows from the start, so it can be got ready and tried on "Just the
        # business" before any line or campaign uses it.
        await lifecycle.first_body_from_facts(
            session, tenant_id=principal.tenant_id, agent_id=agent_id, created_by=principal.user_id
        )
    await write_audit(
        session,
        action="agent.created",
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="agent",
        object_id=str(agent_id),
        ip=client_request_ip(request),
        summary={"starter": payload.starter} if payload.starter is not None else None,
    )
    return _for_reader(await _agent_row(session, agent_id), principal)


@router.patch(
    "/v1/agents/{agent_id}",
    response_model=AgentOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Rename an agent, change its calling direction or language, or pick its model",
    description=(
        "Applies immediately. A live agent is re-published to the voice platform in the "
        "same transaction — including the numbers it answers, so switching a two-way "
        "agent to outbound-only really does stop it picking up — and if that push fails "
        "nothing is saved.\n\n"
        "`reply_languages` sets the languages the agent replies in, in order, at most four; "
        "the first becomes its main language and the one it falls back to when it cannot "
        "tell which language a caller is speaking.\n\n"
        "`llm_tier` is the one field where sending `null` MEANS something: it clears "
        "this agent's own AI model tier so it follows the account default again. Omit the "
        "field entirely to leave the current choice alone. A tier that is not switched on "
        "yet is refused with `llm_tier_not_available` — `GET /v1/organization/llm-defaults` "
        "marks those tiers `is_available: false`. Choosing the tier the agent is already "
        "on changes nothing. Where that read says `tier_choosable: false`, any tier is "
        "refused with `llm_tier_not_chosen_here` and only `null` is accepted.\n\n"
        "`engine_voice_id` and `engine_model_id` choose from the voice platform's own "
        "list (`GET /v1/agents/engine-catalogue`, whose model ids are opaque) where it "
        "supplies one; `null` clears a "
        "choice that has not yet been published. An entry that list marks unavailable is "
        "refused with its reason.\n\n"
        "`purpose` is what the agent is for: `sales` (selling) or `support` (helping "
        "customers). A support agent never marks a caller interested on their tone alone; "
        "the outcomes you set still move callers as you set them. Changing only `purpose` "
        "does not republish the agent.\n\n"
        "An archived agent is refused: restore it first."
    ),
)
async def update_agent_route(
    agent_id: UUID,
    payload: AgentUpdateIn,
    session: Session,
    request: Request,
    principal: Principal = Depends(requires("org:manage")),
) -> AgentOut:
    assert principal.tenant_id is not None
    # BEFORE the write, so an unavailable tier costs a 422 and no republish.
    llm_model: str | None = None
    if payload.set_llm_tier:
        llm_model = await resolve_agent_tier(
            session, agent_id, payload.llm_tier, tenant_id=principal.tenant_id
        )
    engine_model_id = (
        await engine_model_from_client(payload.engine_model_id)
        if payload.set_engine_model_id
        else None
    )
    await lifecycle.update_agent(
        session,
        tenant_id=principal.tenant_id,
        agent_id=agent_id,
        name=payload.name,
        direction=payload.direction,
        language_primary=payload.main_language,
        languages_extra=payload.extra_languages,
        llm_model=llm_model,
        set_llm_model=payload.set_llm_tier,
        engine_voice_id=payload.engine_voice_id,
        set_engine_voice_id=payload.set_engine_voice_id,
        engine_model_id=engine_model_id,
        set_engine_model_id=payload.set_engine_model_id,
        purpose=payload.purpose,
    )
    await write_audit(
        session,
        action="agent.updated",
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="agent",
        object_id=str(agent_id),
        ip=client_request_ip(request),
        # Field NAMES, never values (hard rule 6's neighbourhood): what an auditor needs
        # is which property of a live phone agent moved and when.
        #
        # `model_fields_set` RATHER THAN `model_dump(exclude_none=True)`, which is what
        # this line used to be: dumping and dropping the `None`s makes "the owner cleared
        # this agent's model choice" — a change to which model answers their phone —
        # audit as a request that changed nothing at all. What the client SENT is the
        # fact an auditor is reconstructing.
        #
        # THE RESOLVED MODEL IS THE ONE VALUE THAT GOES IN, as on the account-level write
        # (`llm_routes.py`): a model id is configuration, not personal data, and which model
        # the agent moved to is what a bill or quality dispute turns on. `null` is recorded as
        # itself, and the key is absent when the caller did not name `llm_tier`.
        #
        # A JOINED STRING AND NOT A LIST, which is what this was: `write_audit` hands the
        # summary to `redact_mapping`, and `_redact_value` collapses EVERY sequence to
        # `"[3 items]"` — deliberately, because a list is usually a payload. So the field
        # names this line exists to record never reached the log at all, and the entry
        # said only that an agent had been updated. `audit_log` has no summary column, so
        # the log line is the whole of this fact.
        summary=(
            {"fields": ",".join(sorted(payload.model_fields_set)), "llm_model": llm_model}
            if payload.set_llm_tier
            else {"fields": ",".join(sorted(payload.model_fields_set))}
        ),
    )
    return _for_reader(await _agent_row(session, agent_id), principal)


@router.post(
    "/v1/agents/{agent_id}/activate",
    response_model=AgentLifecycleOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Put the agent on the frontline (draft or inactive -> active)",
    description=(
        "Publishes the agent to the voice platform and reads it back to confirm the "
        "platform is running this script, this opening line and the answer it must give "
        "when a caller asks whether they are talking to an AI. Only then is it recorded "
        "as active; a platform that did not take the change is a refusal, not a warning."
        "\n\n"
        "Refused with `agent_has_no_script` if nothing has been written for it yet, and "
        "with `agent_archived` if it has been retired. An agent that is already active is "
        "a success that publishes nothing."
    ),
)
async def activate_agent_route(
    agent_id: UUID,
    session: Session,
    request: Request,
    principal: Principal = Depends(requires("org:manage")),
) -> AgentLifecycleOut:
    """Activation IS a publish — see `lifecycle.activate_agent` for why it cannot be a
    column write."""
    assert principal.tenant_id is not None
    result = await lifecycle.activate_agent(
        session, tenant_id=principal.tenant_id, agent_id=agent_id
    )
    return await _audited_move(session, result, "agent.activated", principal, request)


@router.post(
    "/v1/agents/{agent_id}/prepare",
    response_model=AgentLifecycleOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Ready, not taking calls: publish the agent to try it in the chat (draft -> inactive)",
    description=(
        "Publishes the agent to the voice platform and reads it back, exactly as "
        "activating does, but leaves it INACTIVE: no number is bound to it, it places no "
        "calls, and the business-profile checks for going live are not asked. Its Try it "
        "chat then talks to it. An inactive agent that was published before is published "
        "again, so the chat tries its current script. An active agent is a success that "
        "publishes nothing; switch it off to take it off the phone.\n\n"
        "Switching it on later is `activate`, with every check that implies."
    ),
)
async def prepare_agent_route(
    agent_id: UUID,
    session: Session,
    request: Request,
    principal: Principal = Depends(requires("org:manage")),
) -> AgentLifecycleOut:
    assert principal.tenant_id is not None
    result = await lifecycle.prepare_agent(
        session, tenant_id=principal.tenant_id, agent_id=agent_id
    )
    return await _audited_move(session, result, "agent.prepared", principal, request)


@router.post(
    "/v1/agents/{agent_id}/deactivate",
    response_model=AgentLifecycleOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Take the agent off the frontline (active -> inactive)",
    description=(
        "Stops it placing calls from the next dispatch tick, and tells the voice platform "
        "to stop answering the numbers bound to it — so an inactive agent really does go "
        "quiet on both legs. Everything is kept: the script, the numbers, the call "
        "history. Activate it again to put it back."
    ),
)
async def deactivate_agent_route(
    agent_id: UUID,
    session: Session,
    request: Request,
    principal: Principal = Depends(requires("org:manage")),
) -> AgentLifecycleOut:
    assert principal.tenant_id is not None
    result = await lifecycle.deactivate_agent(
        session, tenant_id=principal.tenant_id, agent_id=agent_id
    )
    return await _audited_move(session, result, "agent.deactivated", principal, request)


@router.post(
    "/v1/agents/{agent_id}/archive",
    response_model=AgentLifecycleOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Retire the agent — the console's Delete (draft or inactive -> archived)",
    description=(
        "An archived agent is never dialled and cannot be given to a campaign. It is NOT "
        "deleted: the agent, its scripts and every call it ever took stay readable, and "
        "it can be restored. Archiving releases any numbers the agent was answering.\n\n"
        "**An ACTIVE agent is refused with `agent_is_live` (409).** Switching off is a "
        "separate, deliberate decision (D-527): the client console shows this move as "
        "Delete on every row of the roster, and no single click there may take a working "
        "phone line down. Deactivate first, then archive."
    ),
)
async def archive_agent_route(
    agent_id: UUID,
    session: Session,
    request: Request,
    principal: Principal = Depends(requires("org:manage")),
) -> AgentLifecycleOut:
    assert principal.tenant_id is not None
    result = await lifecycle.archive_agent(
        session, tenant_id=principal.tenant_id, agent_id=agent_id
    )
    return await _audited_move(session, result, "agent.archived", principal, request)


@router.post(
    "/v1/agents/{agent_id}/restore",
    response_model=AgentLifecycleOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Bring an agent back out of the archive (archived -> inactive)",
    description=(
        "It comes back INACTIVE, not active: ready, not taking calls. The restore republishes "
        "it, the account's knowledge included, and answers only once that publish has "
        "succeeded; a refused publish leaves the agent archived and its problem is the "
        "answer. Activate it afterwards, deliberately."
    ),
)
async def restore_agent_route(
    agent_id: UUID,
    session: Session,
    request: Request,
    principal: Principal = Depends(requires("org:manage")),
) -> AgentLifecycleOut:
    assert principal.tenant_id is not None
    result = await lifecycle.restore_agent(
        session, tenant_id=principal.tenant_id, agent_id=agent_id
    )
    return await _audited_move(session, result, "agent.restored", principal, request)


async def _audited_move(
    session: AsyncSession,
    result: lifecycle.LifecycleResult,
    action: str,
    principal: Principal,
    request: Request,
) -> AgentLifecycleOut:
    """Write the ledger entry for a transition that ACTUALLY HAPPENED, then answer.

    `result.changed` is the whole reason this is not four copies of `write_audit`: a
    repeated click, or the retry of a request whose response was lost, is a success that
    moved nothing, and an audit row for it would claim a decision nobody took. Same signal
    and same reasoning as `integrations/routes.py::deactivate_endpoint` and as
    `set_disclosure` below, which iterates `result.changed` for the same purpose.
    """
    assert principal.tenant_id is not None
    if result.changed:
        await write_audit(
            session,
            action=action,
            actor=principal,
            tenant_id=principal.tenant_id,
            object_type="agent",
            object_id=str(result.agent_id),
            ip=client_request_ip(request),
            summary={"numbers_released": result.numbers_released},
        )
    return AgentLifecycleOut(
        agent_id=result.agent_id,
        status=result.status,
        changed=result.changed,
        numbers_released=result.numbers_released,
    )


@router.post(
    "/v1/admin/tenants/{tenant_id}/agents/{agent_id}/publish",
    response_model=PublishOut,
    openapi_extra=permission_meta("agents:write"),
    summary="Create/update the agent on the engine and record its routing (admin realm, D-21)",
    description=(
        "The tenant is named in the path because an admin principal has no tenant of "
        "its own, and a publish should record the account it acted on rather than the "
        "one a header happened to resolve. Sending `X-Impersonate-Org` alongside is "
        "accepted since D-587 and changes nothing about which agent is published — the "
        "path decides that — except that the audit row also names the view-as session."
    ),
    tags=["admin"],
)
async def publish(
    tenant_id: UUID,
    agent_id: UUID,
    session: AdminSession,
    request: Request,
    principal: Principal = Depends(requires("agents:write", realm="admin")),
) -> PublishOut:
    """Publish inside the tenant's own RLS scope, audit on the admin session.

    `admin_db` opens the tenant DIRECTORY only (`app.admin` widens `USING` on
    `organizations` alone, migration b57e2f9c4a13) — it does not unlock `agents`, so
    the engine call and the `engine_agent_ref` write must happen under
    `tenant_session`. An agent belonging to a different tenant is simply invisible
    there, which makes "not found" and "belongs to someone else" the same answer.

    `publish_agent` reaches the voice engine, so it stays OUTSIDE the audit session's
    transaction: a slow vendor call must not hold the audit row's transaction open,
    and the audit entry should describe what actually happened.
    """
    async with tenant_session(tenant_id) as scoped:
        ref = await publish_agent(scoped, tenant_id=tenant_id, agent_id=agent_id)
        await write_audit(
            scoped,
            action="agent.published",
            actor=principal,
            tenant_id=tenant_id,
            object_type="agent",
            object_id=str(agent_id),
            ip=client_request_ip(request),
        )
    return PublishOut(agent_id=agent_id, engine_agent_ref=ref, status="live")


class DisclosureIn(BaseModel):
    """Which of the account's two call notices are on. `null` on a field leaves it alone.

    Two nullable booleans rather than two endpoints: the pair is one posture, a screen
    with two switches sends whichever one moved, and a PATCH that could only send both
    would make flipping one switch a read-modify-write race against the other.
    """

    model_config = ConfigDict(extra="forbid")

    ai_disclosure_enabled: bool | None = None
    recording_notice_enabled: bool | None = None

    @model_validator(mode="after")
    def _at_least_one(self) -> DisclosureIn:
        if self.ai_disclosure_enabled is None and self.recording_notice_enabled is None:
            # A body that names nothing is a client bug, and answering 200 for it would
            # write an audit row describing a decision nobody took.
            raise ValueError("name at least one of ai_disclosure_enabled, recording_notice_enabled")
        return self


class DisclosureOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ai_disclosure_enabled: bool
    recording_notice_enabled: bool
    #: Whether the platform records call audio. Where it does not, the recording notice is
    #: not spoken whatever its switch says: announcing a recording nobody makes is false.
    calls_recorded: bool
    #: The one behaviour these switches do not reach, in the words the API owns.
    truthful_answer_rule: str


_NOTICES_DESCRIPTION = (
    "One AI-notice switch and one recording-notice switch for the whole account (D-1021): "
    "every call, inbound and outbound, on every agent, Inbound line and campaign, follows "
    "them. Two switches, because the two notices are separate obligations under separate "
    "regimes (D-163). A notice switched on is said in the opening of each call, in that "
    "opening's own words, so an answered call and a placed call each say it their own way.\n\n"
    "It does not change what the agent says when a caller ASKS. Asked whether they are "
    "speaking to a human, the agent says it is an AI assistant; asked whether the call is "
    "recorded, it answers according to whether the voice platform records audio. That is "
    "composed server-side, appended to every agent's instructions and verified against the "
    "voice platform on every publish; no script and no switch can withdraw it. "
    "`truthful_answer_rule` states the answer in force.\n\n"
    "Switching the recording notice off does not stop a recording being made and does not "
    "discharge the client's own notice obligation under the DPDP Act. Every flip is written "
    "to the audit log, and reaches every live agent, line and campaign from its next call."
)


def _disclosure_out(*, ai: bool, recording: bool) -> DisclosureOut:
    recorded = engine_capabilities().records_audio
    return DisclosureOut(
        ai_disclosure_enabled=ai,
        recording_notice_enabled=recording,
        calls_recorded=recorded,
        truthful_answer_rule=truthful_answer_promise(call_is_recorded=recorded),
    )


@router.get(
    "/v1/organization/call-notices",
    response_model=DisclosureOut,
    openapi_extra=permission_meta("org:read"),
    summary="This account's AI notice and recording notice (D-1021)",
    description=_NOTICES_DESCRIPTION,
)
async def get_call_notices(
    session: Session, principal: Principal = Depends(requires("org:read"))
) -> DisclosureOut:
    assert principal.tenant_id is not None  # client realm; `requires()` resolves it
    notices = await read_account_notices(session, tenant_id=principal.tenant_id)
    return _disclosure_out(ai=notices.ai, recording=notices.recording)


@router.patch(
    "/v1/organization/call-notices",
    response_model=DisclosureOut,
    openapi_extra=permission_meta("org:manage"),
    responses=ACCOUNT_NOTICE_RESPONSES,
    summary="Switch this account's AI notice or recording notice on or off (D-1021)",
    description=_NOTICES_DESCRIPTION,
)
async def set_call_notices(
    payload: DisclosureIn,
    session: Session,
    request: Request,
    principal: Principal = Depends(requires("org:manage")),
) -> DisclosureOut:
    """`org:manage`, the CLIENT OWNER's permission, as the per-agent switches were (D-163):
    the client is the Principal Entity and the notice posture is their legal exposure.

    An operator in a view-as session can flip them (D-587); every flip writes an `audit_log`
    entry whose ACTION names the switch and the direction (`write_audit` does not persist
    summaries, so the ledger needs it in the action), and an operator's carries their
    `admin_users.id` and the view-as grant. One row per switch that actually moved, written
    after the setter has committed, so the entry describes what happened.
    """
    assert principal.tenant_id is not None  # client realm; `requires()` resolves it
    result = await set_account_notices(
        tenant_id=principal.tenant_id,
        ai_disclosure_enabled=payload.ai_disclosure_enabled,
        recording_notice_enabled=payload.recording_notice_enabled,
        requested_by=principal.user_id,
    )
    for field in result.changed:
        await write_audit(
            session,
            action=audit_action_for(field, enabled=bool(getattr(result, field))),
            actor=principal,
            tenant_id=principal.tenant_id,
            object_type="organization",
            object_id=str(principal.tenant_id),
            # The CALLER's address, never the socket peer (`core/auth.client_request_ip`).
            ip=client_request_ip(request),
            summary={"live_apply_run_id": str(result.live_apply_run_id)},
        )
    return _disclosure_out(
        ai=result.ai_disclosure_enabled, recording=result.recording_notice_enabled
    )


class CallerMemoryIn(BaseModel):
    """Switch caller continuity on or off for one agent.

    ONE BOOLEAN AND NOT A PAIR, unlike `DisclosureIn` above, and the difference is the
    decision rather than the shape of the screen: remembering a caller and rescheduling a
    call-back are "two linked abilities, always on or off together" (D-513), so there is
    one column and there is nothing here for a second field to name. A client who could
    switch one off and keep the other would keep the ability that REUSES what was
    remembered while withdrawing the one their callers were told about.

    `accept` is the client saying yes to the sentence the refusal handed them. It is only
    read the FIRST time an account switches this on: the attestation is about the
    business, so it is asked once and then stands
    (`organizations.caller_memory_attested_at`).
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool
    #: True = "I confirm the statement you showed me." Ignored when switching OFF, and
    #: ignored on an account that has already confirmed the CURRENT statement — a permission
    #: is asked for when the risk is taken, not every time it is exercised. An account that
    #: confirmed an older one is asked again, and `enabled: true, accept: true` on an agent
    #: that is already on is how it re-accepts (D-900).
    accept: bool = False


class CallerMemoryOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: UUID
    enabled: bool
    #: The notices callers now hear after the opening line. When this is on it GAINS the
    #: sentence telling them a
    #: short note is kept; when it goes off it loses it. Shown rather than described, so
    #: the screen and the phone line cannot say different things.
    opening_line: str
    #: Did the voice platform get the change? False on an agent that is not live yet.
    engine_synced: bool
    #: When this business confirmed what its calls collect. Null until they have.
    attested_at: datetime | None = None
    #: Who confirmed it, by name — so a second agent being switched on without being
    #: asked again is explicable on the screen rather than surprising. Null when nobody
    #: has confirmed, and when the person who did has since left the account.
    attested_by_name: str | None = None
    #: The statement a client confirms to switch this on, so the screen renders the same
    #: words the refusal does.
    attestation: str = CALLER_MEMORY_ATTESTATION
    #: The version of that statement this business accepted, and its words: an account keeps
    #: the statement it agreed to after the current one changes. Null until accepted.
    attested_version: int | None = None
    attested_statement: str | None = None


@router.patch(
    "/v1/agents/{agent_id}/caller-memory",
    response_model=CallerMemoryOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Let an agent remember returning callers, and book call-backs",
    description=(
        "Two abilities, always on or off together. Your agents remember the people they "
        "have spoken to and can greet a returning caller with what they asked about last "
        "time; and when someone asks to be called back at a particular time, that "
        "follow-up is booked for exactly then and dials with everything already "
        "learned.\n\n"
        "Off unless you switch it on. The agent says nothing about it on calls, so your own "
        "privacy notice is how callers learn a short note is kept.\n\n"
        "What is kept is a short note of what the caller wanted, what happened, and any "
        "preference they stated, such as the language they like or when they prefer to "
        "be called. It is used only for that person's own future calls with you, is "
        "never shared, and is deleted after 180 days or sooner if they ask.\n\n"
        "The first time anyone in your account switches this on you are asked to confirm "
        "what these calls collect. Some kinds of business cannot use it at all. When that "
        "statement changes you are asked again, and until you accept the new one no agent "
        "remembers callers; accepting it resumes the agents you left switched on.\n\n"
        "Applies immediately: a live agent is updated on the voice platform in the same "
        "transaction, so the screen never claims something the phone line is not doing."
    ),
)
async def set_caller_memory_route(
    agent_id: UUID,
    payload: CallerMemoryIn,
    session: Session,
    request: Request,
    principal: Principal = Depends(requires("org:manage")),
) -> CallerMemoryOut:
    """`org:manage`, for `set_disclosure` above's reason and one more of its own.

    The disclosure switches are the client's legal exposure to carry as Principal Entity.
    This one is that AND a durable-data decision: switching it on starts writing a record
    about their callers that a DPDP request will one day be answered about, and the
    account attests to what those calls collect in the same act. `agents:write` is
    admin-only, so it would have meant us deciding to keep notes on a client's callers on
    their behalf — which is the one shape of this feature nobody could defend.

    THE AUDIT ROW NAMES THE DIRECTION IN ITS `action`, for `audit_action_for`'s reason:
    `write_audit` does not persist summaries, so "who switched caller memory on, and
    when" has to be in a column to survive in the hash-chained ledger. One row per flip
    that actually moved — a re-assertion of the state the agent is already in writes none.
    """
    assert principal.tenant_id is not None  # client realm; `requires()` resolves it
    if payload.accept:
        # THE ONE ACT ON THIS ROUTER A VIEW-AS SESSION MAY NOT PERFORM (D-587). Flipping a
        # setting for a client is what the reversal is for; ATTESTING on their behalf is
        # not — `organizations.caller_memory_attested_by` is a `users.id` and the row says a
        # named person of that account read the sentence and accepted it. An operator has
        # no such row, and an attestation stored against nobody is worse than no
        # attestation. Refused before anything is written, with the ground in `rbac.
        # VIEW_AS_WITHHELD_ACTS`.
        assert_view_as_may(principal, "compliance.caller_memory_attestation")
    result = await set_caller_memory(
        tenant_id=principal.tenant_id,
        agent_id=agent_id,
        enabled=payload.enabled,
        # THE ACTOR, ONLY WHEN THEY ACCEPTED. Passing the principal unconditionally would
        # record an attestation for a client who never saw the sentence — the request
        # that switches memory on WITHOUT `accept` is exactly the one that must be
        # refused so the screen can show it to them.
        #
        # `client_user_id`, so the column can only ever hold a `users.id`. The guard above
        # already refuses the only principal for which the two differ; this is the belt,
        # and it is what makes the FK unreachable rather than merely unreached.
        attested_by=principal.client_user_id if payload.accept else None,
    )
    if not result.unchanged:
        await write_audit(
            session,
            action=f"agent.caller_memory_{'enabled' if result.enabled else 'disabled'}",
            actor=principal,
            tenant_id=principal.tenant_id,
            object_type="agent",
            object_id=str(agent_id),
            ip=client_request_ip(request),
            summary={"engine_synced": result.engine_synced},
        )
    if result.statement_accepted is not None:
        # Its own row, whether or not the switch moved: a re-acceptance (D-900) is made on an
        # agent that is already on. The version is the object id because the ledger keeps no
        # summary, and "which words did they accept" is the question this row answers.
        await write_audit(
            session,
            action="organization.caller_memory_statement_accepted",
            actor=principal,
            tenant_id=principal.tenant_id,
            object_type="caller_memory_statement",
            object_id=str(result.statement_accepted),
            ip=client_request_ip(request),
        )
    return CallerMemoryOut(
        agent_id=result.agent_id,
        enabled=result.enabled,
        opening_line=result.opening_line,
        engine_synced=result.engine_synced,
        attested_at=result.attested_at,
        attested_by_name=result.attested_by_name,
        attested_version=result.attested_version,
        attested_statement=(
            CALLER_MEMORY_ATTESTATIONS.get(result.attested_version)
            if result.attested_version is not None
            else None
        ),
    )


class CallerScreenIn(BaseModel):
    """Switch "caller follows along on a screen" for one agent (D-906)."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool


class CallerScreenOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: UUID
    enabled: bool
    #: Did the voice platform get the change? False on an agent that is not live yet.
    engine_synced: bool
    #: The call settings switching on moved to the "Give callers time" values because they
    #: were still Calevate's default (`max_call_duration_s` when the longest call was
    #: raised); empty when nothing moved.
    give_callers_time_settings: list[str] = Field(default_factory=list)


@router.patch(
    "/v1/agents/{agent_id}/caller-screen",
    response_model=CallerScreenOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Say whether callers follow this agent's steps on a screen of their own (D-906)",
    description=(
        "For an agent that walks callers through an app or a website while they hold the "
        "phone: on, it may name what is on their screen, gives one step at a time and waits "
        "until they say it is done, says a step again more shortly when they could not do it, "
        "and spells a web address letter by letter. Off for every agent unless switched on.\n\n"
        'Switching on also gives the agent the "Give callers time" silence settings and '
        "longest call wherever they are still the default (`give_callers_time_settings` "
        "names them).\n\n"
        "Applies immediately: a live agent is re-published to the voice platform in the "
        "same transaction, and if that push fails nothing is saved."
    ),
)
async def set_caller_screen_route(
    agent_id: UUID,
    payload: CallerScreenIn,
    session: Session,
    request: Request,
    principal: Principal = Depends(requires("org:manage")),
) -> CallerScreenOut:
    """`org:manage`, the owner's: it changes how the agent speaks to every caller, like the
    disclosure switches beside it."""
    assert principal.tenant_id is not None  # client realm; `requires()` resolves it
    result = await set_caller_has_screen(
        tenant_id=principal.tenant_id, agent_id=agent_id, enabled=payload.enabled
    )
    if not result.unchanged:
        await write_audit(
            session,
            action=f"agent.caller_has_screen_{'enabled' if result.enabled else 'disabled'}",
            actor=principal,
            tenant_id=principal.tenant_id,
            object_type="agent",
            object_id=str(agent_id),
            ip=client_request_ip(request),
            summary={
                "engine_synced": result.engine_synced,
                "give_callers_time_settings": list(result.give_callers_time_settings),
            },
        )
    return CallerScreenOut(
        agent_id=result.agent_id,
        enabled=result.enabled,
        engine_synced=result.engine_synced,
        give_callers_time_settings=list(result.give_callers_time_settings),
    )


# A/B script testing (ROADMAP M3) lives in `agents/experiment_routes.py` and is mounted
# in `main._mount_routers` with every other router. It was briefly ADOPTED here with
# `router.routes.extend(...)` because the slice that built it could not edit `main.py`;
# that worked, but it made this the one router in the app mounted by a neighbour, and
# two ways to mount a router is the drift CLAUDE.md names even when both work.

__all__ = ["router"]

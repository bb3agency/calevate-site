"""The copilot's ACTION framework: what an action is, who may run one, and — the part
everything else hangs off — WHICH TIER it is in.

This module holds no action. It holds the vocabulary `write_tools.py` (the four tools that
shipped first) and `agent_actions.py` (build, publish, launch) both speak, so that there is
ONE mechanism rather than two that agree today. It was extracted rather than invented: every
type below was already in `write_tools.py` and is unchanged apart from the two fields
§"THE TIER" and §"WHAT AN APPROVAL HAS TO SAY" add.

═══ THE TIER, AND WHY IT IS A FIELD WITH NO DEFAULT ═══

The founder's rule (D-694, superseding D-500's tiering and keeping its "the tier is a
required field") is "ask only when an action is irreversible":

* `immediate` — reversible, reaches no caller, spends no money. Runs inside the answer
                and leaves an Undo in its receipt: the tool declares its inverse (`Undo`)
                and the prior state is captured before it runs (`copilot/action_log.py`).
* `confirm`   — irreversible or costly: dials or reaches a caller, launches or resumes,
                publishes, buys or releases a number, spends credit, deletes, changes DNC
                or KYC. Runs only after a person clicks Confirm on a second, separately
                authenticated request, after a preview of what changes, how many records,
                what it costs and whether it can be reversed.

Accepting legal documents or the no-cold-calls pledge is in NEITHER tier: no tool for it
exists and none may be registered, because only the owner may accept them.

Speed is what that buys and the price is precise: **a mis-tiered action is an incident.** A
campaign launched without a click is calls to strangers that cannot be recalled. So the tier
is a REQUIRED field on the tool definition with NO DEFAULT — a new action that forgets to
state its tier fails to construct, rather than inheriting the permissive one — and it is
read only from the registry. It is never computed at runtime, never derived from the
arguments, and never anything the model says: `service.py` dispatches on `tool.tier` and on
nothing else, `plan_write` refuses to mint a token for an `immediate` tool, and
`run_immediate` refuses to run a `confirm` one. Both refusals are code, both fail closed,
and `actions_test.py` enumerates the registry to assert that every action that can reach a
caller or move money is `confirm` — derived from the registry, not retyped.

The tier is NOT a permission and does not replace one. `ActionTool.permission` is still the
one the equivalent BUTTON declares, still checked twice (advisory at propose time, binding
at the door), and a Tier 1 action checks it exactly as hard as a Tier 2 one. Tier answers
"does a human have to click?"; permission answers "may this human do it at all?".

═══ WHAT AN APPROVAL HAS TO SAY ═══

`Plan` gained `cost` and `reversal`, both required. An "Approve / Deny" button with a verb
on it gets a worse decision than one that states what changes, what it costs and whether it
can be taken back — and the two facts a person most needs before a launch are exactly the
two nothing in the old shape could carry. Required rather than optional for the tier's own
reason: an action whose author did not think about reversibility is an action whose author
did not think about it, and `None` is a legitimate answer for `cost` ("nothing") but never
for `reversal`.

═══ WHERE THE MODEL IS NOT TRUSTED ═══

Unchanged and worth restating because the surface just grew: a planner READS. It resolves
ids under the caller's own RLS session, normalises the arguments itself, and returns the
canonical dict — so what executes is what was described, not what the model asked for. The
vendor of a tool-calling model documents the failure this defends against in as many words:
"If the user's prompt doesn't include enough information to fill all the required parameters
for a tool ... it might also infer a reasonable value", illustrated with a `get_weather` call
carrying a `location` and a `unit` the user never supplied
(platform.claude.com/docs/en/agents-and-tools/tool-use/overview, "When required parameters
are missing", read 1 Sep 2026). A model that infers a missing argument is a model that will
infer a missing agent id.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Final, Literal
from uuid import UUID

from pydantic import BaseModel, ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.languages import BUILT_LANGUAGES, LANGUAGE_LABELS, LanguageRefusedError
from apps.api.copilot.prompt import function_tool
from apps.api.copilot.run_control import StartedDraft
from apps.api.copilot.sanitize import strip_invisible
from apps.api.core.context import Principal
from apps.api.core.rbac import Permission, role_has, withheld_from_view_as
from apps.api.db.ownership import assert_visible

# The one predicate for "may this person curate knowledge" — the role table PLUS the
# owner's per-account switch. Imported rather than re-derived so the assistant and the
# Add-Knowledge form cannot come to disagree about one person (see `may_act`).
from apps.api.kb.curation import CURATE_PERMISSION, may_curate_knowledge

#: What a language argument's tags mean, for every action that takes one. The enum beside
#: it is every built language because the tool list is the same bytes for every caller
#: (`write_tools.write_tool_schemas`); which of them THIS account may choose is checked when
#: the card is planned (`agents.languages.OfferedLanguage`), and the refusal names them.
#: COMPOSED, not typed: a hand-written list is the copy that drifts from the screens.
LANGUAGE_CHOICE_NOTE: Final = (
    "The language, by tag: "
    + ", ".join(f"{tag} {LANGUAGE_LABELS[tag]}" for tag in BUILT_LANGUAGES)
    + ". Only the languages this account is offered are accepted; any other is refused "
    "with the ones it may choose."
)

#: The permission the CLIENT assistant's four routes declare. Named here because
#: `assistant_closed_to` asks the view-as registry about it from a non-route caller.
COPILOT_PERMISSION: Permission = "copilot:use"

#: WHICH GATE AN ACTION STANDS BEHIND. See the module docstring — required on every tool,
#: no default, and the only thing `service.py` dispatches on.
#:
#: `immediate` is NOT "unaudited" and NOT "unchecked": it writes an `audit_log` row naming
#: the person, it checks the same permission, it runs the same service function, and it
#: claims an idempotency record first. What it skips is the CLICK, and only because the
#: act it performs is reversible, reaches no caller and spends nothing.
ActionTier = Literal["immediate", "confirm"]

#: Every tier, so a test can enumerate them rather than retyping the union.
ACTION_TIERS: Final[tuple[ActionTier, ...]] = ("immediate", "confirm")


class WriteRefusedError(Exception):
    """The model asked for something this request cannot do, in a way it could FIX.

    Sibling of `service.FillRefusedError` and it exists for the same reason: the refusal is
    handed BACK to the model as a tool result so it can correct itself inside the turn cap,
    rather than surfacing to a person as a dead end. A `ProblemError` raised by a service
    function underneath (a 404 agent, a 409 campaign, a blocked launch) is NOT this — that
    is a fact about the world the model cannot argue with. It reaches the person, and — see
    `service._run_action_call` — it is also reported back so the assistant can relay the
    refusal and its remediation instead of retrying around it.

    `reason` names ids and shapes, never a value (hard rule 6): it reaches a log line and a
    prompt. It is written for the MODEL — tool names, argument keys, what to do next — so it
    never reaches a person. `plain` is the owner's sentence (a step's detail, the line that
    closes an answer in which nothing changed, an approval's outcome); a raise site that has
    nothing more useful to say leaves it to `REFUSED_PLAIN`, and the model still explains the
    refusal in its next turn from `reason`.
    """

    def __init__(self, reason: str, *, plain: str | None = None) -> None:
        self.reason = reason
        self.plain = plain or REFUSED_PLAIN
        super().__init__(reason)


#: What the owner reads for a refused action whose raise site gave no `plain` sentence.
REFUSED_PLAIN: Final = "This could not be done from here."

#: What the owner reads when an action names a deleted agent.
DELETED_AGENT_PLAIN: Final = "That agent is deleted. Restore it on the Agents screen first."


async def agent_name(session: AsyncSession, agent_id: UUID) -> str:
    """The name of an agent an action names, ready for a card or a prompt.

    A neighbour's agent is the 404 `assert_visible` raises. An archived one is still visible
    (`assert_visible` does not read `deleted_at`), so it is refused back to the model, which
    can pick another agent rather than act on one the person no longer has."""
    await assert_visible(session, "agent", agent_id)
    row = (
        await session.execute(
            text("SELECT name FROM agents WHERE id = :aid AND deleted_at IS NULL"),
            {"aid": agent_id},
        )
    ).first()
    if row is None:
        raise WriteRefusedError(
            "that agent has been deleted; choose another from `agents_list`, or offer "
            "`agent_restore` if the person means this one",
            plain=DELETED_AGENT_PLAIN,
        )
    return strip_invisible(str(row[0]))


@dataclass(frozen=True, slots=True)
class OnScreen:
    """The Inbound line or campaign whose page the person has open. Sent by the browser, so
    a planner reads its row under RLS before acting on it."""

    kind: Literal["inbound_line", "campaign"]
    id: UUID


@dataclass(frozen=True, slots=True)
class ToolActor:
    """Who an action is run for. Ids only (hard rule 6).

    A narrowed `Principal`: the two fields the copilot cannot work without are Optional on
    that dataclass (an admin-realm principal has no tenant), and threading `UUID | None`
    into a signing function is how a `None` ends up in a `sub` claim. `actor_for` is the one
    place the narrowing happens and it refuses rather than defaults.
    """

    tenant_id: UUID
    user_id: UUID
    role: str
    impersonating: bool
    #: The person's own messages in the conversation the call came from, latest last; empty
    #: when no conversation is behind it (a confirm, an approval). Planners read it only as
    #: the owner's WORDING (`quotes.owners_wording`), never as permission for anything.
    said: tuple[str, ...] = ()
    #: An approval's re-plan (`staged_approver`): `said` then holds the staged argument
    #: values, not messages in order, so a planner that picks out "the person's latest
    #: message" must use the words already signed into the arguments instead.
    staged: bool = False
    #: The line or campaign on the page the conversation is beside. "This" means it, and so
    #: does a request that names no other; a planner must not let an id the model picked
    #: replace it (founder, 19 Dec 2026).
    on_screen: OnScreen | None = None


def actor_for(principal: Principal) -> ToolActor | None:
    """The copilot actor behind this principal, or None if there is not one.

    None is not an error here: `service.run_copilot` is reachable in tests and from callers
    that hold no principal, and a tool that cannot name an actor simply refuses (see
    `plan_write` and `run_immediate`). Refusing INSIDE the tool rather than by dropping the
    tool from the schema is deliberate — the tool list is the cacheable prompt prefix
    (`prompt.py`, point 1) and must be byte-identical on every request.
    """
    if principal.tenant_id is None or principal.user_id is None or principal.role is None:
        return None
    return ToolActor(
        tenant_id=principal.tenant_id,
        user_id=principal.user_id,
        role=principal.role,
        impersonating=principal.impersonating,
    )


def principal_of(actor: ToolActor) -> Principal:
    """The client principal a service that writes its own audit row needs, back from an
    actor: the inverse of `actor_for`, so an action and its button record the same person."""
    return Principal(
        realm="client",
        user_id=actor.user_id,
        tenant_id=actor.tenant_id,
        role=actor.role,
        impersonating=actor.impersonating,
    )


def staged_approver(actor: ToolActor, pending_args: Mapping[str, Any]) -> ToolActor:
    """The approver of a staged action, carrying the staged words as their own.

    A job stages an action after its planner judged the wording against what the person
    said (`stage_for_approval(said=...)`); the approval re-runs the planner with no
    conversation in hand. Without this, a line the owner dictated with a word the
    spoken-style guard refuses from Pip passed at staging and was refused at Approve, so
    the card could never be approved. Approving the card is the owner standing behind
    exactly those words, so they count as said."""

    def strings(value: Any) -> list[str]:
        if isinstance(value, str):
            return [value]
        if isinstance(value, Mapping):
            return [part for item in value.values() for part in strings(item)]
        if isinstance(value, list | tuple):
            return [part for item in value for part in strings(item)]
        return []

    return replace(actor, said=(*actor.said, *strings(pending_args)), staged=True)


def actor_realm(actor: ToolActor) -> str:
    """Which realm this actor came from, DERIVED rather than assumed.

    `actor_for` refuses a principal with no tenant, and an ADMIN principal carries a tenant
    only inside a D-22 view-as session — so an actor is admin-realm precisely when it is
    impersonating. Returning `"client"` unconditionally would have been one word and would
    have handed a client-writable column (`organizations.staff_may_curate_knowledge`) the
    power to widen an ADMIN principal.
    """
    return "admin" if actor.impersonating else "client"


def assistant_closed_to(actor: ToolActor) -> str | None:
    """Why the CLIENT assistant is shut to this actor, or `None` if it is open.

    A SECOND QUESTION FROM `may_act`, AND THE SPLIT IS D-587's. `may_act` answers "may this
    person do this THING", and for an operator in a view-as session the honest answer is
    now "yes" for `leads:write` and its siblings — the buttons beside the assistant do
    exactly that. What is shut is the ASSISTANT, all four of its routes, because asking it
    spends the CLIENT'S AI allowance (`copilot:use` is withheld — `rbac.VIEW_AS_MUTATIONS`
    carries the ground). The route gate already refuses them; this is the same refusal
    asked from inside, so a tool can never be planned or applied for an actor who could not
    legitimately have reached the assistant at all.

    WHY BOTH LAYERS. `plan_write`/`confirm` are reachable from `run_copilot`, which tests
    and future callers reach without a route. Before D-587 the permission check happened to
    cover this case; now it does not, and a defence that exists only because of an
    accidental overlap is a defence that disappears the day the overlap does.
    """
    if not actor.impersonating:
        return None
    return withheld_from_view_as(COPILOT_PERMISSION)


async def may_act(session: AsyncSession, actor: ToolActor, permission: Permission) -> bool:
    """`core/auth.requires`'s ladder, in a form a non-route caller can ask.

    NOT a re-derivation: the role table is `rbac.role_has` and the view-as clause is
    `rbac.withheld_from_view_as`, both imported. A second copy of either would be a second
    answer to "may this person do this", and the two would diverge on the day one of them
    was updated — which is exactly what D-587 would have caused had this file still spelled
    the rule as `impersonating and permission in MUTATING_PERMISSIONS`: the assistant would
    have kept refusing what the buttons beside it had started allowing.

    **AND `kb:write` IS DELEGATED RATHER THAN ANSWERED HERE, FOR THAT SAME REASON.** Since
    the founder's "give the staff perms allowing option to owner", who may curate knowledge
    is the role table PLUS one per-account switch an owner controls, and
    `kb/curation.may_curate_knowledge` is the one predicate that knows it — the same one
    `POST /v1/kb/sources` spends. Answering `kb:write` from `role_has` alone here would have
    made the assistant and the Add-Knowledge form disagree about one person in one account.

    THIS IS WHY THE FUNCTION TAKES A SESSION AND IS ASYNC. Every caller already has one, so
    the cost is a parameter rather than a connection.
    """
    if permission == CURATE_PERMISSION:
        return await may_curate_knowledge(
            session,
            realm=actor_realm(actor),
            role=actor.role,
            impersonating=actor.impersonating,
        )
    if not role_has(actor.role, permission):
        return False
    return not (actor.impersonating and withheld_from_view_as(permission) is not None)


@dataclass(frozen=True, slots=True)
class Plan:
    """A described intent. Produced by a READ, and by nothing else.

    `current` and `proposed` are the pair the whole design turns on: a person confirming
    "set this to hot" without being shown that it is already hot, or that it is currently
    won, is not making an informed decision, and a proposal that omitted them would be a
    button with a label instead of a description.

    `cost` and `reversal` are the two an approval card could not say before, and they are
    the two a person most needs in front of a launch. `cost is None` means "this costs
    nothing", which is a real answer and the reason that field is nullable; `reversal` is
    NOT nullable, because "can this be taken back" always has an answer and an action whose
    author did not write one is an action whose author did not think about it. Both are
    plain sentences a person reads, composed by US from what the planner READ — never by the
    model. **`reversal` must be honest in the negative direction**: "calls already placed
    cannot be recalled" is the sentence, not a softer one, because the UI offers an Undo for
    field fills and a person who has learned that Undo exists will assume it here.

    `args` is the CANONICAL argument dict — normalised by the tool, not the model's raw JSON
    — and it is what gets signed. So what executes is what was described, not what was asked
    for.
    """

    object_id: str
    title: str
    summary: str
    current: str | None
    proposed: str
    #: What this costs the account, in a sentence, or None for "nothing".
    cost: str | None
    #: Whether and how it can be taken back. Never None, never softened.
    reversal: str
    args: dict[str, Any]


@dataclass(frozen=True, slots=True)
class Executed:
    """What one action did.

    `applied` is False when the world was ALREADY in the requested state — a real outcome
    and not a failure, the same distinction `set_campaign_status` and `set_lead_status` make
    (D-65). It is reported rather than smoothed over because "I did nothing because it was
    already done" and "I did it" are different answers to the person who asked.

    `object_id` is the id the act PRODUCED, when the act produced one — an
    `agent_create` does not know the agent's id until it has run, and a person told "created"
    with nothing to open has been told half of it. `None` means "the object named at plan
    time is still the object", which is every other action.
    """

    applied: bool
    detail: str
    audit_summary: dict[str, Any]
    object_id: str | None = None
    #: What the activity log keeps instead of `detail`, when `detail` carries content the log
    #: must not hold (D-821: a call's second summary is shown once and not stored). `None`
    #: keeps `detail`, which is every other action.
    recorded: str | None = None
    #: The audit action this run is recorded under, when it depends on the arguments (the
    #: do-not-call restore records its ground in the action, as the console's does). `None`
    #: keeps `ActionTool.audit_action`, which is every other action.
    audit_action: str | None = None
    #: A one-time ticket for the file an export prepared (`crm/export_tickets.py`), handed to
    #: the browser on the confirm's answer and never recorded.
    download_ticket: str | None = None
    #: True when the act was QUEUED rather than done: a job will write the result later and
    #: may fail. The confirm card says "Started", never "Done", and follows the job where it
    #: can (`ProposalCard`); `applied` still says the request was accepted.
    queued: bool = False
    #: Further audit rows the screen's route writes for the same act, beside the action's
    #: own (a caller-memory flip, a request the change answered). `audit_log` keeps no
    #: summary, so a fact the route records in an action name is lost without its row.
    also_audit: tuple[AuditEntry, ...] = ()
    #: The client the act concerns, for a platform-scope admin action whose route audits it
    #: under that client (a healer incident's). `None` keeps the caller's tenant.
    audit_tenant_id: UUID | None = None
    #: The script draft the act queued (`script_draft`), so the confirm's answer can name it
    #: and the panel can follow it live. `None` for every other action.
    draft: StartedDraft | None = None


@dataclass(frozen=True, slots=True)
class AuditEntry:
    """One extra `audit_log` row an action writes (`Executed.also_audit`). Ids and closed-set
    values only (hard rule 6). `tenant_id` None means the action's own row's tenant."""

    action: str
    object_type: str
    object_id: str
    tenant_id: UUID | None = None


#: A tool's read half: session (tenant-scoped) → described plan. READS ONLY, on every tier.
Planner = Callable[[AsyncSession, "ToolActor", Mapping[str, Any]], Awaitable[Plan]]
#: A tool's write half. Reached from `confirm` (tier 2) or `run_immediate` (tier 1) and
#: from nowhere else.
Executor = Callable[[AsyncSession, "ToolActor", Mapping[str, Any]], Awaitable[Executed]]
#: Checks the model's arguments against what the person wrote in this conversation (their
#: own messages, latest last) and returns why they do not rest on it, or None (D-833).
Grounding = Callable[[Mapping[str, Any], Sequence[str]], str | None]


class UndoRefusedError(Exception):
    """The inverse cannot run, for a reason the person can read (D-694).

    Raised by an `Undo.invert` when the record is no longer in the state the action left it
    in — somebody changed it since — or when the inverse would itself be an act the
    immediate tier may not perform. `reason` is an authored sentence naming no value.
    """

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


@dataclass(frozen=True, slots=True)
class UndoRecord:
    """What an inverse is handed: the action's own row, read back (D-694).

    `args` are the CANONICAL arguments the executor ran with, `prior_state` is what
    `Undo.capture` read BEFORE the executor ran, and `result_state` is what it read AFTER.
    The inverse compares the live row against `result_state` (the compare half of the CAS)
    and restores `prior_state` (the swap half), under a row lock it takes itself.
    """

    object_id: str
    args: Mapping[str, Any]
    prior_state: Mapping[str, Any]
    result_state: Mapping[str, Any]


#: Reads the fields the action is about to change, BEFORE it changes them. Ids, statuses
#: and names only — the row of a client's own business object, never a caller's data.
StateCapture = Callable[[AsyncSession, "ToolActor", Mapping[str, Any]], Awaitable[dict[str, Any]]]
#: Restores `prior_state` with compare-and-swap. Returns the sentence the person reads.
Inverter = Callable[[AsyncSession, "ToolActor", UndoRecord], Awaitable[str]]


@dataclass(frozen=True, slots=True)
class Undo:
    """HOW AN IMMEDIATE ACTION IS TAKEN BACK — designed before the action, not after (D-694).

    The founder's rule is that a reversible action runs without a click AND leaves an Undo
    in its receipt. That promise is only as good as the inverse, so every `immediate` tool
    must declare one at registration (`ActionTool.__post_init__` refuses otherwise):

    * `capture` reads the state the executor is about to overwrite. It runs in the SAME
      transaction as the executor and immediately before it, so nothing can move between
      the read and the write that the transaction does not also see.
    * `capture` runs a SECOND time after the executor, and that read is stored as
      `result_state`: the value the inverse requires to still be there.
    * `invert` locks the row, compares it with `result_state`, refuses with
      `UndoRefusedError` if anything changed, and otherwise restores `prior_state` through
      the same service function the console's own button uses.

    A `confirm` tool declares `None`: it is irreversible or costly by definition, and its
    card says how (or whether) it can be taken back, in words.
    """

    capture: StateCapture
    invert: Inverter


@dataclass(frozen=True, slots=True)
class ActionTool:
    """One action the assistant can take.

    The `permission` is the one the HUMAN's route already declares for the same act, read
    off that route rather than chosen here: `PATCH /v1/leads/{id}` is `leads:write`,
    `POST /v1/dnc` and `POST /v1/campaigns/{id}/pause` are both `leads:dispatch`,
    `POST /v1/agents` and `POST /v1/agents/{id}/activate` are `org:manage`,
    `POST /v1/campaigns/{id}/launch` is `leads:dispatch`. Picking a different one would be
    this feature quietly disagreeing with the console about who may do what.

    `tier` has no default. See the module docstring — this is the field a mis-set value
    turns into an incident, so the language refuses to guess it.
    """

    name: str
    #: NO DEFAULT. A new action states its tier or fails to register.
    tier: ActionTier
    permission: Permission
    object_type: str
    audit_action: str
    schema: Mapping[str, Any]
    plan: Planner
    execute: Executor
    #: Where the result lives, as a person would find it ("under Agents in your dashboard").
    #: The founder's cross-screen rule: act from wherever they are, then SAY where it went,
    #: rather than navigating them or pre-filling a form for them to save.
    where: str
    #: NO DEFAULT, for `tier`'s reason (D-694). An `immediate` tool MUST carry its inverse;
    #: a `confirm` tool carries `None`. Checked at construction, so a tool that is cheap to
    #: run and impossible to take back cannot be registered as immediate.
    undo: Undo | None
    #: The executor pays an outside provider before it returns (a model call). The money
    #: cannot be rolled back with the transaction, so once the executor has returned, a
    #: failure later in `confirm` keeps the token spent rather than letting the same card
    #: pay again (D-821; the route it replaced held its idempotency claim for this reason).
    external_spend: bool = False
    #: Run when a call is proposed or staged in a conversation, before the planner (D-833).
    #: Not at approval: the re-plan there has no conversation, and the person's click on a
    #: card that showed the arguments is their own word for them.
    grounded: Grounding | None = None
    #: The one agent action whose subject is a deleted (archived) agent: restoring it.
    #: Every other agent-subject tool is refused on one (`write_tools._refuse_a_deleted_agent`).
    acts_on_archived: bool = False
    #: The emailed-code action string the console BUTTON for this act demands (D-730), as a
    #: template over the arguments with `{org}` for the account's slug — e.g.
    #: `lambda args: "buy_number:{org}"`. Confirming or approving it then demands the same
    #: code (D-893 F4); `None` when the button asks for none, and the template returns
    #: `None` for a call its button would not gate (inviting staff rather than an owner).
    action_code: Callable[[Mapping[str, Any]], str | None] | None = None
    #: The planner's canonical `args` hold what only the executor takes (a row id it found, a
    #: version it read, another shape), so the planner cannot read them back. A background
    #: task's approval then keeps the call AS ASKED and plans it again from that; without this
    #: the approval refuses its own arguments (`write_tools._pending_args`).
    replans_as_asked: bool = False

    def __post_init__(self) -> None:
        # A CONFIRM action may declare an Undo too (D-893 F4): it needed a click because it
        # reaches a caller or the live agent, and where an exact inverse exists the activity
        # log offers it after the change. An IMMEDIATE one must.
        if self.tier == "immediate" and self.undo is None:
            raise ValueError(
                f"{self.name}: an immediate action must declare its inverse (D-694); "
                "make it `confirm` if it cannot be taken back"
            )


def account_code(verb: str) -> Callable[[Mapping[str, Any]], str]:
    """`ActionTool.action_code` for a button whose code is `<verb>:<org slug>`."""

    def template(args: Mapping[str, Any]) -> str:
        del args
        return f"{verb}:{{org}}"

    return template


def language_refusal_in(exc: ValidationError) -> str | None:
    """The `OfferedLanguage` refusal inside a validation failure, if there is one: our own
    sentence, naming the languages this account may choose and no caller data, so it may
    reach the model where pydantic's own messages may not."""
    for error in exc.errors():
        refusal = (error.get("ctx") or {}).get("error")
        if isinstance(refusal, LanguageRefusedError):
            return str(refusal)
    return None


def parse_args[M: BaseModel](model: type[M], args: Mapping[str, Any]) -> M:
    """Tool arguments as a typed object, or a refusal the model can act on.

    Pydantic's own message is not forwarded: it names internal field paths and can quote the
    offending VALUE, and this string becomes both a log line and a prompt.

    A field the call leaves out is sent as null, which every optional field reads as "leave
    it": the schemas mark every property required (`action_schema`, the strict convention),
    but only OpenAI's strict mode enforces that, and a model on another provider names just
    the fields it means to change. A field that cannot be null is still refused by name.
    """
    filled = {name: None for name, field in model.model_fields.items() if field.is_required()}
    try:
        return model.model_validate(filled | dict(args))
    except ValidationError as exc:
        refusal = language_refusal_in(exc)
        if refusal is not None:
            raise WriteRefusedError(refusal) from exc
        # The whole path (`fields.2.type`), so the model can mend the one item it got wrong
        # rather than resend the list blind; still names only, never a value.
        paths = sorted(
            {".".join(str(part) for part in error["loc"]) for error in exc.errors() if error["loc"]}
        )
        named = ", ".join(f"`{path}`" for path in paths[:8]) or "the arguments"
        raise WriteRefusedError(f"{named} was missing or the wrong shape") from exc


def action_schema(name: str, description: str, properties: dict[str, Any]) -> dict[str, Any]:
    """One action's definition in the subset openai-python's `to_strict_json_schema`
    preserves (`prompt.set_fields_tool` argues the subset; this is the same shape so that a
    reader comparing the two finds one convention).

    A FUNCTION rather than dict literals so the envelope — `strict`, every property
    required, `additionalProperties: false` — cannot drift between the tools. The ORDER of
    keys is insertion order and is pinned by `write_tools_test.py`, because the tool block
    is part of the cacheable prompt prefix and a reordering is a cache miss on every request.

    WHAT IS THIS FUNCTION'S AND WHAT IS `prompt.function_tool`'s: the ENVELOPE is
    `function_tool`, spelled once for `set_fields`, for the read tools and for these. What
    stays here is the PARAMETERS object, because "every property is REQUIRED" is a fact
    about the action tools specifically — and it is a statement about the `required` array,
    not about optionality. A genuinely optional argument is spelled `anyOf: [T, null]` AND
    listed in `required`, which is the same shape a read tool uses and the only one
    `to_strict_json_schema` accepts: strict mode has no way to say "may be absent", so an
    absent argument is a null one.
    """
    return function_tool(
        name=name,
        description=description,
        parameters={
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    )


#: Said at the end of every TIER 2 tool's description. The confirmation trigger is in code —
#: this sentence is not what makes it true — but a model that believes it has ACTED will tell
#: the person it has, and that lie is the one thing the code cannot prevent.
#: Short because it is repeated on every confirm tool in the cacheable tool array (D-779);
#: the system prompt explains the two kinds once, and this labels which one a tool is.
PROPOSES_ONLY: Final = (
    " Confirm-first: the person confirms it. Say you suggested it, never that you did it."
)

#: Said at the end of every TIER 1 tool's description. The opposite sentence, for the
#: opposite reason: an action that really has run must not be described as a suggestion, or
#: the person goes looking for a Confirm button that will never appear. "Undo" is true of
#: every such tool because `ActionTool.__post_init__` refuses an immediate tool without one.
DOES_IT: Final = " Immediate, with an Undo. Only when asked; then say what you did and where."

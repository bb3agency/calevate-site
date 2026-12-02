"""Per-agent in-call actions: registered at publish, kept in shape, removed at unpublish.

On every engine that runs our agents the in-call tools (opt-out, call-back, call-back cancel,
the client's own, and the knowledge search where the engine has none) are HTTPS calls from
that engine to `worker/engine_actions.py`, carrying a header whose value is ours. WHAT they
are is decided here and is one set on every engine (`definitions`); HOW an engine is told is
`engine/in_call_client`. One function answers "make this agent's actions exist, be ours and
be switched on", and the publish path and the drift sweep both use it, as
`engine_webhooks.ensure_agent_webhook` does for the results endpoint.

THE SECRET. Minted here (`secrets.token_urlsafe`), sealed under `PLATFORM_KEK` on the
agent's `engine_agent_routes` row (migration e8a4c2f17b39) and sent as the action header.
The vendor never returns a header value (create-action.md:7), so when we hold no usable
secret — first publish, a lost KEK, a downgraded column — a new one is minted and every
action's header set is replaced with it (update-action.md:7: sending headers replaces the
whole set), which leaves no action carrying a value we cannot verify.

WHY NO `test` BEFORE ENABLING AT PUBLISH, although the vendor recommends it
(create-action.md:7). A test makes the vendor call our endpoint, and our endpoint verifies
the header against the secret this publish has not committed yet: on a first publish every
test would fail. The drift sweep, which runs on committed state, makes that probe instead
(`check_agent_actions`).

NO HAND-OVER ACTION OF OURS (founder decision 9, 10 Oct 2026). With a destination on duty the
agent hands over through the vendor's built-in `escalate_to_human` (D-690). With nobody on
duty it used to hold `connect_to_staff_member`, which could only answer "nobody can be put
through, offer a call back": the model fired it for questions it could not answer, ahead of
searching its knowledge (first live call, `docs/evidence/first-call-review-2026-10-10.md`
F-2). So it is never registered, and one held from before is removed at the next publish or
drift sweep. What the agent says when nobody is on duty is in its prompt
(`calevate_shared.engine.compose_engine_prompt`).

DESCRIPTIONS. Our actions carry platform text only (hard rule 5, D-674): an action
description is a prompt the model obeys. A CLIENT's action (D-700, `client_definitions`)
carries the description the client wrote for it — saying when to use their own system is
the point of the feature — and every one ends with platform text that binds the model to
the answer's `say`. It cannot withdraw the truthful answers: those are in the agent's
instructions, which `compose_engine_prompt` writes after the client's fence, and an
action description is not an instruction the platform composes above them.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from typing import Final, Literal, cast
from urllib.parse import urlencode
from uuid import UUID

from calevate_shared.config import SELECTABLE_ENGINES, EngineName
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.actions.schema import CALLER_AGREED_ARG, CALLER_WORDS_ARG, ParamSpec
from apps.api.actions.service import LoadedTool, in_call_tools
from apps.api.core.alerting import alert
from apps.api.core.envelope import Envelope, envelope_from_row, seal, unseal
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings, is_public_callback_base
from apps.api.db.session import tenant_session
from apps.api.engine.hosted_platform import OWN_KNOWLEDGE_TOOL, hosted_agent_limits
from apps.api.engine.in_call_client import InCallClient, WritesActionsTogether, in_call_client
from apps.api.engine.thinnest_actions import ActionDefinition, ActionParam
from apps.api.team_alerts import service as team_alerts

log = get_logger(__name__)

THINNEST: Final = "thinnest"

#: Engines whose in-call tools are requests to our API: every engine that runs real calls.
#: `fake` runs none.
ACTION_ENGINES: Final = frozenset(SELECTABLE_ENGINES) - {"fake"}

#: Where the actions land: `/v1/worker/` is already the in-call write surface (its rate
#: profile, its load-shed exemption and its nginx zone are what a caller waiting on a tool
#: needs), and `check_public_routes` declares each route under it by name.
ACTIONS_PATH: Final = "/v1/worker/engine-actions"
AGENT_QUERY_PARAM: Final = "agent"

#: Tool leaf -> the action name the model sees. Names are the vendor's pattern
#: `^[a-z][a-z0-9_]{2,39}$` (create-action.md:412) and must not read as one of the agent's
#: built-in tools (`thinnest_actions.clashes_with_built_in`). The vendor refused the earlier
#: set on 10 Oct 2026 without naming the clash, so every name here is far from every
#: built-in id.
OPT_OUT: Final = "opt-out"
CALLBACK: Final = "callback"
CALLBACK_CANCEL: Final = "callback-cancel"
HANDOFF: Final = "handoff"
KNOWLEDGE: Final = "knowledge"
ACTION_NAMES: Final[dict[str, str]] = {
    OPT_OUT: "add_number_to_do_not_call",
    CALLBACK: "arrange_return_call",
    CALLBACK_CANCEL: "cancel_return_call",
    HANDOFF: "connect_to_staff_member",
}
#: The search of the business's knowledge. Apart from the set above because only an engine
#: with no search of its own is given it, and on ThinnestAI the name is the built-in one's.
KNOWLEDGE_ACTION_NAME: Final = OWN_KNOWLEDGE_TOOL
#: The names registered before 10 Oct 2026. An agent published under them may still hold
#: them, so publishing and retiring remove them as ours.
LEGACY_ACTION_NAMES: Final = frozenset(
    {"record_do_not_call", "schedule_call_back", "cancel_call_back", "request_human_handoff"}
)
#: Names of ours an agent may still hold and must not: the pre-10 Oct set and the hand-over
#: action no agent is given any more (module docstring).
RETIRED_ACTION_NAMES: Final = LEGACY_ACTION_NAMES | {ACTION_NAMES[HANDOFF]}

_OPT_OUT_DESCRIPTION = (
    "Call this the moment the caller asks not to be contacted again: 'stop calling me', "
    "'remove my number', 'don't call again', or the same in any language. It is what "
    "actually removes them, so call it before you promise anything. Do NOT call it when "
    "they only want a different time or no call-back about this one thing; use "
    "cancel_return_call for that. Read the answer's 'say' before you speak: it tells you "
    "whether they were really removed."
)
#: "Book exactly what they said": told "call back in two days", an agent booked ten in the
#: morning on its own (Rytu Khata call of 29 Nov 2026), reading "resolve it yourself" as leave
#: to choose. Resolving is only turning their words into a date and a clock time.
_CALLBACK_DESCRIPTION = (
    "Book a call back for this caller. Ask once which day and time suit them, never again. "
    "Given a day only, call it with that day and the time left empty: the answer offers a "
    "time to ask once. Book only what they said or agreed to, as a "
    "calendar date (YYYY-MM-DD) and a 24-hour time (HH:MM) in Indian time; never pass their "
    "words. Call it FIRST with confirmed set to no, before you say any time yourself; say the "
    "answer's time to them once, and only when they agree call it again with confirmed set to "
    "yes. If the answer "
    "refuses the time, offer what it suggests instead. Do what the answer's 'say' tells you."
)
_CALLBACK_CANCEL_DESCRIPTION = (
    "Call this when the caller no longer wants a call back they were promised: "
    "'actually, don't ring me back'. It cancels every call back waiting for them and stops "
    "their follow-up calls. If they asked never to be called again at all, use "
    "add_number_to_do_not_call instead. Do what the answer's 'say' tells you."
)


_KNOWLEDGE_DESCRIPTION = (
    "Search this business's own knowledge: what it sells and what that costs, its rules and "
    "offers, its people and places, and how things are done. Call it before you say you do "
    "not know something about the business, and before you state a fact your instructions do "
    "not give. Do what the answer's 'say' tells you."
)


def _url(engine: str, engine_agent_ref: str, leaf: str) -> str:
    base = (get_settings().engine_actions_base_url or "").strip().rstrip("/")
    query = urlencode({AGENT_QUERY_PARAM: engine_agent_ref})
    return f"{base}{ACTIONS_PATH}/{engine}/{leaf}?{query}"


def knowledge_definition(engine: str, engine_agent_ref: str) -> ActionDefinition:
    """The search of the business's knowledge, on an engine with none of its own. The question
    is asked for in English because our store holds an English line beside every passage and a
    caller's own language may share no word with it (`retrieval/pgvector`)."""
    return ActionDefinition(
        name=KNOWLEDGE_ACTION_NAME,
        description=_KNOWLEDGE_DESCRIPTION,
        url=_url(engine, engine_agent_ref, KNOWLEDGE),
        parameters=(
            ActionParam(
                "question",
                "What to look up, in plain English, with every name the caller said (a "
                "product, a place, a person).",
                True,
            ),
        ),
    )


def definitions(engine: str, engine_agent_ref: str) -> tuple[ActionDefinition, ...]:
    """The actions every agent holds, in a fixed order."""

    def url(leaf: str) -> str:
        return _url(engine, engine_agent_ref, leaf)

    return (
        ActionDefinition(
            name=ACTION_NAMES[OPT_OUT],
            description=_OPT_OUT_DESCRIPTION,
            url=url(OPT_OUT),
            parameters=(
                ActionParam(
                    "reason",
                    "A few of the caller's own words asking not to be called, in the "
                    "language they said them. Leave it empty if they gave none.",
                    False,
                ),
                ActionParam(
                    "language",
                    "BCP-47 code of the language they said it in, e.g. te-IN.",
                    False,
                ),
            ),
        ),
        ActionDefinition(
            name=ACTION_NAMES[CALLBACK],
            description=_CALLBACK_DESCRIPTION,
            url=url(CALLBACK),
            parameters=(
                ActionParam(
                    "callback_date", "The day, as YYYY-MM-DD. Never a relative word.", True
                ),
                ActionParam(
                    "callback_time",
                    "The time, as HH:MM on a 24-hour clock, Indian time. 4 PM is 16:00. Empty "
                    "when they gave a day only.",
                    False,
                ),
                ActionParam(
                    "confirmed",
                    "yes ONLY after you read the resolved time back to the caller and they "
                    "agreed to it; no on the first call.",
                    True,
                ),
                ActionParam(
                    "note",
                    "One short line on what the call back is for, for the person who makes "
                    "it, who has heard none of this conversation.",
                    False,
                ),
                ActionParam("language", "BCP-47 code of the caller's language, e.g. te-IN.", False),
            ),
        ),
        ActionDefinition(
            name=ACTION_NAMES[CALLBACK_CANCEL],
            description=_CALLBACK_CANCEL_DESCRIPTION,
            url=url(CALLBACK_CANCEL),
            parameters=(),
        ),
    )


# --- the client's own actions (D-700) ------------------------------------------------

#: The path leaf under `ACTIONS_PATH/{engine}/` that a client action's url carries. It is
#: also how a held vendor action is recognised as one WE registered for a client, whatever
#: host `ENGINE_ACTIONS_BASE_URL` named when it was made.
CLIENT_LEAF: Final = "client"

#: Appended to every client action's description: platform text that tells the model to
#: follow the answer's `say`, as our own actions do, so a client's description cannot leave
#: the model to improvise about whether something happened.
CLIENT_DESCRIPTION_SUFFIX: Final = (
    " Always do what the answer's 'say' tells you, and never tell the caller something was "
    "done unless the answer says it was."
)


#: Appended to a caller lookup's description. No pre-answer hook exists for an inbound call
#: (D-700, `actions/pre_dial.py`), so the lookup is the agent's first action and its opening
#: line is what the caller hears while it runs; on an outbound call the dial already carried
#: what it found, so a second lookup is a wasted turn.
CALLER_LOOKUP_TIMING: Final = (
    " On a call that came IN, call this once, straight after your opening line and before "
    "you ask anything; on a call you placed, do not call it."
)


#: Appended to every action that sends the caller a WhatsApp (a message or a payment link),
#: with the two parameters below (D-784). The instruction lives in the action, not the
#: platform prompt: it is read exactly when the model is about to send, and it costs the
#: in-call prompt budget nothing (`tests/agent_prompt_budget_test.py`).
WHATSAPP_CONSENT_TIMING: Final = (
    " Before you call this, ask the caller in their own language: 'Shall I send this on "
    "WhatsApp to this number?' Call it only after they answer, and pass their answer."
)
WHATSAPP_CONSENT_PARAMS: Final = (
    ActionParam(
        CALLER_AGREED_ARG,
        "yes ONLY if you asked 'Shall I send this on WhatsApp to this number?' on this "
        "call and the caller clearly said yes; no if they said no. Never yes without asking.",
        True,
    ),
    ActionParam(
        CALLER_WORDS_ARG,
        "The caller's own reply to that question, word for word in the language they "
        "said it, for example 'haan, bhej do'. Never invent it.",
        True,
    ),
)
#: The kinds that send the caller a WhatsApp.
WHATSAPP_SENDING_KINDS: Final = frozenset({"whatsapp", "payment_link"})


def is_client_action(engine: str, url: str) -> bool:
    return f"{ACTIONS_PATH}/{engine}/{CLIENT_LEAF}/" in url


def client_action_url(engine: str, engine_agent_ref: str, name: str) -> str:
    return _url(engine, engine_agent_ref, f"{CLIENT_LEAF}/{name}")


def client_actions_max(engine: str) -> int:
    """How many of a client's own actions one agent of `engine` may carry. Refused here by
    name rather than discovered as a vendor's 400 at publish."""
    return hosted_agent_limits(engine).client_actions_max


def too_many_client_actions(engine: str) -> ProblemError:
    return ProblemError.business_rule(
        "client_actions_over_limit",
        f"An agent can use at most {client_actions_max(engine)} actions during a call.",
        remediation="Switch off an action you use less, then try again.",
    )


#: Appended to a calendar action's time parameters: the executor reads ISO 8601 only, and
#: the model needs the shape before its first call rather than after a refusal.
CALENDAR_TIME_FORMAT: Final = (
    " Give it as YYYY-MM-DDTHH:MM in Indian time, never the caller's words. If you do not "
    "know today's date, call anyway: the answer tells you the date."
)


def _param_description(tool: LoadedTool, name: str, description: str) -> str:
    if tool.kind == "calendar" and name in (
        tool.config.get("start_param"),
        tool.config.get("end_param"),
    ):
        return description.strip() + CALENDAR_TIME_FORMAT
    return description


async def client_definitions(
    session: AsyncSession, engine: str, engine_agent_ref: str, agent_id: UUID
) -> tuple[ActionDefinition, ...]:
    """The client's live during-call actions as vendor actions on THIS agent, in the agent's
    own workspace (its handle carries it, D-693). Only the agent-filled parameters are
    declared; static and call values are applied by our executor."""
    tools = await in_call_tools(session, agent_id=agent_id)
    # An inbound line's engine agent (D-997) carries the agent's actions less the ones the
    # line switched off, as its config's `action_tools` does; the route names the line.
    off = (
        await session.execute(
            text(
                "SELECT l.actions_off FROM engine_agent_routes r "
                "JOIN inbound_lines l ON l.id = r.inbound_line_id "
                "WHERE r.engine = :engine AND r.engine_agent_ref = :ref"
            ),
            {"engine": engine, "ref": engine_agent_ref},
        )
    ).scalar_one_or_none()
    if off:
        tools = [tool for tool in tools if tool.name not in set(off)]
    # Tell my team (D-904) shares the client's action budget: it is one more action the vendor
    # agent carries, and whether the vendor counts it against the eight is not documented.
    tell_team = await team_alerts.in_call_live(session, agent_id)
    count = len(tools) + (1 if tell_team else 0)
    if count > client_actions_max(engine):
        raise too_many_client_actions(engine)
    out: list[ActionDefinition] = []
    if tell_team:
        out.append(
            ActionDefinition(
                name=team_alerts.TEAM_ACTION_NAME,
                description=team_alerts.TEAM_ACTION_DESCRIPTION + CLIENT_DESCRIPTION_SUFFIX,
                url=client_action_url(engine, engine_agent_ref, team_alerts.TEAM_ACTION_NAME),
                parameters=(
                    ActionParam(
                        team_alerts.TEAM_PROBLEM_PARAM, team_alerts.TEAM_PROBLEM_DESCRIPTION, True
                    ),
                ),
                speak_before=None,
                client=True,
            )
        )
    for tool in tools:
        params = tuple(
            ActionParam(
                spec.name, _param_description(tool, spec.name, spec.description), spec.required
            )
            for spec in (ParamSpec.model_validate(raw) for raw in tool.params)
            if spec.source == "ai"
        )
        lookup = tool.kind == "caller_lookup"
        sends_whatsapp = tool.kind in WHATSAPP_SENDING_KINDS
        if sends_whatsapp:
            params = (*params, *WHATSAPP_CONSENT_PARAMS)
        out.append(
            ActionDefinition(
                name=tool.name,
                description=(
                    tool.description.strip()
                    + (CALLER_LOOKUP_TIMING if lookup else "")
                    + (WHATSAPP_CONSENT_TIMING if sends_whatsapp else "")
                    + CLIENT_DESCRIPTION_SUFFIX
                ),
                url=client_action_url(engine, engine_agent_ref, tool.name),
                parameters=params,
                # The lookup runs under the opening line, so it says nothing of its own.
                speak_before=None
                if lookup
                else (tool.pre_call_message or "").strip()[:200] or None,
                client=True,
            )
        )
    return tuple(out)


async def sync_client_actions_now(session: AsyncSession, *, agent_id: UUID) -> str:
    """Bring every LIVE engine agent in this agent's voice in line with its client actions
    now, after a change on the Actions or Connections screen or the in-call team switch,
    rather than at the next publish.

    Every active route, not the newest: since D-1019 each campaign and inbound line holds its
    own engine agent with the agent's actions, so syncing one left the others carrying the
    old set until the drift sweep. A no-op for an agent with no active route on an action
    engine. Returns `deferred` when any one could not be updated, else `synced`.
    """
    rows = (
        await session.execute(
            text(
                "SELECT engine, engine_agent_ref FROM engine_agent_routes "
                "WHERE agent_id = :aid AND active AND engine = ANY(:engines) "
                "ORDER BY updated_at DESC"
            ),
            {"aid": agent_id, "engines": sorted(ACTION_ENGINES)},
        )
    ).all()
    routes = [(str(r[0]), str(r[1])) for r in rows if str(r[0]) in ACTION_ENGINES]
    if not routes:
        return "not_applicable"
    outcomes = [
        await _sync_one(session, agent_id=agent_id, engine=engine, ref=ref)
        for engine, ref in routes
    ]
    return "deferred" if "deferred" in outcomes else "synced"


async def _sync_one(session: AsyncSession, *, agent_id: UUID, engine: str, ref: str) -> str:
    """One engine agent. A failure never fails the client's save: the in-call door executes
    only what is live here (`actions.service.in_call_tool`), so a vendor action left behind
    answers "cannot be done right now", and the drift sweep repairs it; an operator is told.
    """
    try:
        await ensure_agent_actions(session, engine=engine, engine_agent_ref=ref)
    except ProblemError as exc:
        if exc.code == "client_actions_over_limit":
            raise
        log.warning(
            "client_actions_sync_deferred", extra={"agent_id": str(agent_id), "reason": exc.code}
        )
        alert(
            "CORE_LOGIC",
            "client_actions_not_synced",
            detail=(
                "a client changed an agent's actions and the voice platform could not be "
                f"updated ({exc.code}); the drift sweep will retry. Until then a removed "
                "action answers 'cannot be done right now' and a new one is not offered."
            ),
            agent_id=str(agent_id),
        )
        return "deferred"
    except Exception as exc:
        # Not only our own refusals: a transport error, a vendor answer we cannot read or a
        # workspace guard would otherwise turn a saved action into a 500 the client retries.
        log.exception(
            "client_actions_sync_failed",
            extra={"agent_id": str(agent_id), "error": type(exc).__name__},
        )
        alert(
            "CORE_LOGIC",
            "client_actions_not_synced",
            detail=(
                "a client changed an agent's actions and updating the voice platform failed "
                f"unexpectedly ({type(exc).__name__}); the drift sweep will retry."
            ),
            agent_id=str(agent_id),
        )
        return "deferred"
    return "synced"


# --- the secret ----------------------------------------------------------------------


def action_secret_context(engine: str, engine_agent_ref: str) -> str:
    """The AAD binding a sealed secret to ONE route row, so it cannot be moved to another
    agent's row and verify that agent's actions."""
    return f"engine_action_secret:{engine}:{engine_agent_ref}"


_SECRET_COLUMNS: Final = (
    "action_secret_ciphertext, action_secret_nonce, action_secret_dek_wrapped, "
    "action_secret_dek_nonce, action_secret_kek_version"
)


def open_action_secret(envelope: Envelope, *, engine: str, engine_agent_ref: str) -> str | None:
    """The plaintext, or None when no configured key opens it (`unseal` has logged why)."""
    try:
        return unseal(envelope, context=action_secret_context(engine, engine_agent_ref))
    except ProblemError:
        return None


async def _store_secret(
    session: AsyncSession, *, engine: str, engine_agent_ref: str, secret: str
) -> None:
    envelope = seal(secret, context=action_secret_context(engine, engine_agent_ref))
    await session.execute(
        text(
            "UPDATE engine_agent_routes SET action_secret_ciphertext = :ct, "
            "action_secret_nonce = :n, action_secret_dek_wrapped = :dw, "
            "action_secret_dek_nonce = :dn, action_secret_kek_version = :kek, "
            "updated_at = now() WHERE engine = :engine AND engine_agent_ref = :ref"
        ),
        {
            "ct": envelope.ciphertext,
            "n": envelope.nonce,
            "dw": envelope.dek_wrapped,
            "dn": envelope.dek_nonce,
            "kek": envelope.kek_id,
            "engine": engine,
            "ref": engine_agent_ref,
        },
    )


async def _held_secret(
    session: AsyncSession, engine: str, engine_agent_ref: str
) -> tuple[bool, str | None, UUID | None]:
    """(route exists, usable secret, our agent). Locks the row so two publishes cannot both
    mint one."""
    row = (
        await session.execute(
            text(
                f"SELECT {_SECRET_COLUMNS}, agent_id FROM engine_agent_routes "
                "WHERE engine = :engine AND engine_agent_ref = :ref FOR UPDATE"
            ),
            {"engine": engine, "ref": engine_agent_ref},
        )
    ).first()
    if row is None:
        return False, None, None
    agent_id = UUID(str(row[5])) if row[5] is not None else None
    envelope = envelope_from_row(tuple(row[:5]))
    if envelope is None:
        return True, None, agent_id
    return (
        True,
        open_action_secret(envelope, engine=engine, engine_agent_ref=engine_agent_ref),
        agent_id,
    )


# --- converge ------------------------------------------------------------------------

ActionsOutcome = Literal["not_applicable", "converged"]


@dataclass(frozen=True, slots=True)
class ActionsReconciliation:
    outcome: ActionsOutcome
    #: Actions that did not exist and were made.
    created: int = 0
    #: Actions that existed and differed from ours (or carried a header we no longer hold).
    repaired: int = 0
    #: Actions that matched but had been switched off.
    reenabled: int = 0
    #: A new secret was minted and every action's header replaced.
    rekeyed: bool = False
    #: Client actions held at the vendor that are no longer live here, deleted.
    removed: int = 0

    @property
    def changed_live_agent(self) -> bool:
        """Something at the vendor had moved away from what we published."""
        return bool(self.repaired or self.reenabled or self.removed or self.rekeyed)


async def _call_backs_allowed(session: AsyncSession, agent_id: UUID | None) -> bool:
    """Can this agent's account keep a call back? Not while it is a restricted trial."""
    if agent_id is None:
        return True
    from apps.api.compliance.trial_access import restricting_trial

    tenant_id = (
        await session.execute(text("SELECT tenant_id FROM agents WHERE id = :a"), {"a": agent_id})
    ).scalar()
    return tenant_id is None or await restricting_trial(session, tenant_id=tenant_id) is None


def _platform_names(engine: str) -> frozenset[str]:
    """The names that are ours on `engine`, whatever address they were registered with."""
    names = frozenset(ACTION_NAMES.values())
    if hosted_agent_limits(engine).knowledge_is_ours:
        names |= {KNOWLEDGE_ACTION_NAME}
    return names


async def _has_knowledge(session: AsyncSession) -> bool:
    """Is any of this account's knowledge live? With none, a search is a wasted turn the
    caller waits through."""
    found = await session.execute(text("SELECT EXISTS (SELECT 1 FROM kb_chunks WHERE is_active)"))
    return bool(found.scalar())


def _client_for(engine: str) -> InCallClient:
    # `ACTION_ENGINES` holds only names `in_call_client` answers for.
    return in_call_client(cast("EngineName", engine))


def _refuse_private_base() -> None:
    if not is_public_callback_base(get_settings().engine_actions_base_url):
        raise ProblemError(
            kind="validation",
            code="engine_actions_url_not_public",
            title="The address for in-call actions is not reachable from the internet",
            detail=(
                "ENGINE_ACTIONS_BASE_URL must be the API's public, secure address before agents "
                "publish on this voice platform."
            ),
            remediation=(
                "Set ENGINE_ACTIONS_BASE_URL in the ops console to the API's public secure "
                "address, such as api.calevate.tech, and publish again."
            ),
        )


async def ensure_agent_actions(
    session: AsyncSession,
    *,
    engine: str,
    engine_agent_ref: str,
    client: InCallClient | None = None,
) -> ActionsReconciliation:
    """Make this vendor agent's actions exist, carry our header, and be switched on.

    Call it in the SAME tenant session that wrote the agent's `engine_agent_routes` row,
    after that write. A no-op on an engine whose tools are not vendor-side actions, so the
    publish path may call it for every engine. Converges by NAME, which the vendor keeps
    unique per agent (create-action.md:162-164), so a republish never makes a second one.

    A hand-over action of ours still held from before founder decision 9 is removed.
    """
    if engine not in ACTION_ENGINES:
        return ActionsReconciliation(outcome="not_applicable")
    exists, secret, agent_id = await _held_secret(session, engine, engine_agent_ref)
    if not exists:
        raise ProblemError(
            kind="conflict",
            code="engine_route_absent",
            title="The agent has no engine route yet",
            detail="In-call actions are registered against the agent's engine route.",
            remediation="Save the agent's engine route in this same transaction first.",
        )
    _refuse_private_base()
    actions = client or _client_for(engine)
    rekeyed = secret is None
    if secret is None:
        secret = secrets.token_urlsafe(32)
        await _store_secret(
            session, engine=engine, engine_agent_ref=engine_agent_ref, secret=secret
        )

    clients = (
        await client_definitions(session, engine, engine_agent_ref, agent_id)
        if agent_id is not None
        else ()
    )
    held = {action.name: action for action in await actions.list_actions(engine_agent_ref)}
    created = repaired = reenabled = 0
    # A restricted free trial cannot place a call back (D-697), so its agents are not given
    # the booking action at all (founder decision 1); the prompt says the same, and the tool
    # refuses on a trial either way. Read here, so the drift sweep follows a first payment.
    ours = [
        d
        for d in definitions(engine, engine_agent_ref)
        if d.name != ACTION_NAMES[CALLBACK] or await _call_backs_allowed(session, agent_id)
    ]
    if hosted_agent_limits(engine).knowledge_is_ours and await _has_knowledge(session):
        ours.append(knowledge_definition(engine, engine_agent_ref))
    wanted_names = {d.name for d in (*ours, *clients)}
    # A client action we registered that is no longer live on the agent: switched off,
    # deleted, its connection removed, or the master switch turned off. Or one of ours under a
    # name this module no longer uses, or one this account may not hold.
    stale = [
        action.action_id
        for action in held.values()
        if action.name in RETIRED_ACTION_NAMES
        or (action.name in _platform_names(engine) and action.name not in wanted_names)
        or (is_client_action(engine, action.url) and action.name not in wanted_names)
    ]
    removed = len(stale)
    changed: list[ActionDefinition] = []
    off: list[str] = []
    for wanted in (*ours, *clients):
        current = held.get(wanted.name)
        if current is None:
            changed.append(wanted)
            created += 1
        elif (
            rekeyed
            or not current.matches(wanted)
            or (current.secret is not None and current.secret != secret)
        ):
            changed.append(wanted)
            repaired += 1
        elif not current.enabled:
            off.append(current.action_id)
            reenabled += 1
    if isinstance(actions, WritesActionsTogether):
        if stale or changed:
            await actions.apply(engine_agent_ref, remove=stale, write=changed, secret=secret)
    else:
        for action_id in stale:
            await actions.delete(engine_agent_ref, action_id)
        for wanted in changed:
            current = held.get(wanted.name)
            if current is None:
                made = await actions.create(engine_agent_ref, wanted, secret=secret)
                await actions.update(engine_agent_ref, made.action_id, enabled=True)
            else:
                await actions.update(
                    engine_agent_ref,
                    current.action_id,
                    definition=wanted,
                    secret=secret,
                    enabled=True,
                )
    for action_id in off:
        await actions.update(engine_agent_ref, action_id, enabled=True)
    result = ActionsReconciliation(
        outcome="converged",
        created=created,
        repaired=0 if rekeyed else repaired,
        reenabled=reenabled,
        rekeyed=rekeyed,
        removed=removed,
    )
    log.info(
        "engine_actions_converged",
        extra={
            "engine": engine,
            "actions_created": created,
            "actions_repaired": repaired,
            "actions_reenabled": reenabled,
            "actions_removed": removed,
            "client_actions": len(clients),
            "rekeyed": rekeyed,
        },
    )
    return result


async def retire_agent_actions(
    *, engine: str, engine_agent_ref: str | None, client: InCallClient | None = None
) -> int:
    """Remove our actions from a vendor agent that is no longer published. Returns how many.

    Only OUR names are removed: an action somebody added in the vendor console is not ours
    to delete. The sealed secret stays on the route row, so a later publish reuses it.
    """
    if engine not in ACTION_ENGINES or not engine_agent_ref:
        return 0
    actions = client or _client_for(engine)
    ours = _platform_names(engine) | RETIRED_ACTION_NAMES
    going = [
        action.action_id
        for action in await actions.list_actions(engine_agent_ref)
        if action.name in ours or is_client_action(engine, action.url)
    ]
    if isinstance(actions, WritesActionsTogether):
        if going:
            await actions.apply(engine_agent_ref, remove=going, write=(), secret="")
    else:
        for action_id in going:
            await actions.delete(engine_agent_ref, action_id)
    log.info("engine_actions_retired", extra={"engine": engine, "removed": len(going)})
    return len(going)


async def call_connected_on(
    *, engine: str, engine_agent_ref: str, client: InCallClient | None = None
) -> bool:
    """Does the platform report a call connected on this engine agent now? False on an engine
    with no such API, where our own call rows are the only answer."""
    if engine not in ACTION_ENGINES:
        return False
    return await (client or _client_for(engine)).has_live_call(engine_agent_ref)


#: The probe the drift check sends through the vendor's `test` endpoint: the call-back
#: cancel action, which every agent holds. A test has no conversation, so the platform sends
#: no call id (agent/custom-api.md:111-114) and the action finds no call and writes nothing:
#: a real call through every check the agent's own call passes costs one log line.
PROBE_TOOL: Final = CALLBACK_CANCEL


async def probe_agent_actions(
    *, engine: str, engine_agent_ref: str, client: InCallClient | None = None
) -> bool | None:
    """Can the vendor reach our endpoint with this agent's header? None when not applicable
    or the action is missing (the converge reports that); False is an alarm."""
    if engine not in ACTION_ENGINES:
        return None
    actions = client or _client_for(engine)
    name = ACTION_NAMES[PROBE_TOOL]
    target = next((a for a in await actions.list_actions(engine_agent_ref) if a.name == name), None)
    if target is None:
        return None
    result = await actions.test(engine_agent_ref, target.action_id, {})
    return result.ok and result.status == 200


ActionsDrift = Literal["in_sync", "repaired", "probe_failed", "unchecked"]


async def check_agent_actions(
    *, tenant_id: UUID, engine: str, engine_agent_ref: str, client: InCallClient | None = None
) -> ActionsDrift | None:
    """The drift sweep's leg for a live vendor agent's actions. None when not applicable.

    `repaired`: an action was missing, different, re-keyed or switched off at the vendor —
    a console edit, or a lost secret — and is ours again. `probe_failed`: the actions are in
    shape but a real call through the vendor did not reach us with this agent's header (a
    wrong `ENGINE_ACTIONS_BASE_URL`, a blocked route), so callers cannot use them.
    `unchecked`: the vendor or our settings could not be read; not evidence of drift.
    """
    if engine not in ACTION_ENGINES:
        return None
    try:
        async with tenant_session(tenant_id) as session:
            converged = await ensure_agent_actions(
                session,
                engine=engine,
                engine_agent_ref=engine_agent_ref,
                client=client,
            )
        reachable = await probe_agent_actions(
            engine=engine, engine_agent_ref=engine_agent_ref, client=client
        )
    except ProblemError as exc:
        log.info("engine_actions_check_skipped", extra={"engine": engine, "reason": exc.code})
        return "unchecked"
    if converged.changed_live_agent or converged.created:
        return "repaired"
    if reachable is False:
        return "probe_failed"
    return "in_sync"


__all__ = [
    "ACTIONS_PATH",
    "ACTION_ENGINES",
    "ACTION_NAMES",
    "AGENT_QUERY_PARAM",
    "CALLBACK",
    "CALLBACK_CANCEL",
    "CLIENT_DESCRIPTION_SUFFIX",
    "CLIENT_LEAF",
    "HANDOFF",
    "KNOWLEDGE",
    "KNOWLEDGE_ACTION_NAME",
    "OPT_OUT",
    "RETIRED_ACTION_NAMES",
    "ActionsDrift",
    "ActionsReconciliation",
    "action_secret_context",
    "call_connected_on",
    "check_agent_actions",
    "client_action_url",
    "client_actions_max",
    "client_definitions",
    "definitions",
    "ensure_agent_actions",
    "is_client_action",
    "knowledge_definition",
    "open_action_secret",
    "probe_agent_actions",
    "retire_agent_actions",
    "sync_client_actions_now",
    "too_many_client_actions",
]

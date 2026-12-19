"""Pip's fixes for the tests an agent failed (D-724's "Improve my agent", asked of Pip).

`agent_tests_fix` is the What it knows tab's "Improve my agent" / "Suggest a fix for this": its
executor is `test_conversations.request_improvement`. Script fixes are written as a Pip draft
on one of the agent's Inbound lines or campaigns and reviewed on that page; facts wait on the
What it knows tab (`agents/test_fixes`, D-1017). An agent with several lines or campaigns needs
one named (`holder_id`), so Pip asks the owner which.

WHY `confirm`. Writing the fixes spends the account's AI allowance, and the tier rule is
"reversible, reaches no caller, spends no money — all three" (`actions_test.
_REVIEWED_IMMEDIATE`). The card says what it costs before anyone is charged.

An agent has no script of its own (D-997, founder 16 Nov 2026): what a call says is written
on an Inbound line or a campaign, each with its own Pip writer on its own page. So the
conversational script writer that once lived here (`agent_script_suggest`, D-820) is retired
rather than re-pointed: its suggestion was kept on the agent's Script tab, which no longer
exists, so a suggestion it wrote could never be kept (CAMPAIGN-WORKER-PLAN Phase 4).

`script_draft` is that page's Generate, asked from chat: it calls the same
`request_proposal` the campaign and Inbound line routes call, with the owner's words as the
draft's instruction, so the draft waits on that page for review exactly as one the page
asked for. Without it Pip could only read a script and send the owner elsewhere, and once
printed the CURRENT script back as if it were the changes asked for (20 Nov 2026).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any, Final, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents import test_conversations, test_fixes
from apps.api.agents.mistake_fixes import Holder
from apps.api.agents.owner_plan import owner_plan
from apps.api.agents.owner_plan_text import laid_out, owner_sections
from apps.api.billing.ai_quota import require_ai_assist
from apps.api.campaigns import workspace as campaign_workspace
from apps.api.copilot import id_kinds, run_control
from apps.api.copilot.actions import (
    PROPOSES_ONLY,
    ActionTool,
    Executed,
    OnScreen,
    Plan,
    ToolActor,
    WriteRefusedError,
    action_schema,
    agent_name,
    may_act,
    parse_args,
)
from apps.api.copilot.identity import ASSISTANT_NAME
from apps.api.copilot.quotes import fold, quoted_in
from apps.api.copilot.sanitize import strip_invisible
from apps.api.core.rbac import Permission
from apps.api.inbound import lines as inbound_lines
from apps.workers.campaign_script_ask import INSTRUCTION_MAX, TONES, Tone

# --- fixes for the tests an agent failed (D-724's "Improve my agent", asked of Pip) -------


class _TestsFixArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: UUID
    test_keys: Annotated[list[Annotated[str, Field(max_length=100)]], Field(max_length=30)] | None
    #: The Inbound line or campaign the script fixes are drafted on; null for the agent's
    #: only one.
    holder_id: UUID | None = None
    #: Not in the schema: signed in by the planner beside `holder_id`.
    holder_kind: Literal["inbound_line", "campaign"] | None = None
    #: Not in the schema: the planner resolves the run and signs it into the canonical
    #: arguments, so a re-plan at approval reads the same run rather than a newer one.
    run_id: UUID | None = None


def _where(holder: test_fixes.FixHolder) -> str:
    kind = "the Inbound line" if holder.kind == "inbound_line" else "the campaign"
    return f"{kind} “{strip_invisible(holder.name)}”"


async def _holder(
    session: AsyncSession,
    agent_id: UUID,
    holder_id: UUID | None,
    on_screen: OnScreen | None,
) -> test_fixes.FixHolder | None:
    """Where the script fixes go: the named line or campaign, the one on screen, or the
    agent's only one. With several and none of those, the person is asked which, by name."""
    holders = await test_fixes.fix_holders(session, agent_id)
    if holder_id is not None:
        found = next((h for h in holders if h.id == holder_id), None)
        if found is None:
            raise WriteRefusedError(
                "`holder_id` is not one of this agent's Inbound lines or campaigns with a "
                "script; use an id from SCREEN STATE's fix_holders",
                plain="That Inbound line or campaign does not use this agent.",
            )
        return found
    if on_screen is not None:
        here = next((h for h in holders if h.id == on_screen.id), None)
        if here is not None:
            return here
    if len(holders) > 1:
        names = "; ".join(f"{_where(h)} (id {h.id})" for h in holders)
        raise WriteRefusedError(
            "this agent works on several Inbound lines or campaigns, so ask the person which "
            f"one the script fixes go to, then call again with its `holder_id`: {names}",
            plain="Which Inbound line or campaign should the script fixes go to?",
        )
    return holders[0] if holders else None


async def _plan_tests_fix(session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]) -> Plan:
    """READ ONLY. The run, the failures to fix, then the allowance."""
    parsed = parse_args(_TestsFixArgs, args)
    name = await agent_name(session, parsed.agent_id)
    run = (
        await test_conversations.get_run(session, parsed.agent_id, parsed.run_id)
        if parsed.run_id is not None
        else await test_conversations.latest_run(session, parsed.agent_id)
    )
    if run is None or run.status != "done":
        raise WriteRefusedError(
            "this agent has no finished test run, so offer to run its tests first",
            plain="This agent has no finished test run yet.",
        )
    failures = test_conversations.failing(run)
    keys = sorted({strip_invisible(k.strip()) for k in parsed.test_keys or [] if k.strip()})
    if keys:
        known = {str(r.get("key")) for r in failures}
        if not set(keys) <= known:
            raise WriteRefusedError(
                "a `test_keys` entry is not a failed test of the latest run; use the keys "
                "listed in SCREEN STATE, or null for every failed test",
                plain="That is not a failed test of the latest run.",
            )
        failures = [r for r in failures if str(r.get("key")) in set(keys)]
    if not failures:
        raise WriteRefusedError(
            "every test in the latest run passed, so there is nothing to fix",
            plain="Every test in the latest run passed. Nothing to fix.",
        )
    # Rules the platform owns, settings and tests marked wrong are never the script's to fix
    # (D-823): the person is told who can fix them instead.
    failures = [r for r in failures if r in test_conversations.needs_improving(run)]
    if not failures:
        raise WriteRefusedError(
            "none of these failed tests is the script's or the facts' to fix: each result in "
            "the What it knows tab says who can (a setting to change, or our side, which we are "
            "fixing), so tell the person that instead",
            plain="None of these is the script's to fix. The What it knows tab says who can.",
        )
    if run.improving:
        raise WriteRefusedError(
            "fixes for this run are already being worked out, so tell the person they will "
            "appear in the agent's What it knows tab",
            plain="Fixes for this run are already being written.",
        )
    holder = await _holder(session, parsed.agent_id, parsed.holder_id, actor.on_screen)
    await require_ai_assist(session, tenant_id=actor.tenant_id)
    titles = [strip_invisible(str(r.get("title") or "")) for r in failures]
    count = "1 failed test" if len(failures) == 1 else f"{len(failures)} failed tests"
    return Plan(
        object_id=str(parsed.agent_id),
        title="Suggest fixes for failed tests",
        summary=(
            f"{ASSISTANT_NAME} works out fixes for {count} of {name}. "
            + (
                f"Script fixes become a draft on {_where(holder)}, for you to review there. "
                if holder is not None
                else "This agent has no Inbound line or campaign with a script, so only "
                "facts can be suggested. "
            )
            + "Facts wait in the agent's What it knows tab."
        ),
        current=None,
        proposed="; ".join(t for t in titles if t) or count,
        cost="Uses your account's AI help allowance.",
        reversal=(
            "Nothing reaches a caller until you keep the draft and put it live. Discard the "
            "draft or leave the facts unkept if you do not want them."
        ),
        args={
            "agent_id": str(parsed.agent_id),
            "test_keys": keys or None,
            "run_id": str(run.id),
            "holder_id": str(holder.id) if holder is not None else None,
            "holder_kind": holder.kind if holder is not None else None,
        },
    )


async def _execute_tests_fix(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """`test_conversations.request_improvement` — what the What it knows tab's button called —
    behind the allowance asked again at the door. It queues the job and answers at once
    (D-748)."""
    parsed = parse_args(_TestsFixArgs, args)
    assert parsed.run_id is not None  # the planner signs it in
    name = await agent_name(session, parsed.agent_id)
    await require_ai_assist(session, tenant_id=actor.tenant_id)
    await test_conversations.request_improvement(
        session,
        tenant_id=actor.tenant_id,
        agent_id=parsed.agent_id,
        run_id=parsed.run_id,
        keys=parsed.test_keys,
        holder=(
            Holder(parsed.holder_kind, parsed.holder_id)
            if parsed.holder_id is not None and parsed.holder_kind is not None
            else None
        ),
        requested_by=actor.user_id,
    )
    return Executed(
        applied=True,
        queued=True,
        detail=(
            "Working out the fixes now. In about two minutes script fixes are a draft on the "
            f"Inbound line or campaign, and facts are on {name}'s What it knows tab. Nothing "
            "changes until you keep them."
        ),
        audit_summary={
            "agent_id": str(parsed.agent_id),
            "run_id": str(parsed.run_id),
            "tests": len(parsed.test_keys) if parsed.test_keys else None,
        },
    )


AGENT_TESTS_FIX: Final = ActionTool(
    name="agent_tests_fix",
    tier="confirm",
    undo=None,
    # The What it knows tab's own write permission (`script_routes.ScriptWriter`).
    permission="org:manage",
    object_type="agent",
    audit_action="agent.tests_improvement",
    where="in the agent's What it knows tab, under Agents",
    schema=action_schema(
        "agent_tests_fix",
        "Suggest fixes for the tests an agent failed in its latest run. Script fixes become "
        "a draft on one of its Inbound lines or campaigns; facts wait on its What it knows tab."
        + PROPOSES_ONLY,
        {
            "agent_id": {"type": "string", "description": "From SCREEN STATE or `agents_list`."},
            "test_keys": {
                "anyOf": [{"type": "array", "items": {"type": "string"}}, {"type": "null"}],
                "description": "Failed test keys from SCREEN STATE; null for all.",
            },
            "holder_id": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "description": "Inbound line or campaign id for script fixes, from SCREEN "
                "STATE; null when the agent has one.",
            },
        },
    ),
    plan=_plan_tests_fix,
    execute=_execute_tests_fix,
)

#: Registration order is wire order: new actions APPEND.
SCRIPT_ACTIONS: Final[tuple[ActionTool, ...]] = (AGENT_TESTS_FIX,)


# --- a new draft of what an Inbound line or campaign says (the page's Generate) ----------

HolderKind = Literal["inbound_line", "campaign"]

#: The permission each page's Generate route declares: `POST /v1/campaigns/{id}/script/
#: proposal` is `leads:dispatch`, `POST /v1/inbound-lines/{id}/proposal` is `org:manage`.
#: The tool declares the campaign's and the planner asks the line's of a line.
_HOLDER_PERMISSION: Final[dict[str, Permission]] = {
    "campaign": "leads:dispatch",
    "inbound_line": "org:manage",
}

_HOLDER_SQL: Final = (
    "SELECT 'campaign' AS kind, id, name, agent_id FROM campaigns "
    "WHERE id = :hid AND archived_at IS NULL "
    "UNION ALL SELECT 'inbound_line', id, name, agent_id FROM inbound_lines "
    "WHERE id = :hid AND archived_at IS NULL"
)


class _DraftArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: UUID | None = None
    holder_id: UUID | None = None
    #: Its length is checked in the planner, so a long request is refused with what to do
    #: rather than parse_args' bare "wrong shape".
    instruction: str | None = None
    tone: Tone | None = None
    #: Not in the schema: signed in by the planner beside `holder_id`.
    holder_kind: HolderKind | None = None
    #: Not in the schema: the person's own message, signed in by the planner
    #: (`_with_owners_words`), so the approval's re-plan carries the same words.
    owner_words: str | None = None
    #: Not in the schema: the person's own message, signed in by the planner when the line or
    #: campaign has no main task, and saved as it on approval.
    main_task: str | None = None


class _DraftHolder(BaseModel):
    kind: HolderKind
    id: UUID
    name: str
    agent_id: UUID


def _holder_words(holder: _DraftHolder) -> str:
    kind = "the Inbound line" if holder.kind == "inbound_line" else "the campaign"
    return f"{kind} “{strip_invisible(holder.name)}”"


def _page_of(holder: _DraftHolder) -> str:
    return "Inbound" if holder.kind == "inbound_line" else "Campaigns"


#: Every line and campaign that speaks for an agent and can take a draft: any status but
#: archived, because `request_proposal` refuses only an archived one. Not `agents/jobs.
#: agent_jobs`, which lists only campaigns that can still run: a cancelled campaign is not a
#: job, but its script can still be rewritten (founder, 24 Nov 2026).
_AGENT_HOLDERS_SQL: Final = (
    "SELECT kind, id, name, status FROM ("
    "SELECT 'inbound_line' AS kind, id, name, "
    "CASE WHEN published_at IS NULL THEN 'draft' ELSE 'live' END AS status, created_at "
    "FROM inbound_lines WHERE agent_id = :aid AND archived_at IS NULL "
    "UNION ALL SELECT 'campaign', id, name, status, created_at FROM campaigns "
    "WHERE agent_id = :aid AND archived_at IS NULL) AS h "
    "ORDER BY kind DESC, created_at DESC, id LIMIT :limit"
)
_MAX_HOLDERS_LISTED: Final = 25


def _not_a_holder(argument: str, found: id_kinds.Found | None) -> WriteRefusedError:
    """The refusal for an id that is neither a usable line or campaign nor an agent."""
    if found is None:
        return WriteRefusedError(
            f"`{argument}` names nothing in this account. Do not reuse it: take the Inbound "
            "line's or campaign's id from SCREEN STATE or `campaigns_list` as `holder_id`, "
            "or the agent's from `agents_list` as `agent_id`, and call again",
            plain=id_kinds.WRONG_ITEM_PLAIN,
        )
    if found.kind.key in ("campaign", "inbound_line") and found.archived:
        return WriteRefusedError(
            f"`{argument}` is {id_kinds.describe(found)}; an archived one cannot be changed, "
            "so tell the person to restore it first",
            plain=f"That {found.kind.noun} is archived. Restore it first.",
        )
    return WriteRefusedError(
        f"`{argument}` is {id_kinds.describe(found)}, not an agent, Inbound line or "
        "campaign. Pass the Inbound line's or campaign's id as `holder_id`, or the agent's "
        "as `agent_id`, and call again",
        plain=id_kinds.WRONG_ITEM_PLAIN,
    )


async def _holder_row(session: AsyncSession, holder_id: UUID) -> _DraftHolder | None:
    row = (await session.execute(text(_HOLDER_SQL), {"hid": holder_id})).first()
    if row is None:
        return None
    return _DraftHolder(kind=row.kind, id=row.id, name=str(row.name), agent_id=row.agent_id)


async def _agents_holder(session: AsyncSession, agent_id: UUID) -> _DraftHolder:
    """The agent's only line or campaign; with several, the person is asked which, by name."""
    rows = (
        await session.execute(
            text(_AGENT_HOLDERS_SQL), {"aid": agent_id, "limit": _MAX_HOLDERS_LISTED}
        )
    ).all()
    name = await agent_name(session, agent_id)
    if not rows:
        raise WriteRefusedError(
            f"the agent you passed, “{name}”, has no Inbound line or campaign, and what a "
            "call says is written on one. If the person means another agent's, look it up and "
            f"call again with its `holder_id`; if they mean “{name}”, tell them to give it one "
            "on Inbound or Campaigns first",
            plain=f"“{name}” has no Inbound line or campaign yet.",
        )
    if len(rows) > 1:
        names = "; ".join(
            f"{'Inbound line' if r.kind == 'inbound_line' else 'campaign'} "
            f"“{strip_invisible(str(r.name))}” ({r.status}, id {r.id})"
            for r in rows
        )
        raise WriteRefusedError(
            f"“{name}” works on several Inbound lines and campaigns, each with its own "
            "script; if the person's words already name one of these, call again with its "
            "`holder_id`, otherwise ask the person which one to rewrite, then call again "
            f"with its `holder_id`: {names}",
            plain="Which Inbound line or campaign should be rewritten?",
        )
    only = rows[0]
    return _DraftHolder(kind=only.kind, id=only.id, name=str(only.name), agent_id=agent_id)


async def _holder_on_screen(
    session: AsyncSession, actor: ToolActor, parsed: _DraftArgs
) -> tuple[_DraftHolder, _DraftHolder | None] | None:
    """The line or campaign on the page the person is looking at, unless their words name
    another; None when they are on no such page. Second, one the call named and they did not.

    Decided here because the model cannot be trusted to: an id it picked could replace the
    page's own without a word to the person. A name counts only when the call points at it
    too, so a line called "Calls" is not named by every request about calls."""
    if actor.staged or actor.on_screen is None:
        return None
    here = await _holder_row(session, actor.on_screen.id)
    if here is None:
        return None
    request = _their_request(actor.said, parsed.instruction)
    words = [said for said in (request, *actor.said[-1:]) if said]

    async def agent_named(agent_id: UUID) -> bool:
        return agent_id != here.agent_id and quoted_in(await agent_name(session, agent_id), words)

    passed_over: _DraftHolder | None = None
    for asked in (parsed.holder_id, parsed.agent_id):
        if asked is None or asked == here.agent_id:
            continue
        other = await _holder_row(session, asked)
        if other is not None:
            if other.id == here.id:
                return here, None
            if quoted_in(other.name, words) or await agent_named(other.agent_id):
                return other, None
            passed_over = passed_over or other
            continue
        found = await id_kinds.identify(session, asked)
        if found is not None and found.kind.key == "agent" and await agent_named(asked):
            return await _agents_holder(session, asked), None
    return here, passed_over


async def _draft_holder(session: AsyncSession, parsed: _DraftArgs) -> _DraftHolder:
    """The named line or campaign (RLS scopes every read to this account), or the agent's
    only one; with several and none named, the person is asked which, by name.

    An id in the other slot is used where it belongs rather than refused: a campaign's id
    passed as `agent_id` was refused as "Agent not found" and the run gave up (founder,
    24 Nov 2026), on a request whose campaign was never in doubt."""
    if parsed.holder_id is not None:
        holder = await _holder_row(session, parsed.holder_id)
        if holder is not None:
            # The line or campaign names its own agent, and the script belongs to it, so an
            # `agent_id` beside it is ignored rather than checked.
            return holder
        found = await id_kinds.identify(session, parsed.holder_id)
        if found is None or found.kind.key != "agent":
            raise _not_a_holder("holder_id", found)
        return await _agents_holder(session, parsed.holder_id)
    if parsed.agent_id is None:
        raise WriteRefusedError(
            "name the Inbound line or campaign (`holder_id`) or the agent (`agent_id`) whose "
            "script the person wants rewritten",
            plain="Which Inbound line or campaign should be rewritten?",
        )
    found = await id_kinds.identify(session, parsed.agent_id)
    if found is not None and found.kind.key == "agent":
        return await _agents_holder(session, parsed.agent_id)
    holder = await _holder_row(session, parsed.agent_id)
    if holder is not None:
        return holder
    raise _not_a_holder("agent_id", found)


async def _draft_state(session: AsyncSession, holder: _DraftHolder) -> tuple[str, str | None]:
    """The holder's main task and the status of Pip's draft on it (None: no draft)."""
    if holder.kind == "campaign":
        space = await campaign_workspace.read_workspace(session, holder.id)
        return space.main_task, None if space.proposal is None else space.proposal.status
    line = await inbound_lines.read_line(session, holder.id)
    return line.main_task, None if line.proposal is None else line.proposal.status


def _ask(parsed: _DraftArgs) -> dict[str, str]:
    """The request's `ask`, spelled as the page's route spells it."""
    ask: dict[str, str] = {}
    if parsed.tone:
        ask["tone"] = parsed.tone
    said = laid_out(strip_invisible(parsed.instruction or ""))
    if said:
        ask["instruction"] = said
    if parsed.owner_words:
        ask["owner_words"] = parsed.owner_words
    return ask


#: A message this short may be a go-ahead ("yes", "do it") to the message before it, which is
#: then still the request (`_is_go_ahead`).
_GO_AHEAD_MAX: Final = 80

#: From this share of its words, a text is taken to be made from another.
_MADE_FROM: Final = 0.5


def _share(made: str | None, source: str) -> float:
    """How much of `made` is words of `source`, 0 to 1. Needs no word list, and reads 0
    between two languages, where nothing is then concluded."""
    words = set(fold(made or "").split())
    return len(words & set(fold(source).split())) / len(words) if words else 0.0


def _is_go_ahead(said: tuple[str, ...], instruction: str | None) -> bool:
    """Whether the latest message only agrees to the one before it. A short message the
    instruction was made from ("Make the greeting shorter") is a request of its own, and the
    message before it is an older topic."""
    return (
        len(said) >= 2
        and len(said[-1]) <= _GO_AHEAD_MAX
        and _share(instruction, said[-1]) < _MADE_FROM
    )


def _from_the_latest(ask: dict[str, str], said: tuple[str, ...]) -> dict[str, str]:
    """`ask` without an older topic passed on as the new request: an instruction made from an
    earlier message, when their latest is a whole request about something else, is replaced by
    that latest message. A short latest message may refer back ("do what I said about the
    price"), so it is left to the model."""
    instruction = ask.get("instruction")
    if not instruction or not said or len(said[-1]) <= _GO_AHEAD_MAX:
        return ask
    latest = laid_out(strip_invisible(said[-1]))
    older = max((_share(instruction, message) for message in said[:-1]), default=0.0)
    if older < _MADE_FROM or _share(instruction, latest) >= _MADE_FROM:
        return ask
    return {**ask, "instruction": latest}


def _with_owners_steps(ask: dict[str, str], said: tuple[str, ...]) -> dict[str, str]:
    """`ask` with the person's own step list as its instruction, when they wrote one.

    The model passing a request on rewrites it: on 25 Nov 2026 a nine-step list with an
    outcome on each step reached the writer three times as a summary with no outcomes, once
    as "only include this introduction step", so the writer never saw the plan it is built to
    keep (`agents.owner_plan`). A list the person laid out is therefore taken from their own
    message, not from the model's wording of it. Only their latest message, or the one before
    a short go-ahead, counts: an older list must not override a later, different request.
    """
    if _laid_out_by_them(ask.get("instruction")):
        return ask
    recent = said[-1:]
    if _is_go_ahead(said, ask.get("instruction")):
        recent = said[-2:]
    for message in reversed(recent):
        kept = laid_out(strip_invisible(message))
        if len(kept) <= INSTRUCTION_MAX and _laid_out_by_them(kept):
            return {**ask, "instruction": kept}
    return ask


#: The longest message of the person's carried to the writer word for word; a longer one
#: reaches it only as Pip's wording of it.
OWNER_WORDS_MAX: Final = 2 * INSTRUCTION_MAX


def _with_owners_words(ask: dict[str, str], said: tuple[str, ...]) -> dict[str, str]:
    """`ask` with the person's own message as `owner_words`: their latest message, or the one
    before a short go-ahead, word for word beside the model's wording of it.

    Pip passes a request on in its own words, and those drop what the person named: on 29
    Nov 2026 "Keep every part of the main task: the install steps for Android and for
    iPhone, choosing the language, signing in, adding the first item, and recording the
    first entry" reached the writer without the language step, and the draft had none. So the
    writer reads both, theirs first (`script_context.ScriptContext.request`), and holds the
    plan to every part they named (`owner_words.named_items`). Nothing is added when the
    instruction already is their message (`_with_owners_steps`). Off a conversation (an
    approval's re-plan) the words already signed into the arguments stay."""
    recent = _their_request(said, ask.get("instruction"))
    if recent is None:
        return ask
    kept = laid_out(strip_invisible(recent)).strip()
    instruction = " ".join(ask.get("instruction", "").split())
    if not kept or len(kept) > OWNER_WORDS_MAX or " ".join(kept.split()) == instruction:
        return {k: v for k, v in ask.items() if k != "owner_words"}
    return {**ask, "owner_words": kept}


def _their_request(said: tuple[str, ...], instruction: str | None) -> str | None:
    """The person's message that asked for this draft: their latest, or the one before a
    short go-ahead ("yes, do it"); None off a conversation."""
    if not said:
        return None
    return said[-2] if _is_go_ahead(said, instruction) else said[-1]


def _as_main_task(parsed: _DraftArgs, ask: dict[str, str], said: tuple[str, ...]) -> str | None:
    """What the person said the calls are for, word for word, to save as the main task the
    line or campaign does not have; None when they have not said. Only a request that says
    what the calls should do has an instruction, so "write the script" alone never becomes a
    main task. Off a conversation the words already signed into the arguments stay.

    A short latest message may be a go-ahead or the answer itself, written in another language
    than the instruction; when nothing says which, both messages are kept, so what they said is
    never lost (the card shows it before they approve)."""
    if not said:
        return parsed.main_task
    instruction = ask.get("instruction")
    if instruction is None:
        return None
    words = _their_request(said, instruction) or ""
    if _is_go_ahead(said, instruction) and _share(instruction, said[-2]) < _MADE_FROM:
        words = f"{said[-2]}\n{said[-1]}"
    return laid_out(strip_invisible(words)).strip() or None


def _laid_out_by_them(text: str | None) -> bool:
    """Whether `text` lays the call out: a numbered list of named steps (`owner_plan`), or
    parts under headings (`owner_plan_text.owner_sections`)."""
    return bool(text) and (owner_plan(text) is not None or bool(owner_sections(text or "")))


async def _plan_draft(session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]) -> Plan:
    """READ ONLY. Where the draft goes, whether it may be asked for there, then the
    allowance."""
    parsed = parse_args(_DraftArgs, args)
    said = () if actor.staged else actor.said
    ask = _with_owners_steps(_from_the_latest(_ask(parsed), said), said)
    ask = _with_owners_words(ask, said)
    if len(ask.get("instruction", "")) > INSTRUCTION_MAX:
        raise WriteRefusedError(
            f"`instruction` holds at most {INSTRUCTION_MAX} characters. Put every change the "
            "person asked for into that many, in their words where you can, and call again; "
            "never drop a change they asked for",
            plain=f"That request is longer than {INSTRUCTION_MAX} characters.",
        )
    on_page = await _holder_on_screen(session, actor, parsed)
    holder, passed_over = on_page or (await _draft_holder(session, parsed), None)
    needs = _HOLDER_PERMISSION[holder.kind]
    if not await may_act(session, actor, needs):
        raise WriteRefusedError(
            f"this person's role may not ask for a new script on {_holder_words(holder)}, "
            "so tell them rather than trying it another way",
            plain="Your role cannot change this script.",
        )
    main_task, status = await _draft_state(session, holder)
    new_task = None
    if not main_task.strip():
        new_task = _as_main_task(parsed, ask, said)
        if new_task is None:
            raise WriteRefusedError(
                f"{_holder_words(holder)} has no main task yet, and the script is written from "
                "it. If their message says what its calls are for, call again with that as "
                "`instruction` and it is saved as the main task; otherwise ask them what its "
                "calls are for. Never send them to its page to type it",
                plain="What should its calls do? Say it here in your own words.",
            )
        longest = campaign_workspace.MAIN_TASK_MAX
        if len(new_task) > longest:
            raise WriteRefusedError(
                f"{_holder_words(holder)} has no main task yet, and their message is longer "
                f"than one may be ({longest} characters); ask them to say what its calls are "
                "for in fewer words",
                plain=f"Say what its calls are for in under {longest:,} characters.",
            )
        # The main task is their message, so the request beside it would only repeat it.
        ask.pop("owner_words", None)
        if fold(ask.get("instruction", "")) == fold(new_task):
            ask.pop("instruction", None)
    if status == "drafting":
        raise WriteRefusedError(
            f"{ASSISTANT_NAME} is already writing a draft on {_holder_words(holder)}; tell the "
            "person it will wait there for review, and that Stop on that page cancels it",
            plain="A draft is already being written there.",
        )
    await require_ai_assist(session, tenant_id=actor.tenant_id)
    where = _holder_words(holder)
    return Plan(
        object_id=str(holder.agent_id),
        title=(
            "Write a new script draft"
            if new_task is None
            else "Save the main task and write the script"
        ),
        summary=(
            (
                ""
                if new_task is None
                else f"Your words become the main task of {where}; you can edit it there. "
            )
            + f"{ASSISTANT_NAME} writes a new draft of what {where} says"
            + (" as you asked" if "instruction" in ask else "")
            + (f", in a {parsed.tone} tone" if parsed.tone else "")
            + f". It waits on its page under {_page_of(holder)} for you to review."
            + (" It replaces the draft waiting there now." if status == "ready" else "")
            + (
                ""
                if passed_over is None
                else f" If you meant {_holder_words(passed_over)}, say its name."
            )
        ),
        current=None,
        proposed=(
            new_task or ask.get("instruction") or "A fresh draft from its main task and sources"
        ),
        cost="Uses your account's AI help allowance.",
        reversal=(
            "Nothing reaches a caller until you keep the draft and put it live. Discard it "
            "on that page if you do not want it."
        ),
        args={
            "agent_id": str(holder.agent_id),
            "holder_id": str(holder.id),
            "holder_kind": holder.kind,
            "instruction": ask.get("instruction"),
            "tone": parsed.tone,
            "owner_words": ask.get("owner_words"),
            "main_task": new_task,
        },
    )


async def _execute_draft(
    session: AsyncSession, actor: ToolActor, args: Mapping[str, Any]
) -> Executed:
    """The page route's own `request_proposal`, behind the allowance asked again at the door.
    It queues the writer and answers at once; the draft lands on the holder's page. Their
    words are saved as the main task first, unless one was written there meanwhile."""
    parsed = parse_args(_DraftArgs, args)
    assert parsed.holder_id is not None and parsed.holder_kind is not None  # signed in
    holder = await _draft_holder(session, parsed)
    await require_ai_assist(session, tenant_id=actor.tenant_id)
    ask = _ask(parsed) or None
    new_task = parsed.main_task
    if new_task is not None and (await _draft_state(session, holder))[0].strip():
        new_task = None
    if new_task is not None and holder.kind == "campaign":
        await campaign_workspace.save_main_task(session, holder.id, new_task)
    elif new_task is not None:
        await inbound_lines.update_line(session, holder.id, main_task=new_task)
    if holder.kind == "campaign":
        proposal_id = (
            await campaign_workspace.request_proposal(
                session,
                tenant_id=actor.tenant_id,
                campaign_id=holder.id,
                requested_by=actor.user_id,
                ask=ask,
            )
        ).id
    else:
        proposal_id = (
            await inbound_lines.request_proposal(
                session,
                tenant_id=actor.tenant_id,
                line_id=holder.id,
                requested_by=actor.user_id,
                ask=ask,
            )
        ).id
    draft = run_control.StartedDraft(
        holder_kind=holder.kind, holder_id=holder.id, proposal_id=proposal_id
    )
    # Inside a live run (an immediate path) the run announces the draft and its Stop cancels
    # it; from `POST /v1/copilot/confirm` there is no run and the confirm's answer names it.
    run_control.note_draft_started(
        holder_kind=draft.holder_kind, holder_id=draft.holder_id, proposal_id=draft.proposal_id
    )
    # The typed instruction stays out of the audit row, as on the page: it is free text.
    asked: dict[str, Any] = {"tone": parsed.tone} if parsed.tone else {}
    if ask and "instruction" in ask:
        asked["instructed"] = True
    if new_task is not None:
        asked["main_task_saved"] = True
    return Executed(
        applied=True,
        queued=True,
        detail=(
            ("" if new_task is None else "Your words are saved as its main task. ")
            + f"Writing the new draft of {_holder_words(holder)} now. When it is ready it waits "
            f"on its page under {_page_of(holder)}, where you review it and keep or discard "
            "it. Nothing changes on calls until you keep it."
        ),
        # Recorded under the page's own action, so the holder's history reads the same
        # whichever way the draft was asked for.
        audit_action=(
            "campaign.script_requested"
            if holder.kind == "campaign"
            else "inbound_line.script_requested"
        ),
        audit_summary={
            "holder_kind": holder.kind,
            "holder_id": str(holder.id),
            "proposal_id": str(proposal_id),
            **asked,
        },
        draft=draft,
    )


SCRIPT_DRAFT: Final = ActionTool(
    name="script_draft",
    tier="confirm",
    undo=None,
    permission="leads:dispatch",
    object_type="agent",
    audit_action="campaign.script_requested",
    where="on the Inbound line's or campaign's own page, as a draft to review",
    schema=action_schema(
        "script_draft",
        "Rewrite what an Inbound line or campaign says: its script writer drafts it from the "
        "person's request, to review and keep on that page. The only way to change a script."
        + PROPOSES_ONLY,
        {
            "agent_id": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "description": "Only when no line or campaign is named or on screen.",
            },
            "holder_id": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "description": "Inbound line or campaign id (SCREEN STATE or "
                "`campaigns_list`); null: the one on screen.",
            },
            "instruction": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "description": f"Every change asked for, at most {INSTRUCTION_MAX} "
                "characters, or what its calls are for, in their words; null for neither.",
            },
            "tone": {
                "anyOf": [{"type": "string", "enum": list(TONES)}, {"type": "null"}],
                "description": "Only when asked for.",
            },
        },
    ),
    plan=_plan_draft,
    execute=_execute_draft,
)

#: Appended at the end of the registry (`write_tools.WRITE_TOOLS`), after every earlier tool.
SCRIPT_DRAFT_ACTIONS: Final[tuple[ActionTool, ...]] = (SCRIPT_DRAFT,)

__all__ = ["AGENT_TESTS_FIX", "SCRIPT_ACTIONS", "SCRIPT_DRAFT", "SCRIPT_DRAFT_ACTIONS"]

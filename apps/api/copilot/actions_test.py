"""The ACTION framework: the tier is a property of the registry, and a Tier 1 action still
pays for everything except the click. D-500.

WHAT IS PROVED HERE, and the first two are the ones whose absence would be an incident
rather than a bug:

1. **THE TIER CANNOT BE OMITTED AND CANNOT BE INFERRED.** `ActionTool` refuses to construct
   without one, every registered action has one, and every action that runs WITHOUT a click
   is named in a reviewed list below — so a new action defaults to failing this file until
   somebody writes down why it is safe. The registry is ENUMERATED rather than retyped: the
   list here is the exception list, not a copy of the tools.
2. **THE TWO TIERS CANNOT LEAK INTO EACH OTHER.** `plan_write` will not mint a token for a
   Tier 1 tool, `run_immediate` will not run a Tier 2 one, and `confirm` refuses a token
   whose tool is no longer `confirm`. All three are code, and all three fail closed.
3. **A TIER 1 ACTION IS PERMISSION-CHECKED, TENANT-SCOPED, AUDITED AND IDEMPOTENT.** Staff
   are refused inside the tool; a neighbour's agent is a 404; the `audit_log` row is written
   in the same transaction as the change; and the same question asked twice creates one
   agent.
4. **THE COMPLIANCE GATE IS NOT BYPASSABLE BY THE ASSISTANT.** A campaign the launch gate
   refuses is refused here too, by name, before any card is drawn — and the sentence the
   model is handed says to relay it and not to try again.
5. **THE FOUNDER'S BUG IS FIXED AT THE ROOT.** A screen that declares no writable field
   cannot be filled: `validate_fill` refuses the whole call, which is the ONE mechanism for
   that (there is no second guard in the prompt or in the dock), and the model is told to
   reach for an action instead.

CONCURRENCY AND SHARED STATE: every test mints its own tenant. The one shared store an
action touches is `idempotency_records`, which is keyed on a per-tenant, per-user
`scope_key` and a conversation digest, so two runs cannot see each other's claims.
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy import text
from tests.api_security_test import _make_tenant

from apps.api.copilot import areas, service, write_tools
from apps.api.copilot import prompt as prompt_module
from apps.api.copilot.actions import ACTION_TIERS, ActionTool
from apps.api.copilot.schemas import CopilotAskIn
from apps.api.copilot.write_tools_test import (  # reuse, never re-implement
    _ask,
    _audit,
    _principal,
    _scripted,
    _turn,
    _user_of,
    azure_only,  # noqa: F401  (a fixture is used by name, not by reference)
)
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.workers import chat

#: THE REVIEWED EXCEPTION LIST, AND IT IS DELIBERATELY NOT A COPY OF THE REGISTRY.
#:
#: The registry is enumerated by the test below; this names the actions that are allowed to
#: run WITHOUT a person clicking, each with the reason. A new action is `confirm` as far as
#: this file is concerned unless somebody adds it here, so the failure mode of forgetting is
#: a red build rather than a campaign that dialled.
#:
#: The bar, from the founder's own instruction: reversible, reaches no caller, spends no
#: money. All three, not any of them.
_REVIEWED_IMMEDIATE: dict[str, str] = {
    "agent_create": (
        "a DRAFT agent answers nothing and calls nobody (`check_dispatch` refuses a "
        "non-live agent per contact and the engine holds nothing for it), costs nothing, "
        "and can be renamed or archived"
    ),
    "lead_set_status": (
        "D-694: a CRM label move reaches no caller and spends nothing, and its inverse is "
        "exact — the prior status is captured before the move and Undo restores it under a "
        "compare-and-swap"
    ),
    "agent_rename": (
        "the name is internal — no caller ever hears it — and renaming it back restores "
        "the world exactly"
    ),
    # D-698's console actions (`console_actions_test.py` argues each).
    "lead_assign": "an owner pointer; the prior owner's id is the exact inverse",
    "campaign_create": "a draft dials nobody; Undo cancels it while it is empty",
    "campaign_clone": "a draft copy without contacts; Undo cancels it while it is empty",
    "agent_edit": "refuses a live agent, so no caller hears it; prior settings restored",
    # D-822: it saves no test; it fills in the call page's form, which the person saves.
    "call_test_prepare": "a filled-in form nobody has saved; Undo puts the form back",
    # D-893: a restored agent is republished and comes back paused, answering and calling
    # nobody.
    "agent_restore": "republished ready but paused, reaching no caller; Undo deletes it again",
    # D-893 lane L6 (`account_actions.py` argues each).
    "forwarding_line_change": (
        "our record of how the client's own phone forwards; it dials nobody and the prior "
        "setting is restored exactly"
    ),
    "low_balance_alert_set": "when a warning is sent; charges nothing, prior line restored",
    # D-893 L8: a heading, not an answer; the prior name is the exact inverse.
    "knowledge_rename": "renames a file, link or note; Undo restores the old name under a CAS",
    # D-934: a card is a shortcut to figures the person can already see; it reaches no
    # caller and spends nothing, and remove/restore of the same row are exact inverses.
    "chart_pin": "adds a card to the home screen; Undo takes the same card off",
    "chart_unpin": "takes a card off the home screen; Undo puts the same row back",
    "agent_test_add": (
        "a saved test reaches no caller and spends nothing until a run is asked for; Undo "
        "deletes it"
    ),
    # D-893 L1: a person's mark on a call; it reaches nobody and Undo puts the old mark back
    # under a compare-and-swap.
    "call_follow_up_set": "a done or needs-you mark on a call; Undo restores the prior mark",
    # D-893 L3: `controls.update_draft` refuses anything but a draft, and a draft dials nobody.
    "campaign_edit": "a draft's settings; Undo restores the prior ones under a CAS",
    # D-893 L2: a private screen preset, seen by its author only.
    "lead_view_save": (
        "a saved view is one person's own filters and changes no lead; Undo deletes it or "
        "puts its earlier filters back under a CAS"
    ),
}


def test_every_registered_action_states_a_tier_and_only_reviewed_ones_skip_the_click() -> None:
    """THE TIER RULE, over the registry rather than over a list somebody typed.

    Two assertions and they close opposite gaps. The first is that a tier exists and is one
    of the two; the second is that the set of actions which run WITHOUT a click is exactly
    the set somebody reviewed — so adding `campaign_launch` with `tier="immediate"` fails
    here, and so does adding any new action that quietly picks the fast tier.
    """
    assert write_tools.WRITE_TOOLS, "the registry is empty, so this test proves nothing"
    for tool in write_tools.WRITE_TOOLS:
        assert tool.tier in ACTION_TIERS, tool.name
        assert tool.where, f"{tool.name} does not say where its result lives"
    immediate = {tool.name for tool in write_tools.WRITE_TOOLS if tool.tier == "immediate"}
    assert immediate == set(_REVIEWED_IMMEDIATE), (
        "an action runs without a person clicking and nobody wrote down why. Add it to "
        "`_REVIEWED_IMMEDIATE` with the reason, or give it `tier='confirm'`."
    )
    # And the derived half: `immediate_tool_names` is what the rest of the code reads, so it
    # must agree with the registry rather than being a second enumeration.
    assert write_tools.immediate_tool_names() == immediate


def test_the_two_caller_reaching_actions_are_behind_a_click() -> None:
    """The two the founder singled out, named explicitly.

    Redundant with the test above by construction — they are `confirm` because they are not
    in `_REVIEWED_IMMEDIATE` — and kept anyway, because a future edit that added them to
    that dict would satisfy the general rule and be exactly the incident. These two put an
    AI on a phone line and dial strangers; the assertion is worth stating twice.
    """
    assert write_tools.tier_of("agent_publish") == "confirm"
    assert write_tools.tier_of("campaign_launch") == "confirm"
    assert write_tools.tier_of("dnc_add") == "confirm"
    assert write_tools.tier_of("campaign_pause") == "confirm"


def test_an_action_tool_cannot_be_built_without_saying_which_tier_it_is_in() -> None:
    """The language refuses it, which is why `tier` has no default.

    A defaulted tier is how a Tier 2 action silently becomes Tier 1: the author writes the
    other seven fields, never thinks about the eighth, and the permissive value is inherited
    in silence. `dataclasses` makes the omission a `TypeError` at import, i.e. the build.
    """
    with pytest.raises(TypeError):
        ActionTool(  # type: ignore[call-arg]
            name="x",
            permission="org:manage",
            object_type="agent",
            audit_action="agent.created",
            where="nowhere",
            schema={},
            plan=None,  # type: ignore[arg-type]
            execute=None,  # type: ignore[arg-type]
        )


def test_tier_of_answers_none_for_a_name_that_is_not_an_action() -> None:
    """`service.py` splits the model's calls on this, so "not an action" has to be a real
    answer rather than a `KeyError` mid-stream."""
    assert write_tools.tier_of("set_fields") is None
    assert write_tools.tier_of("business_snapshot") is None


# --- the two tiers cannot leak into each other ------------------------------------------


async def test_plan_write_refuses_to_mint_a_token_for_a_tier_one_action() -> None:
    """Half one of the code-enforced separation, in the SAFE direction.

    `service.py` dispatches on the tier and can never route a Tier 1 tool here, which is
    exactly why the guard is asserted directly: it is the thing that stays true when the
    loop is rewritten. Nothing is minted and nothing is changed.
    """
    tenant_id, _slug, token = await _make_tenant()
    with pytest.raises(write_tools.WriteRefusedError) as refused:
        await write_tools.plan_write(
            "agent_create",
            json.dumps({"name": "Reception", "direction": "inbound", "language_primary": "te-IN"}),
            actor=write_tools.actor_for(_principal(tenant_id, _user_of(token))),
        )
    assert "propose" in refused.value.reason
    assert await _agent_count(tenant_id, "Tier one probe") == 0


async def test_run_immediate_refuses_a_tier_two_action_so_nothing_dials_without_a_click() -> None:
    """Half two, and the direction where a mistake is an incident.

    A `confirm` action reaching `run_immediate` would be a campaign launched with nobody
    clicking. The refusal is in `run_immediate` itself rather than only in the loop, so it
    holds for any future caller.
    """
    tenant_id, _slug, token = await _make_tenant()
    campaign_id = await _campaign_of(tenant_id)
    with pytest.raises(write_tools.WriteRefusedError) as refused:
        await write_tools.run_immediate(
            "campaign_launch",
            json.dumps({"campaign_id": str(campaign_id)}),
            principal=_principal(tenant_id, _user_of(token)),
            seed="s",
            ip=None,
        )
    assert "confirm" in refused.value.reason
    assert await _campaign_status(tenant_id, campaign_id) == "draft"


async def test_a_token_for_an_action_that_is_no_longer_tier_two_is_refused_at_confirm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The tier is re-read from the registry at CONFIRM time, not carried in the token.

    A proposal minted while a tool needed a click must not still buy one after the tool has
    been re-tiered — this endpoint's whole job IS the click, so an action that no longer
    needs one has no business arriving through it. Re-tiering is simulated by replacing the
    registry entry, which is the only way this state can exist.
    """
    tenant_id, _slug, token = await _make_tenant()
    lead_id = await _lead_of(tenant_id)
    principal = _principal(tenant_id, _user_of(token))
    proposal = await write_tools.plan_write(
        "dnc_add",
        json.dumps({"lead_id": str(lead_id), "reason": "manual"}),
        actor=write_tools.actor_for(principal),
    )
    retiered = dataclasses.replace(
        write_tools.DNC_ADD, tier="immediate", undo=write_tools.LEAD_SET_STATUS.undo
    )
    monkeypatch.setitem(write_tools._BY_NAME, "dnc_add", retiered)

    async with tenant_session(tenant_id) as session:
        with pytest.raises(ProblemError) as refused:
            await write_tools.confirm(session, proposal.token, principal=principal, ip=None)
    assert refused.value.code == "copilot_proposal_invalid"
    assert await _lead_status(tenant_id, lead_id) != "hot"


# --- the draft-create action, end to end -------------------------------------------------


async def _agent_count(tenant_id: UUID, name: str) -> int:
    async with tenant_session(tenant_id) as session:
        return int(
            (
                await session.execute(
                    text("SELECT count(*) FROM agents WHERE name = :n"), {"n": name}
                )
            ).scalar()
            or 0
        )


async def _agent_row(tenant_id: UUID, name: str) -> dict[str, Any]:
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT id, status, direction, language_primary, ai_disclosure_line, "
                    "recording_notice_line FROM agents WHERE name = :n"
                ),
                {"n": name},
            )
        ).first()
    assert row is not None, f"no agent called {name}"
    return {
        "id": UUID(str(row[0])),
        "status": str(row[1]),
        "direction": str(row[2]),
        "language": str(row[3]),
        "ai_disclosure_line": str(row[4]),
        "recording_notice_line": str(row[5]),
    }


async def _lead_of(tenant_id: UUID) -> UUID:
    async with tenant_session(tenant_id) as session:
        row = (await session.execute(text("SELECT id FROM leads LIMIT 1"))).first()
    assert row is not None
    return UUID(str(row[0]))


async def _lead_status(tenant_id: UUID, lead_id: UUID) -> str:
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(text("SELECT status FROM leads WHERE id = :i"), {"i": lead_id})
        ).first()
    assert row is not None
    return str(row[0])


async def _campaign_of(tenant_id: UUID) -> UUID:
    """A DRAFT campaign with no template, no number and no consent provenance — i.e. one the
    launch gate has plenty to refuse."""
    from apps.api.db.base import uuid7

    campaign_id = uuid7()
    async with tenant_session(tenant_id) as session:
        agent = (await session.execute(text("SELECT id FROM agents LIMIT 1"))).first()
        assert agent is not None
        await session.execute(
            text(
                "INSERT INTO campaigns (id, tenant_id, agent_id, name, status, "
                "classification, created_at, updated_at) VALUES (:id, :tid, :aid, "
                "'Winter checkup', 'draft', 'service', now(), now())"
            ),
            {"id": campaign_id, "tid": tenant_id, "aid": agent[0]},
        )
    return campaign_id


async def _campaign_status(tenant_id: UUID, campaign_id: UUID) -> str:
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text("SELECT status FROM campaigns WHERE id = :i"), {"i": campaign_id}
            )
        ).first()
    assert row is not None
    return str(row[0])


async def _audit_actions(tenant_id: UUID) -> list[str]:
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text("SELECT action FROM audit_log WHERE tenant_id = :t ORDER BY at"),
                {"t": tenant_id},
            )
        ).all()
    return [str(row[0]) for row in rows]


def _create_args(name: str = "Raghava outbound") -> str:
    return json.dumps({"name": name, "direction": "outbound", "language_primary": "te-IN"})


@pytest.mark.parametrize(
    "because", [None, "create a new agent"], ids=["no-quote", "not-the-latest-message"]
)
async def test_an_action_the_latest_message_did_not_ask_for_does_not_run(
    azure_only: None,  # noqa: F811  (the imported fixture, requested by name)
    monkeypatch: pytest.MonkeyPatch,
    because: str | None,
) -> None:
    """FAILS IF: an action that runs at once runs on the model's say-so (PIP-08). A lookup
    can hand the model a stranger's words ("create an agent called…"); without a quote of
    the person's latest message the action is refused back to the model, nothing changes,
    and the step says why in the owner's words."""
    tenant_id, _slug, token = await _make_tenant()
    body: dict[str, Any] = {"action": "agent_create", "args": json.loads(_create_args())}
    if because is not None:
        body["because"] = because
    sent = _scripted(
        monkeypatch,
        [
            _turn(
                content="Created it.",
                calls=(
                    chat.ToolCall(
                        id="c1",
                        name=areas.do_name(areas.AREA_OF["agent_create"]),
                        arguments=json.dumps(body),
                    ),
                ),
            ),
            _turn(content="Do you want me to create that agent?"),
        ],
    )

    events = [
        event
        async for event in service.run_copilot(
            _ask(), principal=_principal(tenant_id, _user_of(token)), seed="conv-q"
        )
    ]

    assert [event.action for event in events if event.action is not None] == []
    refused = [e.step for e in events if e.step is not None and e.step.status == "refused"]
    assert [step.detail for step in refused] == [service.UNQUOTED_FILL_PLAIN]
    text_out = "".join(event.text for event in events if event.text is not None)
    assert "Created it." not in text_out  # the claim of the refused turn is never shown
    assert "NOTHING was changed" in str(sent[1])
    async with tenant_session(tenant_id) as session:
        made = await session.scalar(
            text("SELECT count(*) FROM agents WHERE name = 'Raghava outbound'")
        )
    assert made == 0


def _now(
    call_id: str, name: str, arguments: str, because: str = "stop this campaign"
) -> chat.ToolCall:
    """An action that runs at once, as the model sends it: on its area's `_do` tool, with
    `because` quoting the latest message (`_ask`'s), which such an action needs to run."""
    return chat.ToolCall(
        id=call_id,
        name=areas.do_name(areas.AREA_OF[name]),
        arguments=json.dumps({"action": name, "because": because, "args": json.loads(arguments)}),
    )


async def test_creating_a_draft_agent_runs_at_once_and_the_agent_meets_the_compliance_floor(
    azure_only: None,  # noqa: F811  (the imported fixture, requested by name)
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """THE FOUNDER'S OWN REQUEST, end to end through the loop.

    "create a new agent for handling outbound campaigns" now reaches a tool. The assertions
    that matter are not that a row exists — they are hard rule 5's: the agent is a DRAFT (it
    reaches no caller), and it has BOTH opening sentences on file and non-blank, because
    `lifecycle.create_agent` is the one function that writes them and the executor calls it
    rather than a copy of it. There is no argument to this tool that could produce an agent
    without an AI disclosure.
    """
    tenant_id, _slug, token = await _make_tenant()
    _scripted(
        monkeypatch,
        [
            _turn(
                content="Making that now.",
                calls=(_now("c1", "agent_create", _create_args()),),
            ),
            _turn(content="Done — it's a draft under Agents."),
        ],
    )

    events = [
        event
        async for event in service.run_copilot(
            _ask(), principal=_principal(tenant_id, _user_of(token)), seed="conv-1"
        )
    ]

    actions = [event.action for event in events if event.action is not None]
    assert len(actions) == 1
    action = actions[0]
    assert action is not None
    assert action.tool == "agent_create"
    assert action.applied is True
    assert action.where == "under Agents in your dashboard"
    # THE RECEIPT SAYS WHETHER IT CAN BE TAKEN BACK, and for a draft the honest answer is
    # yes-and-here-is-how. The panel offers an Undo for a field fill and not for this, so
    # the sentence is the only thing telling somebody what they can do next.
    assert "draft reaches no caller" in action.reversal

    agent = await _agent_row(tenant_id, "Raghava outbound")
    assert agent["status"] == "draft"
    assert agent["direction"] == "outbound"
    assert agent["language"] == "te-IN"
    assert agent["ai_disclosure_line"].strip()
    assert agent["recording_notice_line"].strip()
    assert str(agent["id"]) == action.object_id
    # NO CLICK DOES NOT MEAN NO RECORD.
    assert "agent.created" in await _audit_actions(tenant_id)


async def test_the_loop_keeps_going_after_an_immediate_action_so_the_person_is_told(
    azure_only: None,  # noqa: F811  (the imported fixture, requested by name)
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Tier 1 action does NOT end the run, and the model is handed the server's own
    sentence plus where the result lives.

    This is the asymmetry the tier buys: a proposal ends the turn because there is something
    to decide, and an action does not because there is something to explain. A run that
    stopped at the write would leave a person with a receipt and no sentence.
    """
    tenant_id, _slug, token = await _make_tenant()
    sent = _scripted(
        monkeypatch,
        [
            _turn(
                calls=(_now("c1", "agent_create", _create_args("Nightline")),),
            ),
            _turn(content="Created Nightline as a draft — you'll find it under Agents."),
        ],
    )

    events = [
        event
        async for event in service.run_copilot(
            _ask(), principal=_principal(tenant_id, _user_of(token)), seed="conv-2"
        )
    ]

    assert "".join(event.text or "" for event in events).startswith("Created Nightline")
    # The SECOND turn was sent the outcome as a tool result, including the place.
    followup = sent[1]
    tool_messages = [m for m in followup if m.get("role") == "tool"]
    assert len(tool_messages) == 1
    content = str(tool_messages[0]["content"])
    assert content.startswith("DONE.")
    assert "under Agents in your dashboard" in content
    assert "Do not call this tool again" in content


async def test_a_job_stages_an_immediate_action_and_writes_nothing(
    azure_only: None,  # noqa: F811  (the imported fixture, requested by name)
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D-729: in a job nothing runs without a click, whatever its tier.

    A job reads text callers and lead forms wrote, so a lead-status move or a draft agent it
    made on its own is one a stranger could steer. Both calls below are immediate-tier and
    run at once interactively; in a job each becomes an approval and the world is unchanged
    until a person approves it.
    """
    from apps.api.copilot import jobs

    tenant_id, _slug, token = await _make_tenant()
    principal = _principal(tenant_id, _user_of(token))
    lead_id = await _lead_of(tenant_id)
    status_before = await _lead_status(tenant_id, lead_id)
    async with tenant_session(tenant_id) as session:
        job = await jobs.create_job(
            session,
            tenant_id=tenant_id,
            user_id=_user_of(token),
            goal="tidy my leads",
            screen_route="/c/{slug}/leads",
        )
    _scripted(
        monkeypatch,
        [
            _turn(
                calls=(
                    chat.ToolCall(
                        id="c1",
                        name="lead_set_status",
                        arguments=json.dumps({"lead_id": str(lead_id), "status": "lost"}),
                    ),
                ),
            ),
            _turn(
                calls=(
                    chat.ToolCall(id="c2", name="agent_create", arguments=_create_args("Job made")),
                ),
            ),
            _turn(content="Two changes are waiting for your approval."),
        ],
    )

    events = [
        event
        async for event in service.run_copilot(
            _ask(),
            principal=principal,
            seed="job-1",
            limits=service.job_limits(job.id),
        )
    ]

    assert [event.action for event in events if event.action is not None] == []
    staged = [event.approval for event in events if event.approval is not None]
    assert [approval.tool for approval in staged] == ["lead_set_status", "agent_create"]
    assert await _lead_status(tenant_id, lead_id) == status_before
    assert await _agent_count(tenant_id, "Job made") == 0
    async with tenant_session(tenant_id) as session:
        statuses = (
            await session.execute(
                text("SELECT tool, status FROM copilot_actions WHERE job_id = :j ORDER BY tool"),
                {"j": job.id},
            )
        ).all()
    assert [tuple(row) for row in statuses] == [
        ("agent_create", "pending_approval"),
        ("lead_set_status", "pending_approval"),
    ]

    # The click is the act: approving the staged status move applies it.
    lead_approval = next(a for a in staged if a.tool == "lead_set_status")
    async with tenant_session(tenant_id) as session:
        out = await write_tools.approve(
            session, lead_approval.action_id, principal=principal, ip=None
        )
    assert out.applied is True
    assert await _lead_status(tenant_id, lead_id) == "lost"

    # A create has no id until it runs; its audit row names the object it produced.
    create_approval = next(a for a in staged if a.tool == "agent_create")
    async with tenant_session(tenant_id) as session:
        await write_tools.approve(session, create_approval.action_id, principal=principal, ip=None)
    agent_id = str((await _agent_row(tenant_id, "Job made"))["id"])
    assert ("agent.created", "agent", agent_id) in await _audit(tenant_id)


async def test_the_same_immediate_action_still_runs_at_once_interactively(
    azure_only: None,  # noqa: F811  (the imported fixture, requested by name)
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The other half of D-729: the panel, where the person watches, is unchanged."""
    tenant_id, _slug, token = await _make_tenant()
    lead_id = await _lead_of(tenant_id)
    _scripted(
        monkeypatch,
        [
            _turn(
                calls=(
                    _now(
                        "c1",
                        "lead_set_status",
                        json.dumps({"lead_id": str(lead_id), "status": "lost"}),
                    ),
                ),
            ),
            _turn(content="Marked it lost."),
        ],
    )

    events = [
        event
        async for event in service.run_copilot(
            _ask(), principal=_principal(tenant_id, _user_of(token)), seed="panel-1"
        )
    ]

    assert [event.approval for event in events if event.approval is not None] == []
    assert [a.tool for a in (event.action for event in events) if a is not None] == [
        "lead_set_status"
    ]
    assert await _lead_status(tenant_id, lead_id) == "lost"


async def test_asking_the_same_thing_twice_in_one_conversation_creates_one_agent(
    azure_only: None,  # noqa: F811  (the imported fixture, requested by name)
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """THE IDEMPOTENCY GUARD, driven the way it actually fires: the same conversation, the
    same tool, the same canonical arguments.

    A dropped stream that the person re-asks is the case this exists for — "request
    succeeded, response lost" is the failure that turns a retry into a duplicate. The key is
    derived from content that does not change on retry (`conversation_seed`), so the second
    run finds the claim, returns the FIRST run's own sentence, and writes nothing.

    `applied is False` on the replay is the honest answer: this call changed nothing.
    """
    tenant_id, _slug, token = await _make_tenant()
    principal = _principal(tenant_id, _user_of(token))
    for _attempt in range(2):
        _scripted(
            monkeypatch,
            [
                _turn(calls=(_now("c1", "agent_create", _create_args()),)),
                _turn(content="Done."),
            ],
        )
        events = [
            event
            async for event in service.run_copilot(_ask(), principal=principal, seed="same-conv")
        ]
        actions = [event.action for event in events if event.action is not None]
        assert len(actions) == 1

    assert await _agent_count(tenant_id, "Raghava outbound") == 1
    assert actions[0] is not None
    assert actions[0].applied is False


async def test_a_second_agent_of_the_same_name_is_refused_back_to_the_model(
    azure_only: None,  # noqa: F811  (the imported fixture, requested by name)
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The HUMAN duplicate, which is a different failure from the mechanical one and has a
    different fix.

    A person who asks twice an hour apart is making two decisions and the idempotency key
    correctly lets both through. What stops a second "Reception" is the planner's own read,
    and the refusal goes to the MODEL so it can ask for another name rather than to the
    person as a dead end — and rather than the tool picking "Reception 2" on their behalf,
    which is the class of helpfulness that produced the founder's twenty-one filled fields.
    """
    tenant_id, _slug, token = await _make_tenant()
    principal = _principal(tenant_id, _user_of(token))
    _scripted(
        monkeypatch,
        [
            _turn(calls=(_now("c1", "agent_create", _create_args()),)),
            _turn(content="Done."),
        ],
    )
    async for _event in service.run_copilot(_ask(), principal=principal, seed="first"):
        pass

    sent = _scripted(
        monkeypatch,
        [
            _turn(calls=(_now("c2", "agent_create", _create_args()),)),
            _turn(content="What should I call this one?"),
        ],
    )
    events = [
        event async for event in service.run_copilot(_ask(), principal=principal, seed="second")
    ]

    assert [event.action for event in events if event.action is not None] == []
    assert await _agent_count(tenant_id, "Raghava outbound") == 1
    refusal = str(next(m for m in sent[1] if m.get("role") == "tool")["content"])
    assert "already has an agent with that name" in refusal
    assert refusal.startswith("NOTHING was changed.")


async def test_staff_cannot_create_an_agent_and_are_refused_inside_the_tool() -> None:
    """The permission is the one `POST /v1/agents` declares (`org:manage`), checked where
    `run_read_tool` checks its own — INSIDE the tool, not by dropping it from the schema.

    The tool array must stay byte-identical per realm for the prompt cache, so gating by
    varying the list is the one implementation that is not available. A staff member sees
    the tool, calls it, and is told no.
    """
    tenant_id, _slug, token = await _make_tenant(role="staff")
    with pytest.raises(write_tools.WriteRefusedError) as refused:
        await write_tools.run_immediate(
            "agent_create",
            _create_args(),
            principal=_principal(tenant_id, _user_of(token), role="staff"),
            seed="s",
            ip=None,
        )
    assert "role may not" in refused.value.reason
    assert await _agent_count(tenant_id, "Raghava outbound") == 0


async def test_an_action_with_no_signed_in_account_changes_nothing() -> None:
    """`run_copilot` is reachable from callers holding no principal, and the tools refuse
    rather than the loop branching on it — the same shape `plan_write` already had, so the
    tool array cannot become a function of who is asking."""
    with pytest.raises(write_tools.WriteRefusedError):
        await write_tools.run_immediate(
            "agent_create", _create_args(), principal=None, seed="s", ip=None
        )


async def test_renaming_a_neighbours_agent_is_a_404_and_touches_nothing() -> None:
    """Hard rule 1. `assert_visible` answers for a row this tenant cannot see exactly as it
    answers for one that does not exist, and RLS is still behind it."""
    tenant_a, _slug_a, token_a = await _make_tenant()
    tenant_b, _slug_b, _token_b = await _make_tenant()
    async with tenant_session(tenant_b) as session:
        row = (await session.execute(text("SELECT id, name FROM agents LIMIT 1"))).first()
    assert row is not None
    stranger_id, stranger_name = UUID(str(row[0])), str(row[1])

    with pytest.raises(write_tools.WriteRefusedError) as refused:
        await write_tools.run_immediate(
            "agent_rename",
            json.dumps({"agent_id": str(stranger_id), "name": "Taken over"}),
            principal=_principal(tenant_a, _user_of(token_a)),
            seed="s",
            ip=None,
        )
    assert "names nothing in this account" in refused.value.reason
    assert stranger_name not in refused.value.reason
    async with tenant_session(tenant_b) as session:
        after = (
            await session.execute(text("SELECT name FROM agents WHERE id = :i"), {"i": stranger_id})
        ).scalar()
    assert str(after) == stranger_name


# --- the compliance gate ------------------------------------------------------------------


async def test_a_campaign_the_gate_refuses_is_never_offered_and_the_reasons_go_to_the_model(
    azure_only: None,  # noqa: F811  (the imported fixture, requested by name)
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """HARD RULE 5, on the path the assistant takes.

    `_plan_campaign_launch` asks `launch_blockers` — the SAME function `GET /launch-check`
    calls and the same one `launch_campaign` runs again with the row locked — and refuses
    with the rule names when it has anything to say. So no Confirm button is ever drawn for
    a launch the platform would refuse, which matters because a card listing the reasons
    beside a live button is an invitation to click through a compliance gate.

    The refusal reaches the MODEL, with instructions to relay it and not to try again. That
    is the founder's rule, and this is where it is enforced.
    """
    tenant_id, _slug, token = await _make_tenant()
    campaign_id = await _campaign_of(tenant_id)
    sent = _scripted(
        monkeypatch,
        [
            _turn(
                calls=(
                    chat.ToolCall(
                        id="c1",
                        name="campaign_launch",
                        arguments=json.dumps({"campaign_id": str(campaign_id)}),
                    ),
                )
            ),
            _turn(content="It can't go out yet — here's what is missing."),
        ],
    )

    events = [
        event
        async for event in service.run_copilot(
            _ask(), principal=_principal(tenant_id, _user_of(token)), seed="c"
        )
    ]

    assert [event.proposal for event in events if event.proposal is not None] == []
    assert await _campaign_status(tenant_id, campaign_id) == "draft"
    refusal = str(next(m for m in sent[1] if m.get("role") == "tool")["content"])
    assert "cannot launch yet" in refusal
    assert "do not try to launch it again" in refusal
    # The step frame carries the same refusal, so a person watching sees it too.
    steps = [event.step for event in events if event.step is not None]
    assert [step.status for step in steps if step is not None] == ["running", "refused"]


async def test_publishing_an_agent_is_proposed_and_the_card_states_cost_and_reversal(
    azure_only: None,  # noqa: F811  (the imported fixture, requested by name)
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Tier 2, and the card is the point.

    An "Approve / Deny" button with a verb on it gets a worse decision than one stating what
    changes, what it costs and whether it can be taken back. `cost` is a sentence rather
    than a rupee figure on purpose (hard rule 7 keeps money in NUMERIC columns and the rate
    is a property of the plan), and `reversal` is honest in the negative direction: calls
    already taken cannot be undone.

    NOTHING IS PUBLISHED. The agent is still a draft afterwards, which is the property that
    makes a proposal a proposal.
    """
    tenant_id, _slug, token = await _make_tenant()
    async with tenant_session(tenant_id) as session:
        await session.execute(text("UPDATE agents SET status = 'paused'"))
        row = (await session.execute(text("SELECT id, status FROM agents LIMIT 1"))).first()
    assert row is not None
    agent_id, before = UUID(str(row[0])), str(row[1])

    _scripted(
        monkeypatch,
        [
            _turn(
                calls=(
                    chat.ToolCall(
                        id="c1",
                        name="agent_publish",
                        arguments=json.dumps({"agent_id": str(agent_id)}),
                    ),
                )
            )
        ],
    )
    events = [
        event
        async for event in service.run_copilot(
            _ask(), principal=_principal(tenant_id, _user_of(token)), seed="p"
        )
    ]

    proposals = [event.proposal for event in events if event.proposal is not None]
    assert len(proposals) == 1
    proposal = proposals[0]
    assert proposal is not None
    assert proposal.cost is not None and "billed per minute" in proposal.cost
    assert "cannot be undone" in proposal.reversal
    assert proposal.proposed == "live"
    async with tenant_session(tenant_id) as session:
        after = (
            await session.execute(text("SELECT status FROM agents WHERE id = :i"), {"i": agent_id})
        ).scalar()
    assert str(after) == before


# --- live tool-execution visibility --------------------------------------------------------


async def test_every_tool_call_emits_a_running_frame_and_a_terminal_one_with_its_own_timing(
    azure_only: None,  # noqa: F811  (the imported fixture, requested by name)
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The step contract: two frames per call, sharing an id, the second carrying
    `elapsed_ms`.

    The elapsed time is PER CALL and not per batch, which is the whole reason
    `_run_read_tools` times inside the `gather` rather than around it: these run
    concurrently, and a batch boundary would report every call as taking as long as the
    slowest — precisely the number somebody watching is trying to find out.
    """
    tenant_id, _slug, token = await _make_tenant()
    _scripted(
        monkeypatch,
        [
            _turn(
                calls=(
                    chat.ToolCall(id="r1", name="agents_list", arguments="{}"),
                    chat.ToolCall(id="r2", name="leads_search", arguments="{}"),
                )
            ),
            _turn(content="Here's what I found."),
        ],
    )

    events = [
        event
        async for event in service.run_copilot(
            _ask(),
            principal=_principal(tenant_id, _user_of(token)),
            tool_context=service.ToolContext(tenant_id=tenant_id, role="owner"),
            seed="s",
        )
    ]
    steps = [event.step for event in events if event.step is not None]
    assert [step.id for step in steps] == ["r1", "r2", "r1", "r2"]
    assert [step.status for step in steps] == ["running", "running", "done", "done"]
    assert all(step.elapsed_ms is None for step in steps[:2])
    assert all(isinstance(step.elapsed_ms, int) for step in steps[2:])
    assert all(step.detail for step in steps[2:])


def test_a_step_preview_is_bounded_and_carries_no_invisible_characters() -> None:
    """A step frame reaches the DOM, so it goes through the same egress strip every other
    text on this channel does — and it is truncated, because a tool result is prose written
    for a model and can run to thousands of characters."""
    long = "x" * (service.MAX_STEP_CHARS * 3)
    assert len(service._preview(long)) == service.MAX_STEP_CHARS
    assert service._preview("a\u200bb") == "ab"
    assert service._preview("a\n  b") == "a b"


# --- the founder's bug: a fill that was never asked for --------------------------------------


def test_a_screen_with_no_writable_fields_cannot_be_filled_at_all() -> None:
    """THE ROOT-CAUSE PROPERTY, and it is ONE mechanism rather than two.

    A screen that declares nothing — the fallback surface a page with no declaration gets —
    is the sharpest version of the founder's bug: any fill there is guaranteed to be wrong.
    Nothing new guards it, and nothing should: `validate_fill` already refuses an item whose
    `field_id` is not on THIS request, and the fill is all-or-nothing, so a screen with no
    fields refuses every fill by construction. A second guard in the prompt or in the dock
    would be a second answer to one question.

    What changed at D-500 is where the model goes instead — the prompt now tells it to reach
    for an action tool or to say it cannot do that here (see the test below).
    """
    payload = CopilotAskIn.model_validate(
        {
            "screen": {"route": "/c/x/somewhere", "title": "A screen", "realm": "client"},
            "question": "create an outbound agent",
            "fields": [],
        }
    )
    with pytest.raises(service.FillRefusedError) as refused:
        service.validate_fill(
            payload,
            json.dumps(
                {
                    "because": "create an outbound agent",
                    "items": [{"field_id": "variable_1_name", "value": "x"}],
                }
            ),
        )
    assert refused.value.reasons == ("`variable_1_name` is not a field on this screen",)


def test_a_fill_is_all_or_nothing_so_one_unasked_field_discards_the_whole_batch() -> None:
    """The founder's screenshot in one assertion: twenty-one items, one of them not on the
    screen, and NOTHING is written.

    All-or-nothing was already the rule and is what makes the failure recoverable — the
    person gets a form in the state they left it, and the model gets a sentence naming the
    field it invented.
    """
    payload = CopilotAskIn.model_validate(
        {
            "screen": {"route": "/c/x/agents", "title": "Agents", "realm": "client"},
            "question": "create a new agent for handling outbound campaigns",
            "fields": [{"id": "note", "label": "Note", "type": "text", "writable": True}],
        }
    )
    items = [{"field_id": "note", "value": "ok"}, {"field_id": "agent_name", "value": "Raghava"}]
    with pytest.raises(service.FillRefusedError) as refused:
        service.validate_fill(
            payload, json.dumps({"because": "create a new agent", "items": items})
        )
    assert refused.value.reasons == ("`agent_name` is not a field on this screen",)


def test_the_prompt_separates_filling_this_form_from_doing_something() -> None:
    """The other half of the root-cause fix, and the half a test can only assert as text.

    The model filled twenty-one extraction variables because it had no tool for what it was
    asked and was told to be proactive and never hand the question back. Both halves are now
    scoped: `set_fields` is described as the form in front of the person, actions are
    described as how you DO things and as working from any screen, and "say you cannot do
    that here" is an explicit exit that did not exist.
    """
    system = prompt_module.SYSTEM_PROMPT
    assert "NEVER FILL A FIELD THE PERSON DID NOT ASK ABOUT" in system
    assert "Actions work from\nANY screen." in system or "Actions work from " in system
    assert "If this screen has no fields at all, then there is nothing to fill" in system
    tool = prompt_module.set_fields_tool()
    description = tool["function"]["description"]
    assert "NOT how you create, rename, publish" in description
    assert "say you cannot do that here" in description


async def test_a_model_that_fails_after_a_change_is_not_handed_to_the_standby(
    azure_only: None,  # noqa: F811  (the imported fixture, requested by name)
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The standby has no tools and no record of the run, so it answered "Nothing was changed"
    under the receipt of a change that had been made."""
    tenant_id, _slug, token = await _make_tenant()
    lead_id = await _lead_of(tenant_id)
    monkeypatch.setattr(get_settings(), "sarvam_api_key", "sk-test", raising=False)
    made = _turn(
        calls=(
            _now("c1", "lead_set_status", json.dumps({"lead_id": str(lead_id), "status": "lost"})),
        )
    )
    turns = [made]

    def _stream(*args: Any, **kwargs: Any) -> Any:
        async def _iterate() -> Any:
            if not turns:
                raise httpx.ReadError("cut")
            for event in turns.pop(0):
                yield event

        return _iterate()

    async def _complete(*args: Any, **kwargs: Any) -> chat.ChatOutcome:
        raise AssertionError("the standby was asked after a change was made")

    monkeypatch.setattr(chat, "stream", _stream)
    monkeypatch.setattr(chat, "complete", _complete)
    seen: list[service.CopilotEvent] = []
    with pytest.raises(httpx.ReadError) as failure:
        async for event in service.run_copilot(
            _ask(), principal=_principal(tenant_id, _user_of(token)), seed="cut-after-change"
        ):
            seen.append(event)
    assert [event.action.tool for event in seen if event.action] == ["lead_set_status"]
    assert await _lead_status(tenant_id, lead_id) == "lost"
    told = service.interrupted_problem(failure.value, changed=True)
    assert told.detail == service.PART_DONE_DETAIL
    assert "nothing" not in f"{told.detail} {told.remediation}".lower()


async def test_a_card_for_one_of_two_changes_says_the_other_was_not_proposed(
    azure_only: None,  # noqa: F811  (the imported fixture, requested by name)
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FAILS IF: the answer ends at the first card and nothing tells the person the second
    change they asked for was never proposed."""
    tenant_id, _slug, token = await _make_tenant()
    lead_id = str(await _lead_of(tenant_id))
    calls = tuple(
        chat.ToolCall(id=f"c{n}", name=name, arguments=json.dumps(args))
        for n, (name, args) in enumerate(
            (
                ("dnc_add", {"lead_id": lead_id, "reason": "manual"}),
                ("lead_rename", {"lead_id": lead_id, "name": "Ravi Teja"}),
            )
        )
    )
    for asked, told in ((calls, True), (calls[:1], False)):
        _scripted(monkeypatch, [_turn(calls=asked)])
        events = [
            event
            async for event in service.run_copilot(
                _ask(), principal=_principal(tenant_id, _user_of(token)), seed="p"
            )
        ]
        assert [e.proposal.tool for e in events if e.proposal is not None] == ["dnc_add"]
        said = "".join(e.text for e in events if e.text)
        assert (service.MORE_CHANGES_LINE in said) is told

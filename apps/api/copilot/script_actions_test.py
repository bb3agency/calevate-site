"""Pip's script actions, held to `docs/COPILOT-CONTRACT.md` §5: `agent_tests_fix`'s and
`script_draft`'s planner and confirm, and the neighbour's agent or campaign refused."""

from __future__ import annotations

import json
import uuid
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text
from tests.api_security_test import _make_tenant

from apps.api.agents import test_conversations
from apps.api.campaigns import script_draft
from apps.api.campaigns import workspace as campaign_workspace
from apps.api.copilot import run_control, script_actions, write_tools
from apps.api.copilot.actions import OnScreen, WriteRefusedError
from apps.api.copilot.schemas import CopilotDraftEvent, CopilotProposalEvent
from apps.api.copilot.write_tools_test import _audit, _confirm, _outbox_jobs, _principal, _user_of
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.workers.campaign_script_ask import INSTRUCTION_MAX


async def _agent_of(tenant_id: UUID) -> UUID:
    async with tenant_session(tenant_id) as session:
        row = (await session.execute(text("SELECT id FROM agents LIMIT 1"))).first()
    assert row is not None
    return UUID(str(row[0]))


@pytest.fixture(autouse=True)
def _allowance_open(monkeypatch: pytest.MonkeyPatch) -> None:
    """The allowance gate is `billing/ai_quota`'s own suite; here it answers "open"."""

    async def _open(*_: Any, **__: Any) -> None:
        return None

    monkeypatch.setattr(script_actions, "require_ai_assist", _open)


# --- agent_tests_fix: the Test section's "Improve my agent", asked of Pip ---------------


async def _failed_run(tenant_id: UUID, agent_id: UUID, *, verdicts: tuple[str, ...]) -> UUID:
    run_id = uuid.uuid4()
    results = [
        {"key": f"k{i}", "title": f"Test {i}", "verdict": verdict, "reason": "x"}
        for i, verdict in enumerate(verdicts, start=1)
    ]
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO agent_test_runs (id, tenant_id, agent_id, status, results, "
                "created_at, updated_at) VALUES (:id, :t, :a, 'done', CAST(:r AS jsonb), "
                "now(), now())"
            ),
            {"id": run_id, "t": tenant_id, "a": agent_id, "r": json.dumps(results)},
        )
    return run_id


async def _propose_fix(tenant_id: UUID, token: str, args: dict[str, Any]) -> CopilotProposalEvent:
    return await write_tools.plan_write(
        "agent_tests_fix",
        json.dumps(args),
        actor=write_tools.actor_for(_principal(tenant_id, _user_of(token))),
    )


async def test_fixes_are_planned_for_the_named_failures_of_the_latest_run() -> None:
    tenant_id, _slug, token = await _make_tenant()
    agent_id = await _agent_of(tenant_id)
    await _failed_run(tenant_id, agent_id, verdicts=("failed", "needs_fix", "passed"))
    proposal = await _propose_fix(
        tenant_id, token, {"agent_id": str(agent_id), "test_keys": ["k2"]}
    )
    assert proposal.tool == "agent_tests_fix"
    assert proposal.proposed == "Test 2"
    assert proposal.cost is not None and "AI help allowance" in proposal.cost


@pytest.mark.parametrize(
    ("verdicts", "keys", "reason"),
    [
        ((), None, "no finished test run"),
        (("passed",), None, "nothing to fix"),
        (("failed",), ["k9"], "not a failed test"),
        (("failed", "passed"), ["k2"], "not a failed test"),
    ],
)
async def test_the_fix_refusals_the_model_can_act_on(
    verdicts: tuple[str, ...], keys: list[str] | None, reason: str
) -> None:
    tenant_id, _slug, token = await _make_tenant()
    agent_id = await _agent_of(tenant_id)
    if verdicts:
        await _failed_run(tenant_id, agent_id, verdicts=verdicts)
    with pytest.raises(WriteRefusedError) as refused:
        await _propose_fix(tenant_id, token, {"agent_id": str(agent_id), "test_keys": keys})
    assert reason in refused.value.reason


async def test_confirming_fixes_queues_the_improver_once_and_audits() -> None:
    tenant_id, _slug, token = await _make_tenant()
    agent_id = await _agent_of(tenant_id)
    run_id = await _failed_run(tenant_id, agent_id, verdicts=("failed",))
    proposal = await _propose_fix(tenant_id, token, {"agent_id": str(agent_id), "test_keys": None})
    outcome = await _confirm(tenant_id, _user_of(token), proposal.token)
    assert outcome.applied and outcome.queued is True
    assert (await _outbox_jobs(tenant_id)).count(test_conversations.IMPROVE_JOB) == 1
    assert ("agent.tests_improvement", "agent", str(agent_id)) in await _audit(tenant_id)
    async with tenant_session(tenant_id) as session:
        assert (await test_conversations.get_run(session, agent_id, run_id)).improving
    with pytest.raises(WriteRefusedError) as again:
        await _propose_fix(tenant_id, token, {"agent_id": str(agent_id), "test_keys": None})
    assert "already being worked out" in again.value.reason


async def test_fixes_for_a_neighbours_agent_are_not_found() -> None:
    tenant_id, _slug, token = await _make_tenant()
    neighbour, _, _ = await _make_tenant()
    neighbour_agent = await _agent_of(neighbour)
    await _failed_run(neighbour, neighbour_agent, verdicts=("failed",))
    with pytest.raises(write_tools.WriteRefusedError) as missing:
        await _propose_fix(tenant_id, token, {"agent_id": str(neighbour_agent), "test_keys": None})
    assert "does not exist" in missing.value.reason


async def test_with_several_lines_pip_asks_which_one_gets_the_script_fixes() -> None:
    """FAILS IF Pip guesses where a script fix goes when the agent has several Inbound lines
    (D-1017), or the line it was told is not the one signed into the confirm."""
    from whyb_shared.call_script import CallScript

    from apps.api.inbound.lines import create_line

    tenant_id, _slug, token = await _make_tenant()
    agent_id = await _agent_of(tenant_id)
    lines = []
    async with tenant_session(tenant_id) as session:
        for name in ("Main line", "After hours"):
            lines.append(
                await create_line(
                    session,
                    tenant_id=tenant_id,
                    agent_id=agent_id,
                    name=name,
                    script=CallScript(schema_version=2, opening_line="Namaskaram"),
                    created_by=None,
                )
            )
    await _failed_run(tenant_id, agent_id, verdicts=("failed",))
    with pytest.raises(WriteRefusedError) as asked:
        await _propose_fix(tenant_id, token, {"agent_id": str(agent_id), "test_keys": None})
    assert "ask the person which" in asked.value.reason
    assert "After hours" in asked.value.reason and str(lines[1]) in asked.value.reason
    proposal = await _propose_fix(
        tenant_id,
        token,
        {"agent_id": str(agent_id), "test_keys": None, "holder_id": str(lines[1])},
    )
    assert "the Inbound line “After hours”" in proposal.summary
    outcome = await _confirm(tenant_id, _user_of(token), proposal.token)
    assert outcome.applied and outcome.queued is True


# --- script_draft: a page's Generate, asked from chat ---------------------------------------


async def _campaign_of(tenant_id: UUID, agent_id: UUID, *, main_task: str | None) -> UUID:
    campaign_id = uuid7()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO campaigns (id, tenant_id, agent_id, name, classification, "
                "main_task) VALUES (:id, :t, :a, 'Renewals', 'service', :m)"
            ),
            {"id": campaign_id, "t": tenant_id, "a": agent_id, "m": main_task},
        )
    return campaign_id


async def _propose_draft(
    tenant_id: UUID,
    token: str,
    args: dict[str, Any],
    *,
    role: str = "owner",
    said: tuple[str, ...] | None = None,
    on_screen: OnScreen | None = None,
) -> CopilotProposalEvent:
    return await write_tools.plan_write(
        "script_draft",
        json.dumps(args),
        actor=write_tools.actor_for(_principal(tenant_id, _user_of(token), role=role)),
        said=said,
        on_screen=on_screen,
    )


async def test_a_campaign_draft_is_asked_with_the_owners_words_and_waits_on_its_page() -> None:
    """FAILS IF: Pip in chat cannot ask a campaign's own writer for a draft, the owner's
    request does not reach it, or it is recorded under another action than the page's."""
    tenant_id, _slug, token = await _make_tenant()
    agent_id = await _agent_of(tenant_id)
    campaign_id = await _campaign_of(tenant_id, agent_id, main_task="Renew every policy.")
    asked = "Open with their name and drop the second question."
    proposal = await _propose_draft(
        tenant_id, token, {"holder_id": str(campaign_id), "instruction": asked}
    )
    assert proposal.tool == "script_draft"
    assert proposal.proposed == asked
    assert "the campaign “Renewals”" in proposal.summary
    assert "under Campaigns" in proposal.summary
    assert proposal.cost is not None and "AI help allowance" in proposal.cost

    outcome = await _confirm(tenant_id, _user_of(token), proposal.token)
    assert outcome.applied and outcome.queued is True
    assert "Nothing changes on calls until you keep it" in outcome.detail
    assert (await _outbox_jobs(tenant_id)).count(campaign_workspace.CAMPAIGN_SCRIPT_JOB) == 1
    async with tenant_session(tenant_id) as session:
        stored = (
            await session.execute(
                text("SELECT script_proposal FROM campaigns WHERE id = :c"), {"c": campaign_id}
            )
        ).scalar_one()
    assert stored["status"] == "drafting"
    assert stored["ask"] == {"instruction": asked}
    assert ("campaign.script_requested", "agent", str(agent_id)) in await _audit(tenant_id)
    # The confirm's answer names the draft, so the panel follows it under the card.
    assert outcome.draft == CopilotDraftEvent(
        holder_kind="campaign", holder_id=campaign_id, proposal_id=UUID(stored["id"])
    )

    with pytest.raises(WriteRefusedError) as again:
        await _propose_draft(tenant_id, token, {"holder_id": str(campaign_id)})
    assert "already writing a draft" in again.value.reason


async def test_an_agents_only_inbound_line_gets_the_draft_with_its_tone() -> None:
    from apps.api.inbound import lines

    tenant_id, _slug, token = await _make_tenant()
    agent_id = await _agent_of(tenant_id)
    async with tenant_session(tenant_id) as session:
        line_id = await lines.create_line(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            name="Front desk",
            main_task="Book visits.",
            created_by=None,
        )
    proposal = await _propose_draft(
        tenant_id,
        token,
        {"agent_id": str(agent_id), "tone": "warm", "instruction": "Shorter steps."},
    )
    assert "the Inbound line “Front desk”" in proposal.summary
    assert "under Inbound" in proposal.summary
    outcome = await _confirm(tenant_id, _user_of(token), proposal.token)
    assert outcome.applied and outcome.queued is True
    assert (await _outbox_jobs(tenant_id)).count(lines.LINE_SCRIPT_JOB) == 1
    async with tenant_session(tenant_id) as session:
        stored = (
            await session.execute(
                text("SELECT script_proposal FROM inbound_lines WHERE id = :l"), {"l": line_id}
            )
        ).scalar_one()
    assert stored["ask"] == {"tone": "warm", "instruction": "Shorter steps."}
    assert ("inbound_line.script_requested", "agent", str(agent_id)) in await _audit(tenant_id)
    assert outcome.draft == CopilotDraftEvent(
        holder_kind="inbound_line", holder_id=line_id, proposal_id=UUID(stored["id"])
    )


async def test_a_draft_queued_inside_a_live_run_is_announced_and_stop_cancels_it() -> None:
    """FAILS IF: a draft queued while a run is live is not noted on the run (no `event:
    draft`, nothing for Stop to cancel), or Stop's cancel does not reach the script writer's
    `cancel_draft` and the draft keeps writing."""
    tenant_id, _slug, token = await _make_tenant()
    agent_id = await _agent_of(tenant_id)
    campaign_id = await _campaign_of(tenant_id, agent_id, main_task="Renew every policy.")
    proposal = await _propose_draft(tenant_id, token, {"holder_id": str(campaign_id)})

    control = run_control.RunControl(owner="client:test", run_id=uuid.uuid4(), tenant_id=tenant_id)
    active = run_control.activate(control)
    try:
        outcome = await _confirm(tenant_id, _user_of(token), proposal.token)
    finally:
        run_control.deactivate(active)
    assert outcome.draft is not None
    assert control.take_unsent_drafts() == [
        run_control.StartedDraft("campaign", campaign_id, outcome.draft.proposal_id)
    ]

    assert run_control.draft_canceller() is script_draft.cancel_draft
    await control.cancel_drafts()
    async with tenant_session(tenant_id) as session:
        stored = (
            await session.execute(
                text("SELECT script_proposal FROM campaigns WHERE id = :c"), {"c": campaign_id}
            )
        ).scalar_one()
    assert stored is None


async def test_with_a_line_and_a_campaign_pip_asks_which_one_to_rewrite() -> None:
    """FAILS IF: Pip guesses which of an agent's scripts to rewrite."""
    from apps.api.inbound import lines

    tenant_id, _slug, token = await _make_tenant()
    agent_id = await _agent_of(tenant_id)
    campaign_id = await _campaign_of(tenant_id, agent_id, main_task="Renew every policy.")
    async with tenant_session(tenant_id) as session:
        line_id = await lines.create_line(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            name="Front desk",
            main_task="Book visits.",
            created_by=None,
        )
    with pytest.raises(WriteRefusedError) as asked:
        await _propose_draft(tenant_id, token, {"agent_id": str(agent_id)})
    assert "ask the person which one" in asked.value.reason
    assert str(line_id) in asked.value.reason and str(campaign_id) in asked.value.reason
    proposal = await _propose_draft(
        tenant_id, token, {"agent_id": str(agent_id), "holder_id": str(line_id)}
    )
    assert "the Inbound line “Front desk”" in proposal.summary


async def test_the_draft_refusals_the_model_can_act_on() -> None:
    tenant_id, _slug, token = await _make_tenant()
    agent_id = await _agent_of(tenant_id)
    with pytest.raises(WriteRefusedError) as none:
        await _propose_draft(tenant_id, token, {"agent_id": str(agent_id)})
    assert "no Inbound line or campaign" in none.value.reason

    bare = await _campaign_of(tenant_id, agent_id, main_task=None)
    with pytest.raises(WriteRefusedError) as no_task:
        await _propose_draft(tenant_id, token, {"holder_id": str(bare)})
    assert "no main task" in no_task.value.reason

    with pytest.raises(WriteRefusedError) as long:
        too_long = "x" * (INSTRUCTION_MAX + 1)
        await _propose_draft(tenant_id, token, {"holder_id": str(bare), "instruction": too_long})
    assert f"at most {INSTRUCTION_MAX} characters" in long.value.reason
    assert "never drop a change" in long.value.reason


async def test_staff_and_a_neighbours_campaign_get_no_draft() -> None:
    tenant_id, _slug, token = await _make_tenant()
    neighbour, _, _ = await _make_tenant()
    theirs = await _campaign_of(neighbour, await _agent_of(neighbour), main_task="Renew.")
    with pytest.raises(WriteRefusedError) as missing:
        await _propose_draft(tenant_id, token, {"holder_id": str(theirs)})
    assert "names nothing in this account" in missing.value.reason

    ours = await _campaign_of(tenant_id, await _agent_of(tenant_id), main_task="Renew.")
    with pytest.raises(WriteRefusedError) as refused:
        await _propose_draft(tenant_id, token, {"holder_id": str(ours)}, role="staff")
    assert "role may not" in refused.value.reason


async def test_an_approvals_re_plan_keeps_the_signed_words_and_invents_none() -> None:
    """FAILS IF: the Approvals inbox's re-plan of a staged draft reads the staged argument
    values as the person's messages, so a short instruction sent the writer the holder's
    kind ("campaign") as the owner's words, and a short request signed at staging was
    dropped."""
    from apps.api.copilot.actions import staged_approver

    tenant_id, _slug, token = await _make_tenant()
    agent_id = await _agent_of(tenant_id)
    campaign_id = await _campaign_of(tenant_id, agent_id, main_task="Renew every policy.")
    actor = write_tools.actor_for(_principal(tenant_id, _user_of(token)))
    assert actor is not None
    base = {
        "agent_id": str(agent_id),
        "holder_id": str(campaign_id),
        "holder_kind": "campaign",
        "instruction": "Make the opening warmer.",
        "tone": None,
    }
    for signed in (None, "Warmer opening, please."):
        staged = {**base, "owner_words": signed}
        async with tenant_session(tenant_id) as session:
            plan = await script_actions._plan_draft(session, staged_approver(actor, staged), staged)
        assert plan.args["owner_words"] == signed
        assert plan.args["instruction"] == base["instruction"]


# --- the line or campaign on screen (founder, 19 Dec 2026) -----------------------------------

ASKED = (
    "People call this number for help with the Rytu Khata app. Greet them, ask what they "
    "need, and help them install or use the app."
)
OLDER = "The users log in with a password instead of an OTP, so say that when they sign in."


async def _another_agent(tenant_id: UUID, name: str) -> UUID:
    """A second agent, a copy of the account's first, with no line or campaign."""
    agent_id = uuid7()
    async with tenant_session(tenant_id) as session:
        columns = (
            (
                await session.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_name = 'agents' AND table_schema = 'public' "
                        "AND is_generated = 'NEVER' "
                        "AND column_name NOT IN ('id', 'name', 'engine_agent_ref')"
                    )
                )
            )
            .scalars()
            .all()
        )
        kept = ", ".join(f'"{c}"' for c in columns)
        await session.execute(
            text(
                f"INSERT INTO agents (id, name, {kept}) "
                f"SELECT :id, :name, {kept} FROM agents LIMIT 1"
            ),
            {"id": agent_id, "name": name},
        )
    return agent_id


async def _line_of(
    tenant_id: UUID, agent_id: UUID, name: str, *, main_task: str | None = None
) -> UUID:
    from apps.api.inbound import lines

    async with tenant_session(tenant_id) as session:
        return await lines.create_line(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            name=name,
            main_task=main_task,
            created_by=None,
        )


async def _holder_state(tenant_id: UUID, table: str, holder_id: UUID) -> tuple[Any, Any, Any]:
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(f"SELECT main_task, script, script_proposal FROM {table} WHERE id = :h"),
                {"h": holder_id},
            )
        ).one()
    return row[0], row[1], row[2]


async def test_the_line_on_screen_takes_their_words_though_the_model_named_another_agent() -> None:
    """The production failure of 19 Dec 2026. FAILS IF: on a draft line with no main task, an
    agent with no line picked by the model replaces the line on screen, the owner is sent off
    to type the main task, an older topic is passed on as the request, or anything is saved
    or goes live before the approval."""
    tenant_id, _slug, token = await _make_tenant()
    varsha = await _agent_of(tenant_id)
    anjali = await _another_agent(tenant_id, "Anjali")
    line_id = await _line_of(tenant_id, varsha, "Calls to your number")
    await _campaign_of(tenant_id, varsha, main_task="Renew every policy.")

    proposal = await _propose_draft(
        tenant_id,
        token,
        {"agent_id": str(anjali), "instruction": OLDER},
        said=(OLDER, ASKED),
        on_screen=OnScreen("inbound_line", line_id),
    )
    assert "the Inbound line “Calls to your number”" in proposal.summary
    assert "you can edit it there" in proposal.summary
    assert proposal.proposed == ASKED
    assert await _holder_state(tenant_id, "inbound_lines", line_id) == (None, None, None)

    outcome = await _confirm(tenant_id, _user_of(token), proposal.token)
    assert outcome.applied and outcome.queued is True
    main_task, script, draft = await _holder_state(tenant_id, "inbound_lines", line_id)
    assert main_task == ASKED
    assert script is None and draft["status"] == "drafting"
    assert "password" not in json.dumps(draft)


async def test_a_campaign_on_screen_with_no_main_task_takes_their_words() -> None:
    tenant_id, _slug, token = await _make_tenant()
    campaign_id = await _campaign_of(tenant_id, await _agent_of(tenant_id), main_task=None)
    proposal = await _propose_draft(
        tenant_id,
        token,
        {"instruction": "Greet callers and help them install the app."},
        said=(ASKED, "yes, do it"),
        on_screen=OnScreen("campaign", campaign_id),
    )
    assert "the campaign “Renewals”" in proposal.summary
    assert proposal.proposed == ASKED
    await _confirm(tenant_id, _user_of(token), proposal.token)
    main_task, script, draft = await _holder_state(tenant_id, "campaigns", campaign_id)
    assert (main_task, script, draft["status"]) == (ASKED, None, "drafting")


async def test_a_main_task_written_before_the_approval_is_kept() -> None:
    tenant_id, _slug, token = await _make_tenant()
    campaign_id = await _campaign_of(tenant_id, await _agent_of(tenant_id), main_task=None)
    proposal = await _propose_draft(
        tenant_id,
        token,
        {"holder_id": str(campaign_id), "instruction": ASKED},
        said=(ASKED,),
    )
    async with tenant_session(tenant_id) as session:
        await campaign_workspace.save_main_task(session, campaign_id, "Their own words.")
    outcome = await _confirm(tenant_id, _user_of(token), proposal.token)
    assert "saved as its main task" not in outcome.detail
    assert (await _holder_state(tenant_id, "campaigns", campaign_id))[0] == "Their own words."


async def test_the_line_on_screen_wins_until_their_words_name_another() -> None:
    """FAILS IF: an id the person never named replaces the line on screen without a word, or
    a line, or an agent, they did name is ignored."""
    tenant_id, _slug, token = await _make_tenant()
    varsha = await _agent_of(tenant_id)
    anjali = await _another_agent(tenant_id, "Anjali")
    here = await _line_of(tenant_id, varsha, "Front desk", main_task="Book visits.")
    other = await _line_of(tenant_id, anjali, "Evening calls", main_task="Take messages.")
    page = OnScreen("inbound_line", here)

    async def summary(said: str, **args: Any) -> str:
        args = {"instruction": "Use a warmer greeting.", **args}
        return (await _propose_draft(tenant_id, token, args, said=(said,), on_screen=page)).summary

    unnamed = await summary("Use a warmer greeting.", holder_id=str(other))
    assert "what the Inbound line “Front desk” says" in unnamed
    assert "If you meant the Inbound line “Evening calls”, say its name." in unnamed
    assert "Front desk" in await summary("Use a warmer greeting.", agent_id=str(anjali))
    assert "Front desk" in await summary("Use a warmer greeting.", agent_id=str(varsha))
    # The id of the line on screen in the other slot is the line on screen.
    assert "Front desk" in await summary("Use a warmer greeting.", agent_id=str(here))

    by_name = await summary("Use a warmer greeting on evening calls.", holder_id=str(other))
    assert "what the Inbound line “Evening calls” says" in by_name
    by_agent = await summary("Give Anjali a warmer greeting.", agent_id=str(anjali))
    assert "what the Inbound line “Evening calls” says" in by_agent
    by_agents_line = await summary("Give Anjali a warmer greeting.", holder_id=str(other))
    assert "what the Inbound line “Evening calls” says" in by_agents_line


async def test_a_neighbours_line_on_screen_is_nobodys() -> None:
    tenant_id, _slug, token = await _make_tenant()
    neighbour, _, _ = await _make_tenant()
    theirs = await _line_of(neighbour, await _agent_of(neighbour), "Theirs")
    with pytest.raises(WriteRefusedError) as refused:
        await _propose_draft(
            tenant_id, token, {}, said=(ASKED,), on_screen=OnScreen("inbound_line", theirs)
        )
    assert "Theirs" not in refused.value.reason


async def test_the_refusals_name_the_agent_and_never_send_them_off_to_type() -> None:
    tenant_id, _slug, token = await _make_tenant()
    anjali = await _another_agent(tenant_id, "Anjali")
    with pytest.raises(WriteRefusedError) as none:
        await _propose_draft(tenant_id, token, {"agent_id": str(anjali)})
    assert none.value.plain == "“Anjali” has no Inbound line or campaign yet."

    campaign_id = await _campaign_of(tenant_id, await _agent_of(tenant_id), main_task=None)
    page = OnScreen("campaign", campaign_id)
    with pytest.raises(WriteRefusedError) as unsaid:
        await _propose_draft(tenant_id, token, {}, said=("Write the script.",), on_screen=page)
    assert "Say it here" in unsaid.value.plain
    with pytest.raises(WriteRefusedError) as long:
        await _propose_draft(
            tenant_id,
            token,
            {"instruction": "Help them install the app."},
            said=("Help them install the app. " * 200,),
            on_screen=page,
        )
    assert "4,000" in long.value.plain


async def test_test_fixes_go_to_the_line_on_screen() -> None:
    from whyb_shared.call_script import CallScript

    from apps.api.inbound.lines import create_line

    tenant_id, _slug, token = await _make_tenant()
    agent_id = await _agent_of(tenant_id)
    async with tenant_session(tenant_id) as session:
        ids = [
            await create_line(
                session,
                tenant_id=tenant_id,
                agent_id=agent_id,
                name=name,
                script=CallScript(schema_version=2, opening_line="Namaskaram"),
                created_by=None,
            )
            for name in ("Main line", "After hours")
        ]
    await _failed_run(tenant_id, agent_id, verdicts=("failed",))
    proposal = await write_tools.plan_write(
        "agent_tests_fix",
        json.dumps({"agent_id": str(agent_id), "test_keys": None}),
        actor=write_tools.actor_for(_principal(tenant_id, _user_of(token))),
        on_screen=OnScreen("inbound_line", ids[1]),
    )
    assert "the Inbound line “After hours”" in proposal.summary

"""D-893 (L4): Pip's agent set-up actions, each held to `docs/COPILOT-CONTRACT.md` §5 —
the planner's canonical arguments and refusals, the change through `run_immediate` or
`confirm` with its audit row, the Undo where there is one, the permission inside the tool,
and another tenant's agent answered 404.

Every test mints its own tenant; `_make_tenant`'s agent is live with a script.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import pytest
from calevate_shared.call_script import CALL_BACK, CallScript, ConversationStage, StageBranch
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.api_security_test import _make_tenant
from tests.conftest import accept_agreements, business_contact

from apps.api.agents import script_builder
from apps.api.copilot import write_tools
from apps.api.copilot.agent_reads import (
    AGENT_SETTINGS_READ,
    CURRENT_WORDING,
    PARTS,
    script_text,
)
from apps.api.copilot.tools import READ_TOOLS, ToolContext
from apps.api.copilot.write_tools_test import _audit, _confirm, _principal, _user_of
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session
from apps.api.main import app


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://api")


async def _run(tenant_id: UUID, token: str, name: str, args: dict[str, Any]) -> Any:
    return await write_tools.run_immediate(
        name,
        json.dumps(args),
        principal=_principal(tenant_id, _user_of(token)),
        seed=f"setup-{name}-{json.dumps(args, sort_keys=True)}",
        ip=None,
    )


async def _propose(
    tenant_id: UUID, token: str, name: str, args: dict[str, Any], *, role: str = "owner"
) -> Any:
    return await write_tools.plan_write(
        name,
        json.dumps(args),
        actor=write_tools.actor_for(_principal(tenant_id, _user_of(token), role=role)),
    )


async def _one(tenant_id: UUID, sql: str, **params: Any) -> Any:
    async with tenant_session(tenant_id) as session:
        return (await session.execute(text(sql), params)).first()


async def _agent(tenant_id: UUID) -> UUID:
    return UUID(str((await _one(tenant_id, "SELECT id FROM agents LIMIT 1"))[0]))


async def _status(tenant_id: UUID, agent_id: UUID) -> str:
    return str((await _one(tenant_id, "SELECT status FROM agents WHERE id = :a", a=agent_id))[0])


async def _set_status(tenant_id: UUID, agent_id: UUID, status: str) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET status = :s WHERE id = :a"), {"s": status, "a": agent_id}
        )


async def _archived(tenant_id: UUID, token: str) -> UUID:
    # A restore republishes, and a publish asks for the accepted agreements.
    await accept_agreements(tenant_id, _user_of(token))
    agent_id = await _agent(tenant_id)
    for name in ("agent_deactivate", "agent_delete"):
        proposal = await _propose(tenant_id, token, name, {"agent_id": str(agent_id)})
        await _confirm(tenant_id, _user_of(token), proposal.token)
    assert await _status(tenant_id, agent_id) == "archived"
    return agent_id


# --- agent_restore (immediate) ------------------------------------------------------------


async def test_restore_brings_a_deleted_agent_back_paused_and_undo_deletes_it_again() -> None:
    tenant_id, slug, token = await _make_tenant()
    agent_id = await _archived(tenant_id, token)

    receipt = await _run(tenant_id, token, "agent_restore", {"agent_id": str(agent_id)})
    assert receipt.applied is True
    assert await _status(tenant_id, agent_id) == "paused"
    assert "agent.restored" in {a for a, _o, _i in await _audit(tenant_id)}

    async with _client() as http:
        headers = {"Authorization": f"Bearer {token}", "X-Org-Slug": slug}
        undone = await http.post(f"/v1/copilot/actions/{receipt.action_id}/undo", headers=headers)
        assert undone.status_code == 200, undone.text
        again = await http.post(f"/v1/copilot/actions/{receipt.action_id}/undo", headers=headers)
    assert again.status_code == 409
    assert await _status(tenant_id, agent_id) == "archived"


async def test_restore_undo_is_refused_once_the_agent_has_moved_on() -> None:
    tenant_id, slug, token = await _make_tenant()
    agent_id = await _archived(tenant_id, token)
    receipt = await _run(tenant_id, token, "agent_restore", {"agent_id": str(agent_id)})
    await _set_status(tenant_id, agent_id, "live")
    async with _client() as http:
        undone = await http.post(
            f"/v1/copilot/actions/{receipt.action_id}/undo",
            headers={"Authorization": f"Bearer {token}", "X-Org-Slug": slug},
        )
    assert undone.status_code == 409
    assert await _status(tenant_id, agent_id) == "live"


async def test_restore_refuses_an_agent_that_is_not_deleted() -> None:
    tenant_id, _slug, token = await _make_tenant()
    with pytest.raises(write_tools.WriteRefusedError) as refused:
        await _run(tenant_id, token, "agent_restore", {"agent_id": str(await _agent(tenant_id))})
    assert "not deleted" in refused.value.reason


# --- agent_prepare (confirm) --------------------------------------------------------------


async def test_prepare_publishes_a_draft_without_taking_calls() -> None:
    tenant_id, _slug, token = await _make_tenant()
    await accept_agreements(tenant_id, _user_of(token))
    agent_id = await _agent(tenant_id)
    await _version(tenant_id, agent_id, "Hello.")
    with pytest.raises(write_tools.WriteRefusedError):
        await _propose(tenant_id, token, "agent_prepare", {"agent_id": str(agent_id)})
    await _set_status(tenant_id, agent_id, "draft")
    proposal = await _propose(tenant_id, token, "agent_prepare", {"agent_id": str(agent_id)})
    assert "no calls" in proposal.summary
    done = await _confirm(tenant_id, _user_of(token), proposal.token)
    assert done.applied is True
    assert await _status(tenant_id, agent_id) == "paused"
    assert "agent.prepared" in {a for a, _o, _i in await _audit(tenant_id)}
    # Switched on between the card and the click: nothing changes and Pip says so.
    late = await _propose(tenant_id, token, "agent_prepare", {"agent_id": str(agent_id)})
    await _set_status(tenant_id, agent_id, "live")
    skipped = await _confirm(tenant_id, _user_of(token), late.token)
    assert skipped.applied is False and "already live" in skipped.detail


async def _version(tenant_id: UUID, agent_id: UUID, identity: str) -> None:
    """A saved script version: applied on an agent with none yet, staged on a live one."""
    async with tenant_session(tenant_id) as session:
        await script_builder.save_agent_script(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            script=CallScript(schema_version=2, identity=identity),
            notes=identity,
            created_by=None,
        )


# --- agent_settings_set -----------------------------------------------------------------------


def _settings(agent_id: UUID, **changes: str) -> dict[str, Any]:
    return {
        "agent_id": str(agent_id),
        "changes": [{"setting": k, "value": v} for k, v in changes.items()],
    }


async def test_settings_are_shown_then_written_through_each_writer() -> None:
    tenant_id, _slug, token = await _make_tenant()
    agent_id = await _agent(tenant_id)
    proposal = await _propose(
        tenant_id,
        token,
        "agent_settings_set",
        _settings(
            agent_id,
            speed="1.1",
            turn_silence_ms="900",
            longest_call_minutes="5",
            caller_memory="off",
            ai_model="default",
        ),
    )
    assert "speaking speed: 1.1" in proposal.proposed
    assert "longest one call may run: 5 min" in proposal.proposed
    done = await _confirm(tenant_id, _user_of(token), proposal.token)
    assert done.applied is True
    row = await _one(
        tenant_id,
        "SELECT studio_voice_speed, turn_silence_ms, max_call_duration_s FROM agents WHERE id = :a",
        a=agent_id,
    )
    assert (str(row[0]), row[1], row[2]) == ("1.10", 900, 300)
    assert "agent.settings_set" in {a for a, _o, _i in await _audit(tenant_id)}


async def test_settings_refusals_are_handed_back_before_any_card() -> None:
    tenant_id, _slug, token = await _make_tenant()
    agent_id = await _agent(tenant_id)
    cases = [
        (_settings(agent_id, volume="1.2"), "Studio voice"),
        (_settings(agent_id, caller_memory="on"), "confirm what these calls collect"),
        (_settings(agent_id, end_call_on_finish="maybe"), "`on` or `off`"),
        (_settings(agent_id, longest_call_minutes="500"), "longest_call_minutes"),
        (_settings(agent_id, ambience="loud"), "`ambience`"),
    ]
    for args, words in cases:
        with pytest.raises(write_tools.WriteRefusedError) as refused:
            await _propose(tenant_id, token, "agent_settings_set", args)
        assert words in refused.value.reason, args
    with pytest.raises(write_tools.WriteRefusedError) as out_of_range:
        await _propose(
            tenant_id, token, "agent_settings_set", _settings(agent_id, turn_silence_ms="10")
        )
    # A value out of range is the model's to correct, so it comes back as a correction.
    assert "between 0.2 and 3 seconds" in out_of_range.value.reason
    assert "between 0.2 and 3 seconds" in out_of_range.value.plain


async def test_staff_may_change_the_longest_call_and_nothing_else() -> None:
    tenant_id, _slug, token = await _make_tenant()
    agent_id = await _agent(tenant_id)
    allowed = await _propose(
        tenant_id,
        token,
        "agent_settings_set",
        _settings(agent_id, longest_call_minutes="7"),
        role="staff",
    )
    done = await _confirm(tenant_id, _user_of(token), allowed.token, role="staff")
    assert done.applied is True
    with pytest.raises(write_tools.WriteRefusedError) as refused:
        await _propose(
            tenant_id,
            token,
            "agent_settings_set",
            _settings(agent_id, speed="1.1"),
            role="staff",
        )
    assert "only the account owner" in refused.value.reason


async def test_settings_for_all_agents_go_through_the_all_agents_writer() -> None:
    """The Settings tab's "All my agents": the shared value is set and every agent's own is
    dropped, by the one writer the page's save calls."""
    tenant_id, _slug, token = await _make_tenant()
    agent_id = await _agent(tenant_id)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET ambience = 'office', ambience_volume_pct = 40 WHERE id = :a"),
            {"a": agent_id},
        )
    args = {**_settings(agent_id, ambience="office-quiet"), "scope": "all_agents"}
    proposal = await _propose(tenant_id, token, "agent_settings_set", args)
    assert proposal.title == "Change how your agents handle calls"
    assert "every agent's background sound: office-quiet" in proposal.proposed
    done = await _confirm(tenant_id, _user_of(token), proposal.token)
    assert done.applied is True
    own = await _one(tenant_id, "SELECT ambience FROM agents WHERE id = :a", a=agent_id)
    assert own[0] is None
    shared = await _one(tenant_id, "SELECT default_ambience FROM organizations")
    assert shared[0] == "office-quiet"


async def test_waiting_for_hello_is_never_set_for_all_agents() -> None:
    tenant_id, _slug, token = await _make_tenant()
    agent_id = await _agent(tenant_id)
    args = {**_settings(agent_id, opening_waits_for_caller="on"), "scope": "all_agents"}
    with pytest.raises(write_tools.WriteRefusedError) as refused:
        await _propose(tenant_id, token, "agent_settings_set", args)
    assert "set per agent" in refused.value.reason


async def test_the_screen_guide_is_a_confirmed_per_agent_switch() -> None:
    """D-906: it changes what a live agent says to every caller, so it waits for the click."""
    assert write_tools.tier_of("agent_settings_set") == "confirm"
    tenant_id, _slug, token = await _make_tenant()
    agent_id = await _agent(tenant_id)
    proposal = await _propose(
        tenant_id, token, "agent_settings_set", _settings(agent_id, caller_has_screen="on")
    )
    assert "guides callers through their screen: on" in proposal.proposed
    assert "guides callers through their screen: off" in proposal.current
    unchanged = await _one(
        tenant_id, "SELECT caller_has_screen FROM agents WHERE id = :a", a=agent_id
    )
    assert unchanged[0] is False
    done = await _confirm(tenant_id, _user_of(token), proposal.token)
    assert done.applied is True
    row = await _one(tenant_id, "SELECT caller_has_screen FROM agents WHERE id = :a", a=agent_id)
    assert row[0] is True
    # The switch's own route records the direction in the action; Pip writes that row too.
    assert ("agent.caller_has_screen_enabled", "agent", str(agent_id)) in await _audit(tenant_id)
    args = {**_settings(agent_id, caller_has_screen="off"), "scope": "all_agents"}
    with pytest.raises(write_tools.WriteRefusedError) as refused:
        await _propose(tenant_id, token, "agent_settings_set", args)
    assert "set per agent" in refused.value.reason


async def test_pip_reads_and_changes_what_an_agent_is_for() -> None:
    tenant_id, _slug, token = await _make_tenant()
    agent_id = await _agent(tenant_id)
    with pytest.raises(write_tools.WriteRefusedError) as wrong:
        await _propose(tenant_id, token, "agent_settings_set", _settings(agent_id, purpose="x"))
    assert "`sales` or `support`" in wrong.value.reason
    proposal = await _propose(
        tenant_id, token, "agent_settings_set", _settings(agent_id, purpose="support")
    )
    assert "what the agent is for: helping customers" in proposal.proposed
    assert "what the agent is for: selling" in proposal.current
    done = await _confirm(tenant_id, _user_of(token), proposal.token)
    assert done.applied is True
    row = await _one(tenant_id, "SELECT purpose FROM agents WHERE id = :a", a=agent_id)
    assert row[0] == "support"
    args = {**_settings(agent_id, purpose="sales"), "scope": "all_agents"}
    with pytest.raises(write_tools.WriteRefusedError) as refused:
        await _propose(tenant_id, token, "agent_settings_set", args)
    assert "set per agent" in refused.value.reason


# --- agent_handover_set ------------------------------------------------------------------------


async def test_handover_names_people_never_numbers_and_saves_the_list() -> None:
    tenant_id, _slug, token = await _make_tenant()
    agent_id = await _agent(tenant_id)
    contact = await business_contact(tenant_id, phone="+919000000711", label="Priya")
    args = {
        "agent_id": str(agent_id),
        "enabled": True,
        "trigger": None,
        "members": [{"contact_id": str(contact), "active": True}],
    }
    proposal = await _propose(tenant_id, token, "agent_handover_set", args)
    assert "Priya" in proposal.summary
    assert "9000000711" not in json.dumps(proposal.model_dump(mode="json"))
    done = await _confirm(tenant_id, _user_of(token), proposal.token)
    assert done.applied is True
    row = await _one(
        tenant_id,
        "SELECT a.handoff_enabled, m.contact_id FROM agents a "
        "JOIN agent_handoff_members m ON m.agent_id = a.id WHERE a.id = :a",
        a=agent_id,
    )
    assert (row[0], UUID(str(row[1]))) == (True, contact)

    other_id, _s, _t = await _make_tenant()
    foreign = await business_contact(other_id, phone="+919000000712", label="Ravi")
    with pytest.raises(write_tools.WriteRefusedError):
        await _propose(
            tenant_id,
            token,
            "agent_handover_set",
            {**args, "members": [{"contact_id": str(foreign), "active": True}]},
        )


# --- every action: another tenant's agent, and the read --------------------------------------


async def test_a_neighbours_agent_is_a_404_for_every_setup_action() -> None:
    tenant_id, _slug, token = await _make_tenant()
    other_id, _s, _t = await _make_tenant()
    foreign = str(await _agent(other_id))
    calls: dict[str, dict[str, Any]] = {
        "agent_prepare": {"agent_id": foreign},
        "agent_settings_set": _settings(UUID(foreign), speed="1.1"),
        "agent_handover_set": {
            "agent_id": foreign,
            "enabled": False,
            "trigger": None,
            "members": None,
        },
    }
    for name, args in calls.items():
        with pytest.raises(write_tools.WriteRefusedError) as crossed:
            await _propose(tenant_id, token, name, args)
        assert "names nothing in this account" in crossed.value.reason, name


@pytest.mark.parametrize("part", list(PARTS))
async def test_agent_settings_reads_each_part_without_a_phone_number(part: str) -> None:
    tenant_id, _slug, _token = await _make_tenant()
    agent_id = await _agent(tenant_id)
    await business_contact(tenant_id, phone="+919000000713", label="Asha")
    async with tenant_session(tenant_id) as session:
        answer = await AGENT_SETTINGS_READ.run(
            session,
            ToolContext(tenant_id=tenant_id, role="owner"),
            {"agent_id": str(agent_id), "part": part},
        )
    assert f"[agent_id {agent_id}]" in answer
    assert "9000000713" not in answer
    if part == "handover":
        assert "Asha" in answer


def _two_step_script(opening: str) -> CallScript:
    return CallScript(
        schema_version=2,
        opening_line=opening,
        outbound_purpose="Check the app is installed.",
        stages=[
            ConversationStage(
                id="s1",
                name="Check it is a good time",
                instruction="Ask if now is a good time.",
                sounds_like="Is now a good time?",
                branches=[StageBranch(when="they are busy", target=CALL_BACK)],
            ),
            ConversationStage(id="s2", name="Close", instruction="Thank them and end."),
        ],
        ending="Thank them by name.",
    )


def test_the_script_prints_every_step_in_order_with_its_line_and_where_it_goes() -> None:
    """FAILS IF: asked to print an agent's script, Pip has nothing to print (founder,
    6 Nov 2026: "the system does not provide a tool to print the entire script")."""
    lines = script_text(
        _two_step_script("Hello {{lead_name}}, this is Varsha."), direction="outbound"
    )
    printed = "\n".join(lines)
    assert "Opening line: Hello {Caller's name}, this is Varsha." in printed
    assert "Why you are calling: Check the app is installed." in printed
    assert "1. Check it is a good time: Ask if now is a good time." in printed
    assert "Example line: “Is now a good time?”" in printed
    assert "When they are busy: Offer a call back." in printed
    assert "Then: 2. Close." in printed
    assert "2. Close: Thank them and end." in printed
    assert "Then: Wraps up the call." in printed
    assert "How it ends the call: Thank them by name." in printed
    assert printed.index("1. Check") < printed.index("2. Close")


async def test_agent_settings_script_prints_the_script_tab_copy_and_says_whether_it_is_live() -> (
    None
):
    tenant_id, _slug, _token = await _make_tenant()
    agent_id = await _agent(tenant_id)
    context = ToolContext(tenant_id=tenant_id, role="owner")
    args = {"agent_id": str(agent_id), "part": "script"}
    async with tenant_session(tenant_id) as session:
        await script_builder.save_agent_script(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            script=_two_step_script("Saved opening."),
            notes="saved",
            created_by=None,
        )
    async with tenant_session(tenant_id) as session:
        saved = await AGENT_SETTINGS_READ.run(session, context, args)
    assert "Opening line: Saved opening." in saved
    assert "1. Check it is a good time" in saved
    assert "NOT live" not in saved

    async with tenant_session(tenant_id) as session:
        await script_builder.save_draft(session, agent_id, _two_step_script("Draft opening."))
    async with tenant_session(tenant_id) as session:
        drafted = await AGENT_SETTINGS_READ.run(session, context, args)
    assert "Opening line: Draft opening." in drafted
    assert "Saved opening." not in drafted
    assert "working copy" in drafted and "NOT live" in drafted


async def test_agent_settings_script_is_read_only_and_names_the_jobs_where_calls_change() -> None:
    """FAILS IF: Pip, asked to change an agent's script, has no way to know that nobody edits
    it (D-1005), which Inbound line or campaign holds what calls say (D-1009), or that
    `script_draft` is how that is rewritten."""
    from apps.api.inbound import lines

    tenant_id, _slug, _token = await _make_tenant()
    agent_id = await _agent(tenant_id)
    context = ToolContext(tenant_id=tenant_id, role="owner")
    args = {"agent_id": str(agent_id), "part": "script"}
    async with tenant_session(tenant_id) as session:
        without = await AGENT_SETTINGS_READ.run(session, context, args)
    assert "no Inbound line or campaign yet" in without

    async with tenant_session(tenant_id) as session:
        line_id = await lines.create_line(
            session, tenant_id=tenant_id, agent_id=agent_id, name="Front desk", created_by=None
        )
    async with tenant_session(tenant_id) as session:
        named = await AGENT_SETTINGS_READ.run(session, context, args)
    assert f"Inbound line “Front desk” (inbound_line {line_id})" in named
    assert "call `script_draft` with that line or campaign" in named


async def test_a_printed_script_is_labelled_the_current_wording_never_the_changes() -> None:
    """FAILS IF: the script this read prints reaches the model without being called the
    current, unchanged wording ahead of it — the gap through which Pip, asked for a rewrite,
    printed the existing script and offered it as the changes (20 Nov 2026)."""
    tenant_id, _slug, _token = await _make_tenant()
    agent_id = await _agent(tenant_id)
    context = ToolContext(tenant_id=tenant_id, role="owner")
    async with tenant_session(tenant_id) as session:
        await script_builder.save_agent_script(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            script=_two_step_script("Saved opening."),
            notes="saved",
            created_by=None,
        )
    async with tenant_session(tenant_id) as session:
        printed = await AGENT_SETTINGS_READ.run(
            session, context, {"agent_id": str(agent_id), "part": "script"}
        )
    assert CURRENT_WORDING in printed
    assert printed.index(CURRENT_WORDING) < printed.index("Opening line: Saved opening.")
    assert "the script, current wording, unchanged" in printed
    for said in ("CURRENT wording", "nothing in it is a change", "`script_draft`"):
        assert said in CURRENT_WORDING


async def test_agent_settings_tests_says_which_practice_tests_did_not_pass_and_who_fixes_them() -> (
    None
):
    """FAILS IF: an owner asks Pip which practice tests failed and Pip has no read for it."""
    tenant_id, _slug, _token = await _make_tenant()
    agent_id = await _agent(tenant_id)
    results = [
        {"key": "k1", "title": "Asks for a discount", "verdict": "passed"},
        {
            "key": "k2",
            "title": "Wants to talk to a person",
            "verdict": "failed",
            "reason": "it kept the caller on the line",
            "owner": "script",
        },
    ]
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO agent_test_runs (id, tenant_id, agent_id, status, results, "
                "created_at, updated_at) VALUES (gen_random_uuid(), :t, :a, 'done', "
                "CAST(:r AS jsonb), now(), now())"
            ),
            {"t": tenant_id, "a": agent_id, "r": json.dumps(results)},
        )
    async with tenant_session(tenant_id) as session:
        answer = await AGENT_SETTINGS_READ.run(
            session,
            ToolContext(tenant_id=tenant_id, role="owner"),
            {"agent_id": str(agent_id), "part": "tests"},
        )
    assert "1 of 2 passed" in answer
    assert "Wants to talk to a person: failed, because it kept the caller on the line" in answer
    assert "a script change" in answer
    assert "Asks for a discount" not in answer


async def test_agents_list_gives_each_agent_its_id_and_names_the_deleted_ones() -> None:
    """FAILS IF: Pip, asked from the dashboard to act on an agent by name, has no id to act
    on, or cannot find a deleted agent to restore."""
    tenant_id, _slug, token = await _make_tenant()
    agent_id = await _archived(tenant_id, token)
    (agents_list,) = [tool for tool in READ_TOOLS if tool.name == "agents_list"]
    async with tenant_session(tenant_id) as session:
        answer = await agents_list.run(
            session, ToolContext(tenant_id=tenant_id, role="owner"), {"limit": None}
        )
    assert f"[agent_id {agent_id}]" in answer
    assert "agent_restore" in answer


async def _cap(tenant_id: UUID, agent_id: UUID) -> Any:
    return tuple(
        await _one(
            tenant_id,
            "SELECT max_call_duration_s, caller_has_screen, turn_silence_ms FROM agents "
            "WHERE id = :a",
            a=agent_id,
        )
    )


async def test_one_refused_setting_leaves_every_setting_on_the_card_as_it_was() -> None:
    """The business type changed to one that may not keep caller memory while the card was open:
    the longer call before it on the card must not be kept alone."""
    from apps.api.compliance.caller_memory import CALLER_MEMORY_ATTESTATION_VERSION

    tenant_id, _slug, token = await _make_tenant()
    agent_id = await _agent(tenant_id)
    await _one(
        tenant_id,
        "UPDATE organizations SET caller_memory_attested_at = now(), "
        "caller_memory_attestation_version = :v WHERE id = :t RETURNING id",
        v=CALLER_MEMORY_ATTESTATION_VERSION,
        t=tenant_id,
    )
    before = await _cap(tenant_id, agent_id)
    proposal = await _propose(
        tenant_id,
        token,
        "agent_settings_set",
        _settings(agent_id, longest_call_minutes="5", caller_has_screen="on", caller_memory="on"),
    )
    await _one(
        tenant_id,
        "UPDATE organizations SET vertical_template = 'clinic' WHERE id = :t RETURNING id",
        t=tenant_id,
    )
    with pytest.raises(ProblemError) as refused:
        await _confirm(tenant_id, _user_of(token), proposal.token)
    assert refused.value.code == "caller_memory_refused_for_vertical"
    assert await _cap(tenant_id, agent_id) == before


async def test_a_calling_platform_that_fails_leaves_every_setting_as_it_was(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """And it is asked once for the whole card, not once per setting."""
    from apps.api.copilot import agent_setup_actions

    tenant_id, _slug, token = await _make_tenant()
    agent_id = await _agent(tenant_id)
    await _set_status(tenant_id, agent_id, "live")
    before = await _cap(tenant_id, agent_id)
    proposal = await _propose(
        tenant_id,
        token,
        "agent_settings_set",
        _settings(
            agent_id, longest_call_minutes="5", caller_has_screen="on", turn_silence_ms="900"
        ),
    )
    asked = 0

    async def down(*_a: Any, **_k: Any) -> None:
        nonlocal asked
        asked += 1
        raise ProblemError.business_rule("engine_down", "It did not answer.")

    monkeypatch.setattr(agent_setup_actions, "publish_agent", down)
    with pytest.raises(ProblemError):
        await _confirm(tenant_id, _user_of(token), proposal.token)
    assert asked == 1
    assert await _cap(tenant_id, agent_id) == before


async def test_an_agent_live_already_is_sent_to_the_phone_system_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The checklist's "Put it live again" asks Pip for exactly this, and activating a live
    agent changes nothing: the line it was meant to repair stayed as it was."""
    from apps.api.copilot import agent_actions

    tenant_id, _slug, token = await _make_tenant()
    sent: list[UUID] = []

    async def publish(_session: Any, *, tenant_id: UUID, agent_id: UUID) -> str:
        sent.append(agent_id)
        return "ref"

    monkeypatch.setattr(agent_actions, "publish_agent", publish)
    async with tenant_session(tenant_id) as session:
        agent_id = UUID(str((await session.execute(text("SELECT id FROM agents"))).scalar()))
        await session.execute(text("UPDATE agents SET status = 'live'"))
    actor = write_tools.actor_for(_principal(tenant_id, _user_of(token)))
    args = json.dumps({"agent_id": str(agent_id)})
    card = await write_tools.plan_write("agent_publish", args, actor=actor)
    assert card.title == "Put this agent live again" and sent == []
    done = await _confirm(tenant_id, _user_of(token), card.token)
    assert done.applied is True and sent == [agent_id]

    card = await write_tools.plan_write("agent_publish", args, actor=actor)
    async with tenant_session(tenant_id) as session:
        await session.execute(text("UPDATE agents SET status = 'paused'"))
    with pytest.raises(ProblemError) as refused:
        await _confirm(tenant_id, _user_of(token), card.token)
    assert refused.value.detail == "That agent was switched off since this was shown."
    assert sent == [agent_id]

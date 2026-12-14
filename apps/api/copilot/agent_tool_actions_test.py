"""D-893 (L4): Pip's in-call action and lead-detail actions, held to
`docs/COPILOT-CONTRACT.md` §5: canonical arguments and refusals, the change through `confirm`
with its audit row, and another tenant's objects answered as absent.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text
from tests.action_save_trial_test import BOOK_A_TIME
from tests.api_security_test import _make_tenant
from tests.lead_fields_test import _job_keys, _line, _request, _run_worker
from tests.lead_fields_test import _tenant as _lead_fields_tenant
from tests.lead_suggestions_test import _bhk_line, _fields, _item, _seed

from apps.api.actions import credentials as creds
from apps.api.copilot import write_tools
from apps.api.copilot.write_tools_test import _audit, _confirm, _principal, _user_of
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session


async def _propose(tenant_id: UUID, token: str, name: str, args: dict[str, Any]) -> Any:
    return await write_tools.plan_write(
        name,
        json.dumps(args),
        actor=write_tools.actor_for(_principal(tenant_id, _user_of(token))),
    )


async def _yes(tenant_id: UUID, token: str, name: str, args: dict[str, Any]) -> Any:
    proposal = await _propose(tenant_id, token, name, args)
    return await _confirm(tenant_id, _user_of(token), proposal.token)


async def _one(tenant_id: UUID, sql: str, **params: Any) -> Any:
    async with tenant_session(tenant_id) as session:
        return (await session.execute(text(sql), params)).first()


async def _queued_live(tenant_id: UUID) -> list[list[dict[str, str]]]:
    """The job lists queued to be put live again (`notes_live.queue_put_live`)."""
    from apps.api.campaigns.notes_live import PUT_LIVE_JOB

    async with tenant_session(tenant_id) as session:
        rows = await session.execute(
            text(
                "SELECT payload FROM outbox_messages WHERE job = :j "
                "AND payload->>'tenant_id' = :t ORDER BY created_at"
            ),
            {"j": PUT_LIVE_JOB, "t": str(tenant_id)},
        )
        return [row[0]["jobs"] for row in rows]


async def _agent_with_calendar() -> tuple[UUID, str, UUID, UUID]:
    tenant_id, _slug, token = await _make_tenant()
    async with tenant_session(tenant_id) as session:
        agent_id = UUID(str((await session.execute(text("SELECT id FROM agents"))).scalar()))
        calendar = await creds.create_credential(
            session,
            tenant_id=tenant_id,
            kind="google_calendar",
            label="Google Calendar",
            secret="1//test-refresh-token",
            non_secret={},
        )
    return tenant_id, token, agent_id, calendar.id


def _new_action(agent_id: UUID, connection: UUID, **overrides: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "agent_id": str(agent_id),
        "action_id": None,
        "kind": BOOK_A_TIME["kind"],
        "provider": BOOK_A_TIME["provider"],
        "name": BOOK_A_TIME["name"],
        "description": BOOK_A_TIME["description"],
        "pre_call_message": None,
        "connection_id": str(connection),
        "params_json": json.dumps(BOOK_A_TIME["params"]),
        "config_json": json.dumps(BOOK_A_TIME["config"]),
    }
    return {**args, **overrides}


def _unchanged(agent_id: UUID, action_id: str, **changes: Any) -> dict[str, Any]:
    keep = dict.fromkeys(
        (
            "kind",
            "provider",
            "name",
            "description",
            "pre_call_message",
            "connection_id",
            "params_json",
            "config_json",
        )
    )
    return {"agent_id": str(agent_id), "action_id": action_id, **keep, **changes}


async def test_an_action_is_added_changed_switched_and_removed_through_the_tab_writers() -> None:
    tenant_id, token, agent_id, calendar = await _agent_with_calendar()

    added = await _yes(tenant_id, token, "agent_action_set", _new_action(agent_id, calendar))
    assert added.applied is True
    row = await _one(tenant_id, "SELECT id, kind, enabled FROM action_tools")
    action_id = str(row[0])
    assert (row[1], row[2]) == ("calendar", True)

    await _yes(
        tenant_id,
        token,
        "agent_action_set",
        _unchanged(agent_id, action_id, description="Book a slot once the caller picks a time."),
    )
    row = await _one(tenant_id, "SELECT kind, description FROM action_tools")
    assert tuple(row) == ("calendar", "Book a slot once the caller picks a time.")

    switch = {"agent_id": str(agent_id), "action_id": action_id, "enabled": False}
    await _yes(tenant_id, token, "agent_action_switch", switch)
    assert (await _one(tenant_id, "SELECT enabled FROM action_tools"))[0] is False
    await _yes(tenant_id, token, "agent_action_switch", {**switch, "action_id": None})
    master = await _one(
        tenant_id, "SELECT api_actions_enabled FROM agents WHERE id = :a", a=agent_id
    )
    assert master[0] is False

    await _yes(
        tenant_id, token, "agent_action_remove", {"agent_id": str(agent_id), "action_id": action_id}
    )
    assert await _one(tenant_id, "SELECT id FROM action_tools") is None
    audited = {a for a, _o, _i in await _audit(tenant_id)}
    assert {"action_tool.saved", "action_tool.switched", "action_tool.deleted"} <= audited


async def test_an_action_the_tab_would_refuse_is_refused_before_a_card() -> None:
    tenant_id, token, agent_id, calendar = await _agent_with_calendar()
    with pytest.raises(write_tools.WriteRefusedError) as missing:
        await _propose(
            tenant_id, token, "agent_action_set", _new_action(agent_id, calendar, kind=None)
        )
    assert "`kind`" in missing.value.reason
    # Pip writes the definition, so it is told to, never to ask the owner for JSON.
    assert "write them from what the person asked for" in missing.value.reason
    # A setting Pip got wrong goes back to Pip naming the setting, so it can mend it inside
    # the answer; as a platform refusal it was told never to try again.
    with pytest.raises(write_tools.WriteRefusedError) as bad:
        await _propose(
            tenant_id,
            token,
            "agent_action_set",
            _new_action(agent_id, calendar, config_json=json.dumps({"operation": "book"})),
        )
    assert "`start_param`" in bad.value.reason or "start-time" in bad.value.reason
    assert "call again" in bad.value.reason
    assert bad.value.plain == "That action is not configured correctly"
    with pytest.raises(write_tools.WriteRefusedError):
        await _propose(
            tenant_id,
            token,
            "agent_action_switch",
            {"agent_id": str(agent_id), "action_id": str(agent_id), "enabled": True},
        )


async def test_a_wrong_parameter_is_refused_by_name_instead_of_ending_the_answer() -> None:
    """`ParamSpec` raised a bare pydantic error out of the planner, which the loop does not
    catch: the whole answer stopped as interrupted."""
    tenant_id, token, agent_id, calendar = await _agent_with_calendar()
    bad_params = json.dumps([{"name": "when", "source": "static"}])
    with pytest.raises(write_tools.WriteRefusedError) as refused:
        await _propose(
            tenant_id,
            token,
            "agent_action_set",
            _new_action(agent_id, calendar, params_json=bad_params),
        )
    assert "`params_json`" in refused.value.reason
    assert "needs a value" in refused.value.reason


async def test_a_lead_detail_the_agent_does_not_note_is_refused_before_the_card() -> None:
    """`create_tool` refuses an unknown `field:<key>` only after the owner confirms."""
    tenant_id, token, agent_id, calendar = await _agent_with_calendar()
    params = [
        *BOOK_A_TIME["params"],
        {"name": "flat_size", "source": "lead_var", "lead_var": "field:not_a_detail"},
    ]
    with pytest.raises(write_tools.WriteRefusedError) as refused:
        await _propose(
            tenant_id,
            token,
            "agent_action_set",
            _new_action(agent_id, calendar, params_json=json.dumps(params)),
        )
    assert "`field:not_a_detail`" in refused.value.reason
    assert "`" not in refused.value.plain


async def test_another_tenants_connection_or_agent_is_absent() -> None:
    tenant_id, token, agent_id, _calendar = await _agent_with_calendar()
    _other, _t, other_agent, other_calendar = await _agent_with_calendar()
    with pytest.raises(write_tools.WriteRefusedError) as crossed:
        await _propose(tenant_id, token, "agent_action_set", _new_action(agent_id, other_calendar))
    assert "does not exist" in crossed.value.reason
    with pytest.raises(write_tools.WriteRefusedError) as foreign:
        await _propose(
            tenant_id,
            token,
            "agent_action_switch",
            {"agent_id": str(other_agent), "action_id": None, "enabled": False},
        )
    assert "does not exist" in foreign.value.reason


# --- lead details: what each campaign and line notes (D-1029) -------------------------------


async def test_the_drafted_lead_details_are_kept_once(monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_id, token = await _lead_fields_tenant("custom")
    await _line(tenant_id)
    with pytest.raises(write_tools.WriteRefusedError):
        await _propose(tenant_id, token, "lead_fields_keep_draft", {"keep": ["produce"]})
    await _request(tenant_id)
    await _run_worker(tenant_id, monkeypatch)
    with pytest.raises(write_tools.WriteRefusedError):
        await _propose(tenant_id, token, "lead_fields_keep_draft", {"keep": ["nonsense"]})
    proposal = await _propose(tenant_id, token, "lead_fields_keep_draft", {"keep": ["produce"]})
    assert "Produce" in proposal.summary and "Front desk" in proposal.summary
    await _confirm(tenant_id, _user_of(token), proposal.token)
    assert await _job_keys(tenant_id) == [["produce"]]
    # Put on its calls once committed, as the Lead details screen's keep does.
    assert [[job["kind"] for job in jobs] for jobs in await _queued_live(tenant_id)] == [["line"]]
    with pytest.raises(write_tools.WriteRefusedError) as again:
        await _propose(tenant_id, token, "lead_fields_keep_draft", {"keep": []})
    assert "already" in again.value.reason
    assert "lead_fields.draft_reviewed" in {a for a, _o, _i in await _audit(tenant_id)}


async def test_reset_puts_the_standard_set_on_the_named_lines() -> None:
    tenant_id, token = await _lead_fields_tenant("retail")
    line_id = await _line(tenant_id)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE inbound_lines SET extraction_fields = '[]'::jsonb WHERE id = :l"),
            {"l": line_id},
        )
    done = await _yes(
        tenant_id, token, "lead_fields_reset", {"jobs": [{"job": "line", "job_id": str(line_id)}]}
    )
    assert done.applied is True
    assert all(keys for keys in await _job_keys(tenant_id))
    assert await _queued_live(tenant_id) == [[{"kind": "line", "job_id": str(line_id)}]]
    with pytest.raises(write_tools.WriteRefusedError):
        await _propose(
            tenant_id,
            token,
            "lead_fields_reset",
            {"jobs": [{"job": "campaign", "job_id": str(line_id)}]},
        )
    with pytest.raises(ProblemError):
        custom_id, custom_token = await _lead_fields_tenant("custom")
        await _propose(custom_id, custom_token, "lead_fields_reset", {"jobs": None})


async def test_a_detail_every_call_writes_down_is_not_promised_again() -> None:
    """A save drops a field under a core key, so the card may not say it will be kept."""
    tenant_id, token = await _lead_fields_tenant("retail")
    line_id = await _line(tenant_id)
    with pytest.raises(write_tools.WriteRefusedError) as refused:
        await _propose(
            tenant_id,
            token,
            "notes_set",
            {"job": "line", "job_id": str(line_id), "fields": [{"label": "Language"}]},
        )
    assert "already writes down Language" in refused.value.reason


async def test_a_suggestion_is_accepted_or_turned_down() -> None:
    tenant_id, _slug, token, line_id = await _bhk_line()
    add, new = await _seed(
        tenant_id,
        line_id,
        _item("add_choices", values=["6BHK"], reason="3 callers asked for 6BHK."),
        _item("new_field", label="Facing", values=["East", "West"], source="script"),
    )
    base = {"job": "line", "job_id": str(line_id)}
    accepted = await _yes(
        tenant_id,
        token,
        "lead_suggestion_answer",
        {**base, "suggestion_id": add.id, "accept": True},
    )
    assert accepted.applied is True
    assert "6BHK" in json.dumps(await _fields(tenant_id, line_id))
    live = [[{"kind": "line", "job_id": str(line_id)}]]
    assert await _queued_live(tenant_id) == live
    await _yes(
        tenant_id,
        token,
        "lead_suggestion_answer",
        {**base, "suggestion_id": new.id, "accept": False},
    )
    with pytest.raises(write_tools.WriteRefusedError):
        await _propose(
            tenant_id,
            token,
            "lead_suggestion_answer",
            {**base, "suggestion_id": new.id, "accept": True},
        )
    # A turned-down suggestion changes no list, so nothing more is put live.
    assert await _queued_live(tenant_id) == live
    assert "lead_suggestions.answered" in {a for a, _o, _i in await _audit(tenant_id)}


async def test_pip_reads_what_each_job_in_a_voice_notes_and_its_suggestions() -> None:
    from apps.api.copilot.agent_reads import _lead_fields_part
    from apps.api.copilot.tools import ToolContext

    tenant_id, _slug, _token, line_id = await _bhk_line()
    (add,) = await _seed(tenant_id, line_id, _item("add_choices", values=["6BHK"]))
    agent_id = await _one(tenant_id, "SELECT agent_id FROM inbound_lines WHERE id = :l", l=line_id)
    async with tenant_session(tenant_id) as session:
        lines = await _lead_fields_part(
            session, ToolContext(tenant_id=tenant_id, role="owner"), UUID(str(agent_id[0]))
        )
    assert lines[0].startswith(f"Line Front desk [line {line_id}] writes down: BHK (bhk_size)")
    assert any(line.startswith(f"- suggestion {add.id}: add_choices BHK 6BHK") for line in lines)


async def test_the_card_names_the_address_an_action_sends_callers_details_to() -> None:
    """The address can come from anything Pip read; the person confirming must see whose it is."""
    tenant_id, _slug, token = await _make_tenant()
    async with tenant_session(tenant_id) as session:
        agent_id = UUID(str((await session.execute(text("SELECT id FROM agents"))).scalar()))
    card = await _propose(
        tenant_id,
        token,
        "agent_action_set",
        {
            "agent_id": str(agent_id),
            "action_id": None,
            "kind": "custom_api",
            "provider": None,
            "name": "send_details",
            "description": "When the caller has given their details.",
            "pre_call_message": None,
            "connection_id": None,
            "params_json": "[]",
            "config_json": json.dumps({"url": "https://hooks.example.com/in"}),
        },
    )
    assert "It sends call details to hooks.example.com." in card.summary

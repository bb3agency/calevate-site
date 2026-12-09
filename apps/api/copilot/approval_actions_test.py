"""Every action that keeps its call as asked (`ActionTool.replans_as_asked`), from a background
task to done: staged, shown as it is now, approved. The companies outside are stand-ins.

Where the action rings, sends, or pays, Approve is also pressed twice with the first press
lost after the act: both presses carry one key, which is what the act is deduplicated on."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text
from tests.api_security_test import _make_tenant
from tests.forwarding_fixtures import add_line, give_calevate_number
from tests.lead_fields_test import _job_keys, _line, _request, _run_worker
from tests.lead_fields_test import _tenant as _lead_fields_tenant
from tests.swipe_actions_test import _grant_whatsapp_consent, _stub_whatsapp
from tests.teach_questions_test import _tenant as _teach_tenant

from apps.api.agents import publishing, test_conversations, trial_calls
from apps.api.agents.prompts import insert_prompt_version
from apps.api.copilot import jobs, question_actions, write_tools
from apps.api.copilot.account_actions_test import _add_member
from apps.api.copilot.agent_tool_actions_test import _agent_with_calendar, _new_action
from apps.api.copilot.approval_preview import preview_approval
from apps.api.copilot.console_actions_test import _line_of
from apps.api.copilot.lead_actions_test import _lead, _opt_out
from apps.api.copilot.question_actions_test import _member
from apps.api.copilot.write_tools_test import _principal, _user_of
from apps.api.db.session import tenant_session

_COVERED: set[str] = set()


async def _one(tenant_id: UUID, sql: str, **params: Any) -> Any:
    async with tenant_session(tenant_id) as session:
        return (await session.execute(text(sql), params)).first()


async def _allowed(action: str) -> None:
    """The emailed code, checked elsewhere."""
    del action


class _LostError(Exception):
    pass


async def _through_the_inbox(
    tenant_id: UUID, user_id: UUID, name: str, args: Mapping[str, Any], *, twice: bool = False
) -> Any:
    tool = write_tools.tool_named(name)
    assert tool is not None and tool.replans_as_asked, name
    _COVERED.add(name)
    principal = _principal(tenant_id, user_id)
    async with tenant_session(tenant_id) as session:
        job = await jobs.create_job(
            session, tenant_id=tenant_id, user_id=user_id, goal="do it", screen_route="/c/{slug}"
        )
    staged = await write_tools.stage_for_approval(
        name, json.dumps(args), principal=principal, job_id=job.id
    )
    async with tenant_session(tenant_id) as session:
        shown = await preview_approval(session, staged.action_id, principal=principal)
    assert shown.still_applies, shown.refusal
    if twice:
        with pytest.raises(_LostError):
            async with tenant_session(tenant_id) as session:
                await write_tools.approve(
                    session, staged.action_id, principal=principal, ip=None, code_check=_allowed
                )
                raise _LostError
    async with tenant_session(tenant_id) as session:
        done = await write_tools.approve(
            session, staged.action_id, principal=principal, ip=None, code_check=_allowed
        )
    assert done.applied is True, done.detail
    row = await _one(
        tenant_id, "SELECT status FROM copilot_actions WHERE id = :i", i=staged.action_id
    )
    assert row[0] == "done"
    return done


def _recorder(answer: Any) -> tuple[list[dict[str, Any]], Callable[..., Any]]:
    calls: list[dict[str, Any]] = []

    async def stand_in(*_args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs)
        return answer

    return calls, stand_in


def _one_key(calls: list[dict[str, Any]]) -> None:
    keys = {call["idempotency_key"] for call in calls}
    assert len(calls) == 2 and len(keys) == 1 and next(iter(keys)).startswith("copilot:")


def _gate_allows(monkeypatch: pytest.MonkeyPatch) -> None:
    async def allows(*_a: Any, **_k: Any) -> Any:
        return SimpleNamespace(allowed=True, rule=None, reason=None)

    monkeypatch.setattr("apps.api.compliance.service.check_dispatch", allows)


async def test_calling_someone(monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_id, _slug, token = await _make_tenant()
    _gate_allows(monkeypatch)
    calls, place = _recorder(SimpleNamespace(status="queued"))
    monkeypatch.setattr("apps.api.crm.one_call.place_one_call", place)
    agent_id = (await _one(tenant_id, "SELECT id FROM agents LIMIT 1"))[0]
    await _through_the_inbox(
        tenant_id,
        _user_of(token),
        "call_place",
        {
            "lead_id": None,
            "phone": "98765 43210",
            "name": "Ravi",
            "agent_id": str(agent_id),
            "note": "the quote",
        },
        twice=True,
    )
    _one_key(calls)
    asked = calls[-1]["request"]
    assert (asked.phone, asked.agent_id, asked.reason) == ("+919876543210", agent_id, "the quote")


async def test_a_trial_test_call(monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_id, _slug, token = await _make_tenant()
    _gate_allows(monkeypatch)
    calls, place = _recorder(SimpleNamespace(status="queued"))
    monkeypatch.setattr(trial_calls, "trial_calling_ready", lambda: True)
    monkeypatch.setattr(trial_calls, "place_trial_call", place)
    agent_id = (await _one(tenant_id, "SELECT id FROM agents LIMIT 1"))[0]
    lead_id, phone = await _lead(tenant_id)
    await _through_the_inbox(
        tenant_id,
        _user_of(token),
        "agent_test_call",
        {"agent_id": str(agent_id), "lead_id": str(lead_id)},
        twice=True,
    )
    _one_key(calls)
    assert calls[-1]["number"] == phone


async def test_sending_a_whatsapp(monkeypatch: pytest.MonkeyPatch) -> None:
    """Through the button's own function, whose claim makes the second press send nothing."""
    template_id, sent = _stub_whatsapp(monkeypatch)
    tenant_id, _slug, token = await _make_tenant()
    lead_id, phone = await _lead(tenant_id)
    await _grant_whatsapp_consent(tenant_id, phone)
    await _through_the_inbox(
        tenant_id,
        _user_of(token),
        "lead_whatsapp_send",
        {"lead_id": str(lead_id), "template_id": str(template_id), "values": ["Sri Homes"]},
    )
    assert len(sent) == 1


async def test_a_whatsapp_approved_twice_carries_one_key(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.api.crm import lead_message

    template_id, _sent = _stub_whatsapp(monkeypatch)
    calls, send = _recorder(SimpleNamespace(status="sent"))
    monkeypatch.setattr(lead_message, "send_lead_whatsapp", send)
    tenant_id, _slug, token = await _make_tenant()
    lead_id, phone = await _lead(tenant_id)
    await _grant_whatsapp_consent(tenant_id, phone)
    await _through_the_inbox(
        tenant_id,
        _user_of(token),
        "lead_whatsapp_send",
        {"lead_id": str(lead_id), "template_id": str(template_id), "values": ["Sri Homes"]},
        twice=True,
    )
    _one_key(calls)


async def test_buying_a_number(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.api.campaigns import engine_number_purchase, engine_numbers
    from apps.api.tenancy import engine_workspace

    monkeypatch.setattr(engine_workspace, "engine_has_workspaces", lambda: True)
    _asked, ready = _recorder(
        SimpleNamespace(step="ready", blocker=None, client_inr_per_month=Decimal("399.50"))
    )
    _found, search = _recorder(SimpleNamespace(numbers=[SimpleNamespace(number="918012345671")]))
    bought, purchase = _recorder(
        SimpleNamespace(
            replayed=False,
            client_inr_per_month=Decimal("399.50"),
            attachment="not_applicable",
            number_id=uuid.uuid4(),
        )
    )
    # Buying is offered only on an engine that sells clients their own number, which the
    # test engine does not; the purchase tests switch it on the same way.
    monkeypatch.setattr(engine_number_purchase, "clients_buy_numbers", lambda: True)
    monkeypatch.setattr(engine_number_purchase, "purchase_readiness", ready)
    monkeypatch.setattr(engine_numbers, "search_available", search)
    monkeypatch.setattr(engine_number_purchase, "purchase_engine_number", purchase)
    tenant_id, _slug, token = await _make_tenant()
    await _through_the_inbox(
        tenant_id,
        _user_of(token),
        "number_buy",
        {"city": "Hyderabad", "agent_id": None, "direction": "outbound"},
        twice=True,
    )
    _one_key(bought)
    assert bought[-1]["number"] == "918012345671"
    assert bought[-1]["quoted_inr_per_month"] == Decimal("399.50")


async def test_testing_a_forwarded_number(monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_id, _slug, token = await _make_tenant()
    agent_id = (await _one(tenant_id, "SELECT id FROM agents LIMIT 1"))[0]
    await give_calevate_number(tenant_id, agent_id)
    line = await add_line(tenant_id, ring_seconds=20)
    calls, start = _recorder(SimpleNamespace(id=uuid.uuid4(), status="ringing"))
    monkeypatch.setattr("apps.api.forwarding.testing.start_test", start)
    await _through_the_inbox(
        tenant_id, _user_of(token), "forwarding_line_test", {"line_id": str(line.id)}
    )
    assert calls[0]["line_id"] == line.id


async def test_changing_a_colleagues_role() -> None:
    tenant_id, _slug, token = await _make_tenant()
    colleague = await _add_member(tenant_id, "owner")
    await _through_the_inbox(
        tenant_id, _user_of(token), "team_member_role", {"user_id": str(colleague), "role": "staff"}
    )
    role = await _one(tenant_id, "SELECT role FROM memberships WHERE user_id = :u", u=colleague)
    assert role[0] == "staff"


async def test_allowing_calls_to_someone_who_opted_out() -> None:
    tenant_id, _slug, token = await _make_tenant()
    lead_id, phone = await _lead(tenant_id)
    await _opt_out(tenant_id, phone)
    await _through_the_inbox(
        tenant_id,
        _user_of(token),
        "dnc_restore",
        {"lead_id": str(lead_id), "ground": "never_asked", "note": None},
    )
    left = await _one(tenant_id, "SELECT count(*) FROM dnc_list WHERE tenant_id IS NOT NULL")
    assert left[0] == 0


async def test_adding_an_in_call_action() -> None:
    tenant_id, token, agent_id, calendar = await _agent_with_calendar()
    await _through_the_inbox(
        tenant_id, _user_of(token), "agent_action_set", _new_action(agent_id, calendar)
    )
    row = await _one(tenant_id, "SELECT kind, enabled FROM action_tools")
    assert tuple(row) == ("calendar", True)


async def test_what_a_line_writes_down() -> None:
    tenant_id, _slug, token = await _make_tenant()
    line_id = await _line_of(tenant_id)
    await _through_the_inbox(
        tenant_id,
        _user_of(token),
        "notes_set",
        {"job": "line", "job_id": str(line_id), "fields": [{"label": "Budget"}]},
    )
    row = await _one(
        tenant_id, "SELECT extraction_fields FROM inbound_lines WHERE id = :l", l=line_id
    )
    assert [field["key"] for field in row[0]] == ["budget"]


async def test_putting_a_saved_script_live(monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_id, _slug, token = await _make_tenant()
    agent_id = (await _one(tenant_id, "SELECT id FROM agents LIMIT 1"))[0]
    async with tenant_session(tenant_id) as session:
        for body, live in (("Now.", True), ("Next.", False)):
            version = await insert_prompt_version(
                session,
                tenant_id=tenant_id,
                agent_id=agent_id,
                body=body,
                notes=None,
                created_by=None,
                apply_live=live,
            )
    calls, apply = _recorder(
        SimpleNamespace(applied=True, live_version=version, engine_synced=True)
    )
    monkeypatch.setattr(publishing, "apply_to_live", apply)
    await _through_the_inbox(
        tenant_id, _user_of(token), "agent_changes_apply", {"agent_id": str(agent_id)}
    )
    assert calls[0]["expected_version"] == version


async def test_running_the_practice_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_id, agent_id, _ = await _teach_tenant()
    user_id = await _member(tenant_id)
    _r, ready = _recorder(SimpleNamespace(available=True, reason=None))
    _a, allowed = _recorder(None)
    asked, run = _recorder(SimpleNamespace(id=uuid.uuid4(), set_version=1))
    last = uuid.uuid4()
    _p, recent = _recorder([SimpleNamespace(id=last)])
    monkeypatch.setattr(test_conversations, "readiness", ready)
    monkeypatch.setattr(test_conversations, "request_run", run)
    monkeypatch.setattr(test_conversations, "recent_runs", recent)
    monkeypatch.setattr(question_actions, "require_ai_assist", allowed)
    await _through_the_inbox(
        tenant_id, user_id, "agent_tests_run", {"agent_id": str(agent_id), "again": True}
    )
    assert asked[0]["retest_of"] == last


async def test_keeping_and_resetting_lead_details(monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_id, token = await _lead_fields_tenant("custom")
    await _line(tenant_id)
    await _request(tenant_id)
    await _run_worker(tenant_id, monkeypatch)
    await _through_the_inbox(
        tenant_id, _user_of(token), "lead_fields_keep_draft", {"keep": ["produce"]}
    )
    assert await _job_keys(tenant_id) == [["produce"]]

    retail, retail_token = await _lead_fields_tenant("retail")
    line_id = await _line(retail)
    await _one(
        retail,
        "UPDATE inbound_lines SET extraction_fields = '[]'::jsonb WHERE id = :l RETURNING id",
        l=line_id,
    )
    await _through_the_inbox(
        retail,
        _user_of(retail_token),
        "lead_fields_reset",
        {"jobs": [{"job": "line", "job_id": str(line_id)}]},
    )
    assert all(keys for keys in await _job_keys(retail))


def test_no_action_that_keeps_its_call_as_asked_is_without_a_test() -> None:
    """The other three are `approval_replan_test`'s."""
    flagged = {tool.name for tool in write_tools.WRITE_TOOLS if tool.replans_as_asked}
    elsewhere = {"lead_source_mapping", "lead_calling_rules", "dnc_remove"}
    if len(_COVERED) < 2:
        pytest.skip("run the whole file")
    assert flagged == _COVERED | elsewhere

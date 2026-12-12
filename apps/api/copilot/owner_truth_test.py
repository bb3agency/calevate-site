"""What Pip tells an owner, or an operator, about the account is what the screens say.

1. A refused change is in the activity log in the owner's words, never in the model's.
2. One failed read of the live state leaves the others standing.
3. `numbers_list` names the way to a number, and to more calls at once, that the Phone numbers
   screen offers this account.
4. Every screen an action or a lookup names is one the console has.
5. Complaints about calls and a campaign's landlines can be answered from a lookup.
6. `admin_diagnose` names a stuck outbox or a failing engine only when it is this client's.
"""

from __future__ import annotations

import ast
import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text
from tests.api_security_test import _make_tenant
from tests.forwarding_fixtures import give_calevate_number

from apps.api.campaigns import engine_number_purchase, line_types
from apps.api.copilot import (
    areas,
    console_reads,
    context,
    diagnostics,
    service,
    tools,
    write_tools,
)
from apps.api.copilot.actions_test import _create_args
from apps.api.copilot.admin_screens import ADMIN_SCREENS
from apps.api.copilot.approval_replan_test import _client, _headers, _stage
from apps.api.copilot.id_kinds import person_safe
from apps.api.copilot.screens import CLIENT_SCREENS
from apps.api.copilot.write_tools_test import (
    _ask,
    _principal,
    _scripted,
    _turn,
    _user_of,
    azure_only,  # noqa: F401  (a fixture is used by name, not by reference)
)
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.ops.outbox_view import STALLED_AFTER
from apps.api.tenancy import call_line_requests, call_lines
from apps.workers import chat


async def _run(tenant_id: UUID, sql: str, **params: Any) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(text(sql), params)


async def _one(tenant_id: UUID, sql: str, **params: Any) -> Any:
    async with tenant_session(tenant_id) as session:
        return (await session.execute(text(sql), params)).first()


async def _read(name: str, tenant_id: UUID, role: str = "owner", **args: Any) -> str:
    return await tools.run_read_tool(
        name,
        json.dumps(args),
        context=tools.ToolContext(tenant_id=tenant_id, role=role),
        registry=service._read_tool_registry("client"),
    )


# --- 1. the activity log ------------------------------------------------------------------


async def _refusals(tenant_id: UUID) -> dict[str, str]:
    async with tenant_session(tenant_id) as session:
        rows = await session.execute(
            text("SELECT tool, refusal_reason FROM copilot_actions WHERE status = 'refused'")
        )
        return {str(tool): str(reason) for tool, reason in rows.all()}


def _asked(tool: str, args: dict[str, Any]) -> chat.ToolCall:
    body = {"action": tool, "args": args, "because": _ask().question}
    return chat.ToolCall(
        id="c1", name=areas.do_name(areas.AREA_OF[tool]), arguments=json.dumps(body)
    )


@pytest.mark.parametrize(
    ("role", "tool", "args"),
    [
        # The role may not do it: one that runs at once, one that asks first.
        ("staff", "agent_create", json.loads(_create_args())),
        ("staff", "agent_publish", {"agent_id": str(uuid.uuid4())}),
        # Nothing of the account's has that id.
        ("owner", "campaign_pause", {"campaign_id": str(uuid.uuid4())}),
        ("owner", "lead_set_status", {"lead_id": str(uuid.uuid4()), "status": "lost"}),
    ],
)
async def test_a_refused_change_is_logged_in_the_owners_words(
    azure_only: None,  # noqa: F811  (the imported fixture, requested by name)
    monkeypatch: pytest.MonkeyPatch,
    role: str,
    tool: str,
    args: dict[str, Any],
) -> None:
    """The log is a screen: "do not offer it" and a tool's name are for the model."""
    tenant_id, _slug, token = await _make_tenant()
    _scripted(monkeypatch, [_turn(calls=(_asked(tool, args),)), _turn(content="I could not.")])
    principal = _principal(tenant_id, _user_of(token), role=role)
    async for _event in service.run_copilot(_ask(), principal=principal, seed="log"):
        pass
    said = (await _refusals(tenant_id))[tool]
    assert said and "`" not in said, said
    assert person_safe(said), said


async def test_an_approval_that_no_longer_applies_is_logged_in_the_owners_words() -> None:
    tenant_id, slug, token = await _make_tenant()
    campaign_id = uuid7()
    await _run(
        tenant_id,
        "INSERT INTO campaigns (id, tenant_id, agent_id, name, classification, status, "
        "concurrency, created_at, updated_at) SELECT :c, :t, id, 'Diwali', 'service', "
        "'running', 3, now(), now() FROM agents LIMIT 1",
        c=campaign_id,
        t=tenant_id,
    )
    staged = await _stage(tenant_id, token, "campaign_pause", {"campaign_id": str(campaign_id)})
    await _run(tenant_id, "UPDATE campaigns SET status = 'completed'")
    async with _client() as http:
        done = await http.post(
            f"/v1/copilot/approvals/{staged.action_id}/approve", headers=_headers(token, slug)
        )
        listed = await http.get("/v1/copilot/actions", headers=_headers(token, slug))
    assert done.json()["applied"] is False
    row = listed.json()["actions"][0]
    assert row["status"] == "refused"
    assert row["refusal_reason"] == done.json()["detail"]
    assert row["refusal_reason"].startswith("That campaign has finished")


# --- 2. the live state --------------------------------------------------------------------


async def test_a_failed_count_leaves_the_blockers_and_the_account_standing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Postgres refuses every later statement of a transaction one statement failed in, so
    without a savepoint a timed-out count made the whole block unavailable."""
    tenant_id, _slug, _token = await _make_tenant()
    monkeypatch.setattr(context, "_COUNTS_SQL", "SELECT 'calls', 'today', 1 / 0")
    async with tenant_session(tenant_id) as session:
        state = await context.read_live_state(session, tenant_id=tenant_id)
    assert state.counts is None
    assert state.blocker_rules is not None
    assert state.account is not None and not state.account_unreadable


# --- 3. numbers and calls at once ---------------------------------------------------------


def _restricting(monkeypatch: pytest.MonkeyPatch, blocked: tuple[str, str] | None) -> None:
    async def _blocked(*_a: Any, **_k: Any) -> tuple[str, str] | None:
        return blocked

    monkeypatch.setattr("apps.api.compliance.trial_access.trial_blocker", _blocked)


@pytest.mark.parametrize(
    ("trial", "sold_here", "says"),
    [
        (("trial_numbers_unavailable", "Add credit first."), True, "Add credit first."),
        (None, True, "bought on the Phone numbers screen"),
        (None, False, "presses Ask for a number"),
    ],
)
async def test_an_account_with_no_number_is_told_the_way_its_own_screen_offers(
    monkeypatch: pytest.MonkeyPatch,
    trial: tuple[str, str] | None,
    sold_here: bool,
    says: str,
) -> None:
    tenant_id, _slug, _token = await _make_tenant()
    _restricting(monkeypatch, trial)
    monkeypatch.setattr(engine_number_purchase, "clients_buy_numbers", lambda: sold_here)
    result = await _read("numbers_list", tenant_id)
    assert says in result, result
    if not sold_here:
        assert "bought" not in result


async def test_a_number_already_asked_for_is_not_offered_again() -> None:
    from apps.api.campaigns import new_numbers

    tenant_id, _slug, _token = await _make_tenant()
    async with tenant_session(tenant_id) as session:
        await new_numbers.start(session, tenant_id=tenant_id)
    result = await _read("numbers_list", tenant_id)
    assert "Moving to a new phone number" in result
    assert "Ask for a number" not in result


async def test_more_calls_at_once_is_answered_as_the_screen_offers_it() -> None:
    tenant_id, _slug, _token = await _make_tenant()
    await give_calevate_number(
        tenant_id, UUID(str((await _one(tenant_id, "SELECT id FROM agents LIMIT 1"))[0]))
    )
    most = call_lines.SELF_SERVE_LINES_MAX
    few = await _read("numbers_list", tenant_id)
    assert f"The owner adds a line, up to {most} at once" in few
    assert "Only Calevate changes this" not in few

    await _run(tenant_id, "UPDATE organizations SET call_lines = :n", n=most)
    full = await _read("numbers_list", tenant_id)
    assert "The owner adds a line" not in full
    assert f"more than {most} is asked for there" in full

    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO call_line_requests (id, tenant_id, lines_at_request, wanted_lines, "
                "status, created_at, updated_at) VALUES (:i, :t, :n, 9, 'open', now(), now())"
            ),
            {"i": uuid7(), "t": tenant_id, "n": most},
        )
        assert await call_line_requests.open_request_for(session, tenant_id=tenant_id) is not None
    waiting = await _read("numbers_list", tenant_id)
    assert "They have asked for 9; Calevate has not answered yet." in waiting


async def test_a_trial_is_told_it_has_one_call_at_a_time() -> None:
    tenant_id, _slug, _token = await _make_tenant()
    async with tenant_session(tenant_id) as session:
        said = await console_reads._more_lines(
            session, tenant_id, call_lines.CallLines(1, None, True, "platform")
        )
    assert said == call_lines.SELF_SERVE_REFUSALS["on_trial"]


def test_pip_does_not_say_it_buys_numbers() -> None:
    """No action buys one, so the area must not offer it."""
    assert "buy" not in areas.INTROS["numbers"][1].lower()
    assert not [t.name for t in write_tools.WRITE_TOOLS if "buy" in t.name]


# --- 4. the screens it names ----------------------------------------------------------------


#: "on the Leads & hours screen", "opens from the Do not call screen".
_NAMED_SCREEN = re.compile(r"\bthe ([A-Z][\w&'-]*(?: [\w&'-]+){0,4}?) screen\b")


def _sentences(path: Path) -> list[tuple[int, str]]:
    """Every string in a module that is not a docstring, with its line."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        and node.body
        and isinstance(node.body[0], ast.Expr)
    }
    return [
        (node.lineno, node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstrings
    ]


def test_every_screen_pip_names_is_one_the_console_has() -> None:
    """A receipt says where the result is, and a person looks for that name in the sidebar:
    a screen renamed in `clientNav.ts` and not here sends them to one that does not exist."""
    known = {screen.name for screen in CLIENT_SCREENS} | {s.name for s in ADMIN_SCREENS}
    wrong = [
        f"{path.name}:{line} {named}"
        for path in sorted(Path(areas.__file__).parent.glob("*.py"))
        if not path.name.endswith("_test.py")
        for line, said in _sentences(path)
        for named in _NAMED_SCREEN.findall(said)
        if named not in known and not named.startswith("LIVE BUSINESS STATE")
    ]
    assert wrong == []


# --- 5. complaints and landlines ----------------------------------------------------------


async def _complaint(tenant_id: UUID, *, status: str, to: str = "+919812345678") -> None:
    at = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)
    await _run(
        tenant_id,
        "INSERT INTO carrier_complaints (id, tenant_id, carrier, reference_id, status, "
        "from_e164, to_e164, registered_at, changed_at, proof_due_at, created_at, updated_at) "
        "VALUES (:i, :t, 'plivo', :r, :s, '+914012345678', :to, :at, :at, :due, now(), now())",
        i=uuid7(),
        t=tenant_id,
        r=f"PUCC-{uuid.uuid4().hex[:10]}",
        s=status,
        to=to,
        at=at,
        due=at + timedelta(days=7),
    )


async def test_complaints_about_calls_are_counted_with_the_first_deadline() -> None:
    tenant_id, _slug, _token = await _make_tenant()
    other, _s, _t = await _make_tenant()
    assert "Complaints about calls" not in await _read("verification_status", tenant_id)

    await _complaint(tenant_id, status="accepted")
    closed = await _read("verification_status", tenant_id)
    assert "Complaints about calls: 1, none waiting for proof." in closed

    await _complaint(tenant_id, status="open")
    owed = await _read("verification_status", tenant_id)
    assert "Complaints about calls: 2, 1 waiting for proof" in owed
    assert "the first due by 2026-12-08" in owed
    assert "+919812345678" not in owed
    assert "Complaints about calls" not in await _read("verification_status", other)


async def test_a_role_the_do_not_call_screen_refuses_reads_no_complaint() -> None:
    tenant_id, _slug, _token = await _make_tenant()
    await _complaint(tenant_id, status="open")
    async with tenant_session(tenant_id) as session:
        assert await console_reads._complaint_lines(session, None) == []
        assert await console_reads._complaint_lines(session, "owner")


async def test_a_campaigns_landlines_are_named_only_while_the_check_is_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, _slug, _token = await _make_tenant()
    campaign_id = uuid7()
    await _run(
        tenant_id,
        "INSERT INTO campaigns (id, tenant_id, agent_id, name, classification, status, "
        "concurrency, created_at, updated_at) SELECT :c, :t, id, 'Diwali', 'service', "
        "'draft', 3, now(), now() FROM agents LIMIT 1",
        c=campaign_id,
        t=tenant_id,
    )
    phone = f"+9140{uuid.uuid4().int % 10**8:08d}"
    await _run(
        tenant_id,
        "INSERT INTO campaign_contacts (id, tenant_id, campaign_id, phone_e164, created_at, "
        "updated_at) VALUES (:i, :t, :c, :p, now(), now())",
        i=uuid7(),
        t=tenant_id,
        c=campaign_id,
        p=phone,
    )
    monkeypatch.setattr(get_settings(), "plivo_lookup_on", True)
    asked = {"campaign_id": str(campaign_id)}
    assert "landlines" not in await _read("campaign_detail", tenant_id, **asked)
    await line_types.remember(tenant_id, phone, line_types.LANDLINE)
    named = await _read("campaign_detail", tenant_id, **asked)
    assert "1 of the people to call are on landlines" in named
    monkeypatch.setattr(get_settings(), "plivo_lookup_on", False)
    assert "landlines" not in await _read("campaign_detail", tenant_id, **asked)


# --- 6. the operator's diagnosis ------------------------------------------------------------


async def _platform(
    *, waiting: bool = False, min_revision: str | None = None, failing: str | None = None
) -> dict[str, diagnostics.Check]:
    """The platform's checks with an old message or a failing engine in place, all rolled
    back afterwards."""
    async with untenanted_session() as session:
        await session.execute(text("DELETE FROM platform_engine_health"))
        await session.execute(
            text(
                "DELETE FROM outbox_messages WHERE status = 'pending' "
                "AND created_at < now() - CAST(:stalled AS interval)"
            ),
            {"stalled": STALLED_AFTER},
        )
        if waiting:
            await session.execute(
                text(
                    "INSERT INTO outbox_messages (id, job, payload, status, min_revision, "
                    "created_at, updated_at) VALUES (:i, 'notify', '{}'::jsonb, 'pending', :m, "
                    "now() - interval '3 days', now())"
                ),
                {"i": uuid7(), "m": min_revision},
            )
        if failing is not None:
            await session.execute(
                text(
                    "INSERT INTO platform_engine_health (engine, bucket_start, server_errors, "
                    "unreachable) VALUES (:e, date_trunc('minute', now()), 4, 0)"
                ),
                {"e": failing},
            )
        found = await diagnostics.platform_checks(session, uuid7())
        await session.rollback()
    return {check.key: check for check in found}


async def test_a_message_waiting_for_a_release_is_not_the_cause() -> None:
    """The platform's checks come first, so a held message read as stuck became the cause of
    every diagnosis an operator asked for."""
    held = await _platform(waiting=True, min_revision="not-in-this-image")
    assert held["outbox"].status == "ok"
    stuck = await _platform(waiting=True)
    assert stuck["outbox"].status == "problem"
    assert stuck["outbox"].detail.startswith("1 message(s)")


async def test_only_the_engine_in_use_can_be_the_failing_one() -> None:
    in_use = get_settings().engine
    other = "bolna" if in_use != "bolna" else "pipecat"
    assert (await _platform(failing=other))["vendor"].status == "ok"
    assert (await _platform(failing=in_use))["vendor"].status == "problem"

"""The go-live guide names the real reason each step waits (e2e audit OB-1, OB-2, OB-8, OB-10).

`GoLive.current` decides which step the owner reads, so it is driven here without a database;
the number step's states are `go_live_asked_number_test.py`'s. The route and its reads are
covered in `go_live_test.py`.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from apps.api.go_live.guide import GoLive, GuideMarker


def _guide(**overrides: Any) -> GoLive:
    fields: dict[str, Any] = {
        "marker": GuideMarker(owed_at=datetime.now(UTC), finished_at=None, dismissed_at=None),
        "verify": "done",
        "agreements": "done",
        "pledge": "done",
        "number": "ask",
        "numbers": 0,
        "switch_on": "todo",
        "live_agents": 0,
    }
    fields.update(overrides)
    return GoLive(**fields)


def test_the_business_check_comes_before_the_number() -> None:
    assert _guide(verify="todo").current == "verify"
    assert _guide().current == "number"


def test_unaccepted_agreements_hold_the_first_step() -> None:
    """Publishing refuses without them, so the guide must not move on to Switch it on."""
    assert _guide(agreements="todo").current == "verify"


def test_the_pledge_never_holds_the_guide() -> None:
    """It gates outgoing calls only; an agent that only answers needs no pledge."""
    assert _guide(pledge="todo", number="done").current == "switch_on"


@pytest.mark.rls
async def test_a_line_whose_agent_is_under_the_compliance_silence_is_not_switched_on() -> None:
    """The compliance silence unbinds the line's numbers (`route_line_numbers`), so the guide
    must not read Switch it on as done while that number rings nobody."""
    from apps.api.agents import service as agents_service
    from apps.api.db.session import tenant_session
    from apps.api.go_live.guide import read_go_live
    from apps.api.inbound.publish import put_line_live
    from tests.agent_lifecycle_test import _fresh_engine, _number
    from tests.inbound_lines_test import _attach, _line, _live_agent

    engine = _fresh_engine()
    tenant_id, agent_id, _ = await _live_agent()
    number_id = await _number(tenant_id, agent_id, ref="num_guide_truth_1")
    line_id = await _line(tenant_id, agent_id)
    await _attach(tenant_id, line_id, number_id)
    await put_line_live(tenant_id=tenant_id, line_id=line_id)
    async with tenant_session(tenant_id) as session:
        assert (await read_go_live(session, tenant_id=tenant_id)).switch_on == "done"
        await agents_service.reconcile_inbound_truthful_answer(
            session, engine, tenant_id=tenant_id, agent_id=agent_id, truthful_answer_applied=False
        )
    assert engine.inbound_agent_for("num_guide_truth_1") is None
    async with tenant_session(tenant_id) as session:
        guide = await read_go_live(session, tenant_id=tenant_id)
    assert guide.switch_on == "todo", "a silenced line was counted as answering"
    assert guide.live_lines == 0


@pytest.mark.rls
async def test_an_account_without_lines_whose_only_agent_is_silenced_is_not_switched_on() -> None:
    from apps.api.agents import service as agents_service
    from apps.api.db.session import tenant_session
    from apps.api.go_live.guide import read_go_live
    from tests.agent_lifecycle_test import _fresh_engine
    from tests.inbound_lines_test import _live_agent

    engine = _fresh_engine()
    tenant_id, agent_id, _ = await _live_agent()
    async with tenant_session(tenant_id) as session:
        assert (await read_go_live(session, tenant_id=tenant_id)).switch_on == "done"
        await agents_service.reconcile_inbound_truthful_answer(
            session, engine, tenant_id=tenant_id, agent_id=agent_id, truthful_answer_applied=False
        )
    async with tenant_session(tenant_id) as session:
        guide = await read_go_live(session, tenant_id=tenant_id)
    assert guide.switch_on == "todo", "a silenced agent was counted as answering"

"""A forwarded call is marked so, and an in-call action from an unexpected address is served
with one alarm (D-743).

SHARED DATABASE DISCIPLINE: every row is minted here and every assertion is scoped to it.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from apps.api.core.settings import get_settings
from apps.api.crm.service import get_call
from apps.api.db.session import tenant_session
from apps.api.worker import engine_actions
from apps.workers import pipeline
from calevate_shared.engine import ExecutionSnapshot
from starlette.requests import Request
from tests.smoke_pipeline_test import _seed_tenant

KNOWN = "34.47.220.98"


@pytest.fixture
def known_source(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "bolna_webhook_source_ips", KNOWN)


async def test_a_forwarded_call_is_marked_on_its_row_and_shown_as_forwarded() -> None:
    """The row says the call was forwarded, a later event that does not name the forward
    keeps the mark, and the call page reads it to say why there is no recording."""
    tenant_id, agent_id = await _seed_tenant(f"fwdrow_{uuid.uuid4().hex[:10]}")
    now = datetime.now(UTC)
    snapshot = ExecutionSnapshot(
        engine_call_id=f"fwd_{uuid.uuid4().hex}",
        direction="inbound",
        status="completed",
        raw_status="completed",
        terminal=True,
        billable_ready=True,
        started_at=now - timedelta(seconds=40),
        ended_at=now,
        duration_s=40,
        forwarded=True,
    )
    call_id = await pipeline._upsert_call(tenant_id, agent_id, snapshot, None)
    later = snapshot.model_copy(update={"forwarded": False})
    assert await pipeline._upsert_call(tenant_id, agent_id, later, None) == call_id
    async with tenant_session(tenant_id) as session:
        detail = await get_call(session, call_id)
    assert detail.forwarded_to_phone is True and detail.has_recording is False


# --- the soft source-address check -------------------------------------------------------


def _request() -> Request:
    return Request({"type": "http", "headers": [], "client": ("10.0.0.1", 1)})


def test_an_unexpected_source_is_served_and_alarmed_once_a_known_one_is_quiet(
    known_source: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    raised: list[str] = []
    monkeypatch.setattr(engine_actions, "alert", lambda _s, code, **_k: raised.append(code))
    route = engine_actions.ActionRoute(tenant_id=uuid.uuid4(), agent_id=uuid.uuid4())
    monkeypatch.setattr(engine_actions, "client_request_ip", lambda _r: KNOWN)
    engine_actions.note_action_source(_request(), "bolna", route)
    assert raised == []
    monkeypatch.setattr(engine_actions, "client_request_ip", lambda _r: "203.0.113.9")
    engine_actions.note_action_source(_request(), "bolna", route)
    assert raised == ["engine_action_source_unexpected"]
    # An address the edge cannot vouch for is not compared.
    monkeypatch.setattr(engine_actions, "client_request_ip", lambda _r: None)
    engine_actions.note_action_source(_request(), "bolna", route)
    assert raised == ["engine_action_source_unexpected"]


def test_the_list_comes_from_the_live_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    raised: list[str] = []
    monkeypatch.setattr(engine_actions, "alert", lambda _s, code, **_k: raised.append(code))
    monkeypatch.setattr(get_settings(), "bolna_webhook_source_ips", f"{KNOWN}, 203.0.113.9")
    monkeypatch.setattr(engine_actions, "client_request_ip", lambda _r: "203.0.113.9")
    route = engine_actions.ActionRoute(tenant_id=uuid.uuid4(), agent_id=uuid.uuid4())
    engine_actions.note_action_source(_request(), "bolna", route)
    assert raised == []

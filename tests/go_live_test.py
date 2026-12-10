"""After the first payment (D-859): the owner is guided through going live, and test calls go
on, capped per day, from the client's own number once it holds one.

* A paid test call is marked, capped per day, and rings from the client's own number once the
  agent holds one; the dashboard panel says so without trial copy.
* A refund or dispute on a paid account alarms and reverses nothing.
* The guide's marker and its rows are the tenant's own (RLS).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID

import httpx
import pytest
from apps.api.agents import trial_calls as trial_calls_module
from apps.api.agents import trial_panel as trial_panel_module
from apps.api.agents.service import holds_a_number
from apps.api.agents.trial_calls import place_trial_call
from apps.api.agents.trial_panel import read_trial_panel
from apps.api.billing import first_payment
from apps.api.compliance import service as compliance_service
from apps.api.core.context import Principal
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.main import app
from sqlalchemy import text
from tests.conftest import fund_wallet
from tests.engine_choice_test import (  # noqa: F401 - pytest fixtures
    _agent,
    _clear,
    _set_columns,
    attested,
    no_webhook,
)
from tests.hosted_voice_fakes import CatalogueRows, HostingEngine, selected

pytestmark = [pytest.mark.rls]


# --- helpers -----------------------------------------------------------------------------


@pytest.fixture
def alarms(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, str]]]:
    raised: list[tuple[str, dict[str, str]]] = []

    def _alert(stage: str, code: str, *, detail: str | None = None, **ids: str) -> None:
        raised.append((code, ids))

    monkeypatch.setattr(first_payment, "alert", _alert)
    return raised


async def _paid_client(hosted_rows: CatalogueRows) -> tuple[UUID, UUID, str]:
    """A paying client, and one hosted voice."""
    tenant_id, agent_id = await _agent()
    voice = await _clear(hosted_rows)
    await _set_columns(tenant_id, agent_id, voice, None)
    await fund_wallet(UUID(str(tenant_id)))
    return UUID(str(tenant_id)), UUID(str(agent_id)), voice


# --- paid test calls ---------------------------------------------------------------------


@pytest.fixture
def paid_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(compliance_service, "within_calling_hours", lambda *a, **k: True)
    monkeypatch.setattr(trial_calls_module, "TRIAL_CALL_ENGINES", frozenset({"fake"}))
    # The platform-wide line count is another suite's subject; calls other tests left
    # queued in the shared database must not fill it here.
    from apps.api.agents import service as agents_service

    monkeypatch.setattr(agents_service, "engine_concurrency_cap", lambda *a: None)


def _owner(tenant_id: UUID) -> Principal:
    return Principal(realm="client", user_id=uuid.uuid4(), tenant_id=tenant_id, role="owner")


async def _test_call(tenant_id: UUID, agent_id: UUID) -> Any:
    async with tenant_session(tenant_id) as session:
        return await place_trial_call(
            session,
            principal=_owner(tenant_id),
            agent_id=agent_id,
            number="9876543210",
            idempotency_key=str(uuid.uuid4()),
        )


async def _own_number(tenant_id: UUID, agent_id: UUID | None) -> None:
    digits = f"9180{uuid.uuid4().int % 10**8:08d}"
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO phone_numbers (id, tenant_id, agent_id, e164, series, provider, "
                "direction, dlt_status, engine_number_ref, engine_owned, created_at, "
                "updated_at) VALUES (:id, :tid, :aid, :e164, 'standard', 'bolna', "
                "'both', 'pending', :ref, true, now(), now())"
            ),
            {
                "id": uuid7(),
                "tid": tenant_id,
                "aid": agent_id,
                "e164": f"+{digits}",
                "ref": digits,
            },
        )


@contextmanager
def _dialling(engine: HostingEngine) -> Iterator[None]:
    with selected(engine):
        yield


@pytest.fixture
def shared_line(monkeypatch: pytest.MonkeyPatch) -> None:
    """The shared test number set."""
    monkeypatch.setattr(get_settings(), "trial_caller_number", "+918045678901")


async def _calls(tenant_id: UUID) -> list[tuple[bool, bool]]:
    """Each call's (trial_call, paid_test_call), oldest first; the calls are then ended, so
    the platform's one trial line is free for the next test."""
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text("SELECT trial_call, paid_test_call FROM calls ORDER BY created_at, id")
            )
        ).all()
        await session.execute(text("UPDATE calls SET status = 'completed'"))
    return [(bool(r[0]), bool(r[1])) for r in rows]


async def test_with_its_own_number_a_paid_test_call_leaves_the_shared_line(
    attested: set[str],  # noqa: F811
    no_webhook: None,  # noqa: F811
    hosted_rows: CatalogueRows,
    paid_calls: None,
    shared_line: None,
) -> None:
    tenant_id, agent_id, _voice = await _paid_client(hosted_rows)
    engine = HostingEngine()
    with _dialling(engine):
        async with tenant_session(tenant_id) as session:
            from apps.api.agents.service import publish_agent

            await publish_agent(session, tenant_id=tenant_id, agent_id=agent_id)
        before = await _test_call(tenant_id, agent_id)
        await _calls(tenant_id)  # over, so the same phone may be rung again
        await _own_number(tenant_id, agent_id)
        placed = await _test_call(tenant_id, agent_id)
    assert before.status == "queued" and placed.status == "queued", (before, placed)
    assert await _calls(tenant_id) == [(True, True), (False, True)], (
        "the second rang from the client's own number, billed like any call"
    )


async def test_paid_test_calls_stop_at_the_daily_cap(
    attested: set[str],  # noqa: F811
    no_webhook: None,  # noqa: F811
    hosted_rows: CatalogueRows,
    paid_calls: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, agent_id, _voice = await _paid_client(hosted_rows)
    monkeypatch.setattr(get_settings(), "paid_test_daily_call_cap", 1)
    engine = HostingEngine()
    with _dialling(engine):
        async with tenant_session(tenant_id) as session:
            from apps.api.agents.service import publish_agent

            await publish_agent(session, tenant_id=tenant_id, agent_id=agent_id)
        await _own_number(tenant_id, agent_id)
        first = await _test_call(tenant_id, agent_id)
        await _calls(tenant_id)  # over, so the same phone may be rung again
        second = await _test_call(tenant_id, agent_id)
    assert first.status == "queued"
    assert (second.status, second.blocked_rule) == ("blocked", "paid_test_daily_cap")


async def test_the_dashboard_panel_shows_paid_test_calls_without_trial_copy(
    hosted_rows: CatalogueRows, paid_calls: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "trial_caller_number", "+918000000001")
    tenant_id, _agent_id, _voice = await _paid_client(hosted_rows)
    async with tenant_session(tenant_id) as session:
        panel = await read_trial_panel(session, tenant_id=tenant_id)
    assert panel.on_trial is False and panel.paid_test_calls is True
    assert panel.can_call is True and panel.blocked_reason is None
    assert panel.shared_line is True and panel.needs_number is False
    assert (panel.days_remaining, panel.free_minutes, panel.answering_locked_reason) == (
        None,
        None,
        None,
    )


async def test_a_paid_account_with_no_number_and_no_shared_line_is_asked_to_get_one(
    hosted_rows: CatalogueRows, paid_calls: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Founder, 4 Nov 2026: once the shared number was given to a client, the box still
    offered "3 minutes shared" to an account with no number of its own."""
    monkeypatch.setattr(get_settings(), "trial_caller_number", None)
    tenant_id, _agent_id, _voice = await _paid_client(hosted_rows)
    async with tenant_session(tenant_id) as session:
        panel = await read_trial_panel(session, tenant_id=tenant_id)
    assert (panel.shared_line, panel.needs_number, panel.can_call) == (False, True, False)
    assert panel.blocked_reason == trial_panel_module.NEEDS_NUMBER_REASON
    assert panel.blocked_rule == trial_panel_module.NEEDS_NUMBER_RULE


@pytest.mark.parametrize(
    ("direction", "status", "numbers", "holds"),
    [
        ("inbound", "live", ["918040000001"], True),
        ("outbound", "live", ["918040000001"], True),
        ("outbound", "live", [], False),
        ("outbound", "draft", ["918040000001"], False),
    ],
)
def test_a_live_agent_with_a_number_rings_from_it(
    direction: str, status: str, numbers: list[str], holds: bool
) -> None:
    assert (
        holds_a_number(
            status=status, direction=direction, engine_agent_ref="ag_1", number_refs=list(numbers)
        )
        is holds
    )


# --- money taken back ---------------------------------------------------------------------


async def test_a_refund_on_a_paid_account_alarms_and_reverses_nothing(
    hosted_rows: CatalogueRows, alarms: list[tuple[str, dict[str, str]]]
) -> None:
    from apps.api.billing.payments import RefundEvent, credit_refund

    tenant_id, _agent_id, _voice = await _paid_client(hosted_rows)
    from decimal import Decimal

    async with tenant_session(tenant_id) as session:
        await credit_refund(
            session,
            refund=RefundEvent(
                refund_id="rfnd_d859",
                payment_id="pay_d859",
                tenant_id=tenant_id,
                amount_inr=Decimal("100.00"),
                currency="INR",
            ),
        )
        paid = await first_payment.has_paid(session, tenant_id=tenant_id)
    assert paid, "a refund does not unpay an account"
    [(code, ids)] = alarms
    assert code == "paid_account_payment_reversed"
    assert ids == {
        "tenant_id": str(tenant_id),
        "payment_ref": "pay_d859",
        "reversal_ref": "rfnd_d859",
    }


async def test_a_reversal_on_an_unpaid_account_is_not_an_alarm(
    alarms: list[tuple[str, dict[str, str]]],
) -> None:
    tenant_id, _agent_id = await _agent()
    async with tenant_session(tenant_id) as session:
        assert not await first_payment.alert_payment_reversed(
            session,
            tenant_id=UUID(str(tenant_id)),
            kind="dispute",
            payment_ref="p",
            reversal_ref="d",
        )
    assert alarms == []


# --- the guide ----------------------------------------------------------------------------


async def _owner_headers(tenant_id: UUID) -> dict[str, str]:
    user_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, created_at, updated_at) "
                "VALUES (:i, :e, now(), now())"
            ),
            {"i": user_id, "e": f"{user_id}@example.com"},
        )
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO memberships (id, tenant_id, user_id, role, created_at, updated_at) "
                "VALUES (:i, :t, :u, 'owner', now(), now())"
            ),
            {"i": uuid.uuid4(), "t": tenant_id, "u": user_id},
        )
    return {"Authorization": f"Bearer dev:client:{user_id}"}


async def test_the_first_payment_owes_the_guide_until_it_is_put_aside() -> None:
    tenant_id, _agent_id = await _agent()
    tenant = UUID(str(tenant_id))
    from decimal import Decimal

    from apps.api.billing.service import record_entry

    async with tenant_session(tenant) as session:
        await record_entry(
            session, tenant_id=tenant, delta=Decimal("500.00"), reason="topup", ref="pay_guide"
        )
        assert await first_payment.on_payment_credited(
            session, tenant_id=tenant, amount_inr=Decimal("500.00"), via="wallet_topup"
        )
    headers = await _owner_headers(tenant)
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api")
    async with client as http:
        read = await http.get("/v1/go-live", headers=headers)
        assert read.status_code == 200, read.text
        body = read.json()
        assert body["due"] is True and body["current"] == "number"
        assert not any(name in read.text for name in ("Bolna", "Cartesia", "Sarvam"))
        aside = await http.post("/v1/go-live/dismiss", headers=headers)
    assert aside.status_code == 200
    assert aside.json()["due"] is False and aside.json()["dismissed_at"] is not None


async def test_another_tenant_reads_zero_rows() -> None:
    mine, mine_agent = await _agent()
    theirs, _ = await _agent()
    async with tenant_session(mine) as session:
        await session.execute(
            text(
                "INSERT INTO agent_workspace_moves (id, tenant_id, agent_id, workspace_id) "
                "VALUES (:i, :t, :a, 'org_x')"
            ),
            {"i": uuid7(), "t": mine, "a": mine_agent},
        )
        await session.execute(
            text("INSERT INTO go_live_guides (id, tenant_id, owed_at) VALUES (:i, :t, now())"),
            {"i": uuid7(), "t": mine},
        )
    async with tenant_session(theirs) as session:
        for table in ("agent_workspace_moves", "go_live_guides"):
            assert (await session.execute(text(f"SELECT count(*) FROM {table}"))).scalar() == 0
    with pytest.raises(Exception, match="row-level security"):
        async with tenant_session(theirs) as session:
            await session.execute(
                text("INSERT INTO go_live_guides (id, tenant_id, owed_at) VALUES (:i, :t, now())"),
                {"i": uuid7(), "t": mine},
            )

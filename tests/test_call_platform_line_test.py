"""End call for a test call rung from the shared trial number.

The own-line test read only the client's own number records, and the trial number is recorded
against no client, so a Bolna test call from it showed no End button even when the number is
on our own carrier account.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import pytest
from apps.api.campaigns.workspace_routes import OWN_LINE_SQL, platform_line_digits
from apps.api.campaigns.workspace_routes import test_call_items as call_items
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.engine.bolna import BolnaEngine
from calevate_shared.engine import ProvisionedNumber
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist

TRIAL = "+919000011223"


def _plivo_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "engine", "pipecat")
    monkeypatch.setattr(get_settings(), "bolna_telephony_provider", "plivo")
    monkeypatch.setattr(get_settings(), "plivo_auth_id", "MATEST")
    monkeypatch.setattr(get_settings(), "plivo_auth_token", "t" * 40)


def _bolna_holds(monkeypatch: pytest.MonkeyPatch, *, rented: bool | None) -> list[int]:
    asked: list[int] = []

    async def listed(_self: Any) -> Sequence[ProvisionedNumber]:
        asked.append(1)
        return [ProvisionedNumber(e164=TRIAL, provider="plivo", engine_owned=rented)]

    monkeypatch.setattr(BolnaEngine, "list_engine_numbers", listed)
    return asked


def _row(*, status: str = "in_progress", line: str | None = TRIAL) -> tuple[Any, ...]:
    return (uuid.uuid4(), datetime.now(UTC), status, None, False, "bolna:e-1", None, line)


async def test_a_call_from_the_trial_number_on_our_own_account_can_be_ended(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _plivo_ready(monkeypatch)
    asked = _bolna_holds(monkeypatch, rented=False)
    items = await call_items([_row(), _row()])
    assert [item.can_end for item in items] == [True, True]
    assert len(asked) == 1, "the engine is asked once per listing"


@pytest.mark.parametrize("rented", [True, None])
async def test_a_trial_number_the_engine_rents_or_does_not_describe_is_not_ours(
    monkeypatch: pytest.MonkeyPatch, rented: bool | None
) -> None:
    _plivo_ready(monkeypatch)
    _bolna_holds(monkeypatch, rented=rented)
    assert [item.can_end for item in await call_items([_row()])] == [False]


async def test_a_call_over_or_not_from_a_platform_line_asks_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _plivo_ready(monkeypatch)
    asked = _bolna_holds(monkeypatch, rented=False)
    items = await call_items([_row(status="completed"), _row(line=None)])
    assert [item.can_end for item in items] == [False, False]
    assert asked == []


@pytest.mark.parametrize(("rented", "can_end"), [(False, True), (True, False)])
async def test_a_call_from_a_clients_number_on_our_own_account_can_be_ended(
    monkeypatch: pytest.MonkeyPatch, rented: bool, can_end: bool
) -> None:
    """Such a number is recorded under the voice platform, so its carrier is the platform's to
    say, as for the trial number."""
    _plivo_ready(monkeypatch)
    asked = _bolna_holds(monkeypatch, rented=rented)
    items = await call_items([(*_row()[:6], "bolna", TRIAL)])
    assert [item.can_end for item in items] == [can_end]
    assert len(asked) == 1


async def test_the_listing_names_a_call_rung_from_the_trial_number(platform_line: Any) -> None:
    created = await create_org_with_receptionist(
        name="Trial Line Clinic",
        slug=f"tl-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    tenant_id, agent_id = uuid.UUID(str(created["id"])), uuid.UUID(str(created["agent_id"]))
    await platform_line("trial_caller_number", TRIAL)
    brought = f"+9180{uuid.uuid4().int % 10**8:08d}"
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO phone_numbers (id, tenant_id, e164, series, provider, direction, "
                "engine_number_ref, engine_owned, created_at, updated_at) VALUES (:id, :t, :e, "
                "'standard', 'bolna', 'both', :r, false, now(), now())"
            ),
            {"id": uuid.uuid4(), "t": tenant_id, "e": brought, "r": f"bolna:{uuid.uuid4()}"},
        )
        ids = []
        for caller in (TRIAL, "+919000099887", brought):
            call_id = uuid.uuid4()
            ids.append(call_id)
            await session.execute(
                text(
                    "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, "
                    "status, from_e164, to_e164, trial_call, created_at, updated_at) VALUES "
                    "(:id, :t, :a, :ec, 'outbound', 'completed', :f, '+919876500000', true, "
                    "now(), now())"
                ),
                {"id": call_id, "t": tenant_id, "a": agent_id, "ec": f"ex-{call_id}", "f": caller},
            )
        rows = (
            await session.execute(
                text(f"SELECT k.id, {OWN_LINE_SQL} FROM calls k WHERE k.id = ANY(:ids)"),
                {"ids": ids, "platform_lines": await platform_line_digits(session)},
            )
        ).all()
    lines = {row[0]: row[2] for row in rows}
    assert lines == {ids[0]: TRIAL, ids[1]: None, ids[2]: brought}
    assert {row[0]: row[1] for row in rows} == {ids[0]: None, ids[1]: None, ids[2]: "bolna"}

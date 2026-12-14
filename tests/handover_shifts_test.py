"""Who takes a handed-over call, on a platform that holds the number itself.

A shift that ends must stop ringing the person who left within minutes, and it is nobody's change
to be alarmed about. A number somebody did change still is.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio
from apps.api.agents.business_hours import DAYS
from apps.api.agents.reconciliation import DriftCandidate
from apps.api.billing.plans import IST
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session
from apps.api.engine.fake import FakeEngine
from apps.workers import engine_reconciliation, handover_shifts
from calevate_shared.engine import AgentConfig, EngineAgentRef
from sqlalchemy import text
from tests.conftest import INSERT_HANDOFF_MEMBER_SQL
from tests.engine_drift_reconciliation_test import _engine, _only, _published_agent

pytestmark = [pytest.mark.rls, pytest.mark.asyncio]

DAY, NIGHT = "+919876500001", "+919876500002"


class _Holds(FakeEngine):
    """Keeps one hand-over number per agent from save to save, as Bolna does."""

    def __init__(self) -> None:
        super().__init__()
        self.rings: dict[str, str | None] = {}
        self.also_moved: list[str] = []
        self.broken = False

    async def settings_drift(self, ref: EngineAgentRef, cfg: AgentConfig) -> list[str]:
        wanted = cfg.handoff.destination_e164 if cfg.handoff else None
        return [*(["hand_over"] if self.rings.get(ref) != wanted else []), *self.also_moved]

    async def repair_settings(
        self, ref: EngineAgentRef, cfg: AgentConfig, drifted: Sequence[str]
    ) -> None:
        if self.broken:
            raise ProblemError(kind="dependency", code="engine_unreachable", title="N", detail="N")
        self.rings[ref] = cfg.handoff.destination_e164 if cfg.handoff else None
        self.also_moved = []


class Desk:
    def __init__(self, engine: _Holds, tenant_id: uuid.UUID, agent_id: uuid.UUID, ref: str) -> None:
        self.engine, self.tenant_id, self.agent_id, self.ref = engine, tenant_id, agent_id, ref

    async def shift_ended(self, ago: timedelta, *, then: str | None = NIGHT) -> None:
        """The day person left `ago`, and `then` took over; the platform still rings the first."""
        now = datetime.now(UTC).astimezone(IST)
        at = now - ago
        windows = {DAY: (now - timedelta(hours=9), at)}
        if then is not None:
            windows[then] = (at, now + timedelta(hours=9))
        async with tenant_session(self.tenant_id) as session:
            for position, (phone, (opens, closes)) in enumerate(windows.items()):
                member = uuid.uuid4()
                await session.execute(
                    text(INSERT_HANDOFF_MEMBER_SQL),
                    {
                        "id": member,
                        "tid": self.tenant_id,
                        "aid": self.agent_id,
                        "label": f"Person {position}",
                        "phone": phone,
                        "pos": position,
                    },
                )
                day = {"opens": f"{opens:%H:%M}", "closes": f"{closes:%H:%M}"}
                await session.execute(
                    text(
                        "UPDATE agent_handoff_members SET hours = CAST(:h AS jsonb) WHERE id = :id"
                    ),
                    {"h": json.dumps(dict.fromkeys(DAYS, day)), "id": member},
                )
            await session.execute(
                text("UPDATE agents SET handoff_enabled = true WHERE id = :a"),
                {"a": self.agent_id},
            )
        self.engine.rings[self.ref] = DAY

    async def sweep(self) -> bool:
        return await engine_reconciliation.reconcile_settings(
            "fake", DriftCandidate(self.tenant_id, self.agent_id, self.ref, None)
        )


@pytest_asyncio.fixture
async def desk() -> AsyncIterator[Desk]:
    engine = _Holds()
    tenant_id, agent_id, ref = await _published_agent(engine)
    await _only(ref)
    with _engine(engine):
        yield Desk(engine, tenant_id, agent_id, ref)


@pytest.fixture
def raised(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []

    def alert(_stage: str, code: str, *, detail: str, **_kw: Any) -> None:
        found.append((code, detail))

    monkeypatch.setattr(engine_reconciliation, "alert", alert)
    return found


@pytest.mark.parametrize("then", [NIGHT, None])
async def test_a_shift_change_reaches_the_platform_and_is_no_alarm(
    desk: Desk, raised: list[tuple[str, str]], then: str | None
) -> None:
    await desk.shift_ended(timedelta(minutes=3), then=then)
    assert await handover_shifts.push_handover_shifts({}) == "pushed=1 failed=0"
    assert desk.engine.rings[desk.ref] == then
    # The next run still sees the change and finds nothing to do.
    assert await handover_shifts.push_handover_shifts({}) == "pushed=0 failed=0"
    assert raised == []


async def test_a_change_the_push_missed_is_put_right_by_the_sweep_without_an_alarm(
    desk: Desk, raised: list[tuple[str, str]]
) -> None:
    await desk.shift_ended(timedelta(minutes=40))
    assert await handover_shifts.push_handover_shifts({}) == "pushed=0 failed=0"
    assert await desk.sweep()
    assert desk.engine.rings[desk.ref] == NIGHT and raised == []


async def test_a_number_somebody_changed_is_still_an_alarm(
    desk: Desk, raised: list[tuple[str, str]]
) -> None:
    await desk.shift_ended(timedelta(hours=3))
    assert await desk.sweep()
    assert [code for code, _detail in raised] == ["engine_agent_settings_repaired"]
    assert "hand_over" in raised[0][1]


async def test_another_setting_moved_at_a_shift_change_is_the_only_one_named(
    desk: Desk, raised: list[tuple[str, str]]
) -> None:
    await desk.shift_ended(timedelta(minutes=3))
    desk.engine.also_moved = ["voice"]
    assert await desk.sweep()
    ((code, detail),) = raised
    assert code == "engine_agent_settings_repaired"
    assert "voice" in detail and "hand_over" not in detail


async def test_a_shift_change_the_platform_refuses_is_an_alarm(
    desk: Desk, raised: list[tuple[str, str]]
) -> None:
    """The person who left is still being rung."""
    await desk.shift_ended(timedelta(minutes=3))
    desk.engine.broken = True
    assert await handover_shifts.push_handover_shifts({}) == "pushed=0 failed=0"
    ((code, detail),) = raised
    assert code == "engine_agent_settings_drifted" and "hand_over" in detail
    desk.engine.broken = False
    assert await handover_shifts.push_handover_shifts({}) == "pushed=1 failed=0"


async def test_one_accounts_fault_is_counted_and_left_for_the_next_run(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await desk.shift_ended(timedelta(minutes=3))

    async def breaks(*_a: Any) -> bool:
        raise RuntimeError("a fault of ours")

    monkeypatch.setattr(handover_shifts, "reconcile_settings", breaks)
    assert await handover_shifts.push_handover_shifts({}) == "pushed=0 failed=1"


async def test_a_platform_that_asks_on_each_call_is_not_walked() -> None:
    with _engine(FakeEngine()):
        assert (await handover_shifts.push_handover_shifts({})).startswith("skipped")


async def test_another_setting_alone_is_named_as_before(
    desk: Desk, raised: list[tuple[str, str]]
) -> None:
    await desk.shift_ended(timedelta(minutes=3))
    desk.engine.rings[desk.ref] = NIGHT
    desk.engine.also_moved = ["voice"]
    assert await desk.sweep()
    assert [code for code, _detail in raised] == ["engine_agent_settings_repaired"]

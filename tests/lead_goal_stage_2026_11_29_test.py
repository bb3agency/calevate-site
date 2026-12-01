"""A lead's "Goal reached" stage follows the latest call's goal verdict (29 Nov 2026).

A campaign lead read "Goal reached / Set after a call" after a call whose own notes said the
caller stopped before recording an expense, with a call back booked to finish. The after-call
ladder only climbed, so an earlier call read as reaching the goal kept the stage; and a call
could still climb to it through a Hot outcome while its goal verdict said not reached.

Scope discipline: every test builds its own tenant and asserts only on rows it created.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from apps.api.db.session import tenant_session
from apps.workers import pipeline, step_truth
from apps.workers.step_truth import StepFacts
from calevate_shared.business_outcomes import BusinessOutcome
from calevate_shared.engine import ExecutionSnapshot
from calevate_shared.extraction import ExtractionOutput, ExtractionSchemaSpec, OutcomeTag
from sqlalchemy import text
from tests.smoke_pipeline_test import _seed_tenant

pytestmark = [pytest.mark.rls]

INSTALLED = BusinessOutcome(key="app_installed", label="App installed", lead_status="hot")


def _snapshot(caller: str, started_at: datetime) -> ExecutionSnapshot:
    return ExecutionSnapshot(
        engine_call_id=f"goalstage_{uuid.uuid4().hex[:10]}",
        direction="inbound",
        status="completed",
        raw_status="completed",
        terminal=True,
        billable_ready=True,
        from_e164=caller,
        to_e164="+911140000000",
        started_at=started_at,
        engine="fake",
    )


async def _file_call(
    tenant_id: uuid.UUID,
    agent_id: uuid.UUID,
    *,
    caller: str,
    started_at: datetime,
    goal: str | None,
    outcome: OutcomeTag = "answered",
) -> tuple[uuid.UUID, uuid.UUID | None]:
    """One call through the lead upsert and the hot-lead step, with its goal verdict stored
    as `_persist_extraction` stores it and an "App installed" outcome marked Hot."""
    snapshot = _snapshot(caller, started_at)
    call_id = await pipeline._upsert_call(tenant_id, agent_id, snapshot, None)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE calls SET goal_reached = :g WHERE id = :cid"),
            {"g": goal, "cid": call_id},
        )
    lead_id = await pipeline._upsert_lead(
        tenant_id,
        agent_id,
        call_id,
        snapshot,
        direction="inbound",
        data={},
        schema_version=1,
        outcome=outcome,
        reading=ExtractionOutput(callback_requested=outcome == "call_back_booked"),
        business_move=INSTALLED.lead_status,
    )
    await pipeline._maybe_notify_hot_lead(
        tenant_id,
        agent_id,
        lead_id,
        call_id,
        INSTALLED,
        connected=True,
        data={},
        labels={},
    )
    return call_id, lead_id


async def _stage(tenant_id: uuid.UUID, lead_id: uuid.UUID) -> tuple[str, str]:
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text("SELECT status, status_set_by FROM leads WHERE id = :lid"), {"lid": lead_id}
            )
        ).one()
    return str(row[0]), str(row[1])


def _caller() -> str:
    return f"+9198{uuid.uuid4().int % 100000000:08d}"


async def test_a_later_call_that_did_not_reach_the_goal_takes_the_stage_back() -> None:
    tenant_id, agent_id = await _seed_tenant(f"goalstage_{uuid.uuid4().hex[:10]}")
    caller, now = _caller(), datetime.now(UTC)
    _, lead_id = await _file_call(
        tenant_id, agent_id, caller=caller, started_at=now - timedelta(days=8), goal="yes"
    )
    assert lead_id is not None
    assert await _stage(tenant_id, lead_id) == ("hot", "system")

    late_id, _ = await _file_call(
        tenant_id, agent_id, caller=caller, started_at=now, goal="no", outcome="call_back_booked"
    )

    assert await _stage(tenant_id, lead_id) == ("interested", "system")
    async with tenant_session(tenant_id) as session:
        reasons = (
            await session.execute(
                text(
                    "SELECT payload->>'status', payload->>'reason' FROM lead_events "
                    "WHERE lead_id = :lid AND type = 'status_change' "
                    "AND payload->>'call_id' = :cid"
                ),
                {"lid": lead_id, "cid": str(late_id)},
            )
        ).all()
    assert [tuple(r) for r in reasons] == [("interested", "goal_not_reached")]


async def test_a_call_whose_goal_was_not_met_never_raises_the_lead_to_goal_reached() -> None:
    tenant_id, agent_id = await _seed_tenant(f"goalcap_{uuid.uuid4().hex[:10]}")
    for goal in ("no", "unclear"):
        _, lead_id = await _file_call(
            tenant_id, agent_id, caller=_caller(), started_at=datetime.now(UTC), goal=goal
        )
        assert lead_id is not None
        assert await _stage(tenant_id, lead_id) == ("interested", "system"), goal


async def test_an_unclear_later_call_leaves_a_reached_goal_standing() -> None:
    """`unclear` is a call that never came to the goal: no evidence against an earlier one."""
    tenant_id, agent_id = await _seed_tenant(f"goalkeep_{uuid.uuid4().hex[:10]}")
    caller, now = _caller(), datetime.now(UTC)
    _, lead_id = await _file_call(
        tenant_id, agent_id, caller=caller, started_at=now - timedelta(days=1), goal="yes"
    )
    assert lead_id is not None
    await _file_call(tenant_id, agent_id, caller=caller, started_at=now, goal="unclear")
    assert await _stage(tenant_id, lead_id) == ("hot", "system")


async def test_a_stage_your_team_set_is_never_taken_back() -> None:
    tenant_id, agent_id = await _seed_tenant(f"goalperson_{uuid.uuid4().hex[:10]}")
    caller, now = _caller(), datetime.now(UTC)
    _, lead_id = await _file_call(
        tenant_id, agent_id, caller=caller, started_at=now - timedelta(days=1), goal="yes"
    )
    assert lead_id is not None
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE leads SET status_set_by = 'person' WHERE id = :lid"), {"lid": lead_id}
        )
    await _file_call(tenant_id, agent_id, caller=caller, started_at=now, goal="no")
    assert await _stage(tenant_id, lead_id) == ("hot", "person")


async def test_a_redrive_of_an_older_call_cannot_undo_a_newer_ones_goal() -> None:
    tenant_id, agent_id = await _seed_tenant(f"goalorder_{uuid.uuid4().hex[:10]}")
    caller, now = _caller(), datetime.now(UTC)
    _, lead_id = await _file_call(tenant_id, agent_id, caller=caller, started_at=now, goal="yes")
    assert lead_id is not None
    await _file_call(
        tenant_id, agent_id, caller=caller, started_at=now - timedelta(days=2), goal="no"
    )
    assert await _stage(tenant_id, lead_id) == ("hot", "system")


async def test_an_older_call_read_again_cannot_climb_over_a_newer_calls_no() -> None:
    """The failed-reading re-read reads an older call after a newer one was filed: its "yes"
    must not raise the lead to Goal reached over the newer call's "no"."""
    tenant_id, agent_id = await _seed_tenant(f"goalreread_{uuid.uuid4().hex[:10]}")
    caller, now = _caller(), datetime.now(UTC)
    _, lead_id = await _file_call(tenant_id, agent_id, caller=caller, started_at=now, goal="no")
    assert lead_id is not None
    assert await _stage(tenant_id, lead_id) == ("interested", "system")
    await _file_call(
        tenant_id, agent_id, caller=caller, started_at=now - timedelta(days=2), goal="yes"
    )
    assert await _stage(tenant_id, lead_id) == ("interested", "system")


async def test_an_older_reached_call_still_raises_a_lead_whose_latest_call_did_not_judge() -> None:
    tenant_id, agent_id = await _seed_tenant(f"goalolder_{uuid.uuid4().hex[:10]}")
    caller, now = _caller(), datetime.now(UTC)
    _, lead_id = await _file_call(
        tenant_id, agent_id, caller=caller, started_at=now, goal="unclear"
    )
    assert lead_id is not None
    await _file_call(
        tenant_id, agent_id, caller=caller, started_at=now - timedelta(days=2), goal="yes"
    )
    assert await _stage(tenant_id, lead_id) == ("hot", "system")


# --- the verdict itself, settled against the script's steps ---------------------------

_GOAL = "Install the app, add a farm and record expenses"


def _facts(*, missed: frozenset[int]) -> StepFacts:
    return StepFacts(
        names={1: "Install the app", 2: "Add a farm", 3: "Record an expense"},
        terms={
            1: frozenset({"instal"}),
            2: frozenset({"farm"}),
            3: frozenset({"expens"}),
        },
        reached=frozenset({1, 2}),
        missed=missed,
        branches=frozenset(),
        progress=None,
        script_goal=_GOAL,
    )


def _settle(reading: ExtractionOutput, facts: StepFacts) -> ExtractionOutput:
    settled, _ = step_truth.settle(
        reading, facts, ExtractionSchemaSpec(fields=[]), goal=_GOAL, outcomes=[INSTALLED]
    )
    return settled


def test_stopping_before_the_goals_last_step_is_not_reached() -> None:
    for verdict in ("yes", "unclear"):
        reading = ExtractionOutput(goal_reached=verdict, goal_reason="Opened the app.")
        settled = _settle(reading, _facts(missed=frozenset({3})))
        assert settled.goal_reached == "no", verdict
        assert "Record an expense" in settled.goal_reason


def test_a_call_back_asked_for_to_finish_is_not_reached() -> None:
    """The goal step went unmentioned (not shown missed) on a call that stopped short at
    a step before it, and the caller asked to be called back."""
    facts = StepFacts(
        names={1: "Install the app", 2: "Add a farm", 3: "Record an expense"},
        terms={1: frozenset({"instal"}), 2: frozenset({"farm"}), 3: frozenset({"expens"})},
        reached=frozenset({1}),
        missed=frozenset({2}),
        branches=frozenset(),
        progress=None,
        script_goal=_GOAL,
    )
    reading = ExtractionOutput(goal_reached="unclear", callback_requested=True)
    assert _settle(reading, facts).goal_reached == "no"
    without_call_back = ExtractionOutput(goal_reached="unclear")
    assert _settle(without_call_back, facts).goal_reached == "unclear"

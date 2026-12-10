"""An experiment ARM is a vendor agent object too, and the drift sweep must read it.

`agents/service.publish_variant` writes a row in `engine_agent_routes` for every arm of a
running script test, because an inbound webhook naming an arm has to resolve to a tenant
(D-60). The sweep claims ROUTES from that table and then asked a question about the
AGENT, a defect pinned here so it cannot come back (D-380):

    THE AGENT SWEEP LOOKED AWAY `engine_drift_for` took only an agent id, so it read the
                                AGENT's object back once per route and recorded that
                                verdict against the ARM's ref. The arm's own script and
                                its own AI-disclosure sentence — the traffic actually
                                under test — were never read back after the publish that
                                created them, so a vendor-console edit or a prompt-length
                                truncation of `TRUTHFUL_ANSWER_DIRECTIVE` on an arm was
                                invisible to every instrument in this repository. Hard
                                rule 5 requires that directive to be verified against the
                                engine "on every publish and every drift sweep"; for arms
                                only the first half was true.

Every assertion below is against what the sweep RECORDED and what the engine was actually
ASKED, never against our own rows agreeing with themselves — the defect is a case of
exactly that.

Run: uv run pytest -q tests/variant_drift_coverage_test.py
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from apps.api.agents.service import _load_agent, _to_config, publish_variant
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine.fake import FakeEngine
from apps.workers import engine_reconciliation
from calevate_shared.engine import AgentSnapshot, EngineAgentRef
from sqlalchemy import text
from tests.conftest import accept_agreements, create_org_with_receptionist
from tests.kb_workflow_test import give_agent_a_script

ARM_SCRIPT = "You are the clinic receptionist. Quote the fee only when asked."


class ReadbackSpy(FakeEngine):
    """A `FakeEngine` that remembers which refs it was asked to READ BACK.

    The defect is about which vendor object was inspected, and no assertion on our own
    tables can see that — the sweep wrote a plausible verdict either way.
    """

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.read_back: list[str] = []
        #: Refs whose prompt the "vendor console" has been edited down to the bare
        #: script — no opening line, no `TRUTHFUL_ANSWER_DIRECTIVE` underneath it.
        self.stripped: set[str] = set()

    async def get_agent(self, ref: EngineAgentRef) -> AgentSnapshot:
        self.read_back.append(str(ref))
        snapshot = await super().get_agent(ref)
        if str(ref) in self.stripped:
            return snapshot.model_copy(
                update={"system_prompt": self._agents[str(ref)].system_prompt}
            )
        return snapshot


@contextmanager
def _engine(instance: FakeEngine) -> Iterator[FakeEngine]:
    """Run the block against `instance`, restoring the cache afterwards. Reaches into
    `apps.api.engine`'s instance cache because that is what `get_engine()` resolves
    through."""
    import apps.api.engine as engine_module

    previous = dict(engine_module._instances)
    engine_module._instances["fake"] = instance
    try:
        yield instance
    finally:
        engine_module._instances.clear()
        engine_module._instances.update(previous)


async def _routed_agent(engine: FakeEngine) -> tuple[uuid.UUID, uuid.UUID, str]:
    """A tenant with an agent holding a script and a vendor ref, routed under `engine.name`.

    `engine_agent_ref` only, not `status = 'live'`: a live agent is re-published through
    `publish_agent`, which writes `agents.engine = get_engine().name` into a column whose
    CHECK admits only the selectable engines, and this file names its engine per test so its
    routes are its own (the sweep is global over the shared database)."""
    created = await create_org_with_receptionist(
        name="Arm Drift Clinic",
        slug=f"armd-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    await accept_agreements(uuid.UUID(str(created["id"])))
    tenant_id = uuid.UUID(str(created["id"]))
    agent_id = uuid.UUID(str(created["agent_id"]))
    ref = f"fakeagent_armd_{uuid.uuid4().hex[:8]}"
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET engine_agent_ref = :r WHERE id = :a"),
            {"r": ref, "a": agent_id},
        )
    await give_agent_a_script(tenant_id, agent_id)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO engine_agent_routes (engine, engine_agent_ref, tenant_id, "
                "agent_id, active, created_at, updated_at) "
                "VALUES (:e, :r, :t, :a, true, now(), now())"
            ),
            {"e": engine.name, "r": ref, "t": tenant_id, "a": agent_id},
        )
    return tenant_id, agent_id, ref


async def _running_arm(
    engine: FakeEngine, tenant_id: uuid.UUID, agent_id: uuid.UUID, body: str = ARM_SCRIPT
) -> tuple[uuid.UUID, str]:
    """One RUNNING script test with a single published arm. Returns (variant_id, arm ref).

    The rows are written directly rather than through `experiments.start` because that
    function's own preconditions (two arms, weights, a metric, an unpublished agent) are
    `experiments_test`'s subject; what this file needs from it is the state it leaves
    behind — a `running` experiment, a variant carrying an engine ref, and the routing row
    `publish_variant` writes. `publish_variant` itself is the real one.
    """
    variant_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        prompt_version_id = (
            await session.execute(
                text(
                    "SELECT id FROM prompt_versions WHERE agent_id = :a "
                    "ORDER BY version DESC LIMIT 1"
                ),
                {"a": agent_id},
            )
        ).scalar_one()
        experiment_id = uuid.uuid4()
        await session.execute(
            text(
                "INSERT INTO prompt_experiments (id, tenant_id, agent_id, name, status, "
                "conversion_metric, started_at) VALUES (:i, :t, :a, 'arm coverage', "
                "'running', 'call_outcome_resolved', now())"
            ),
            {"i": experiment_id, "t": tenant_id, "a": agent_id},
        )
        await session.execute(
            text(
                "INSERT INTO prompt_experiment_variants (id, tenant_id, experiment_id, "
                "label, prompt_version_id, disclosure_line, weight_bp) "
                "VALUES (:i, :t, :e, 'B', :pv, :disc, 5000)"
            ),
            {
                "i": variant_id,
                "t": tenant_id,
                "e": experiment_id,
                "pv": prompt_version_id,
                "disc": "This is an AI assistant from the clinic.",
            },
        )
        with _engine(engine):
            arm_ref = await publish_variant(
                session,
                tenant_id=tenant_id,
                agent_id=agent_id,
                variant_id=variant_id,
                label="B",
                body=body,
                disclosure_line="This is an AI assistant from the clinic.",
                existing_ref=None,
            )
    return variant_id, arm_ref


async def _vendor_holds_the_agent(
    engine: FakeEngine, tenant_id: uuid.UUID, agent_id: uuid.UUID, agent_ref: str
) -> None:
    """Give the fake vendor the agent object a publish would have created.

    `_routed_agent` writes `engine_agent_ref` by hand without `status = 'live'` (its own
    docstring says why). That leaves the vendor holding nothing for the agent, so a
    read-back is `unreachable` — the verdict this file needs to be `applied` for the
    comparison to mean anything.
    """
    async with tenant_session(tenant_id) as session:
        row = await _load_agent(session, tenant_id, agent_id)
    await engine.update_agent(agent_ref, _to_config(tenant_id, row, engine=engine))


async def _drift_verdict(engine: FakeEngine, ref: str) -> str | None:
    async with untenanted_session() as session:
        return (
            await session.execute(
                text(
                    "SELECT drift_state FROM engine_agent_routes "
                    "WHERE engine = :e AND engine_agent_ref = :r"
                ),
                {"e": engine.name, "r": ref},
            )
        ).scalar()


@pytest.mark.asyncio
async def test_the_sweep_reads_back_the_arm_itself_not_its_parent_twice() -> None:
    """Call inventory, not row inspection: which refs did the sweep actually ask about?

    Before the fix this list was `[agent_ref, agent_ref]` — the arm's own object was never
    inspected, and the verdict recorded against its row described the parent.
    """
    engine = ReadbackSpy(name=f"fake-arm-{uuid.uuid4().hex[:10]}")
    tenant_id, agent_id, agent_ref = await _routed_agent(engine)
    _, arm_ref = await _running_arm(engine, tenant_id, agent_id)
    await _vendor_holds_the_agent(engine, tenant_id, agent_id, agent_ref)

    engine.read_back.clear()
    with _engine(engine):
        await _run_agent_sweep()

    assert sorted(engine.read_back) == sorted([agent_ref, arm_ref]), (
        "the drift sweep must inspect each vendor object it records a verdict about; "
        f"it inspected {engine.read_back}"
    )


@pytest.mark.asyncio
async def test_an_arm_that_lost_the_truthful_answer_rule_is_caught_by_the_sweep() -> None:
    """Hard rule 5 on the half of the traffic an A/B test moves.

    `TRUTHFUL_ANSWER_DIRECTIVE` is appended to every prompt by `compose_engine_prompt` and
    sits at the END, which is where a vendor's prompt-length ceiling truncates. Somebody
    pasting an arm's script back into the vendor console without the block underneath it
    produces exactly the state below. Before the fix the sweep recorded `applied` for this
    arm — the parent agent's verdict — forever.
    """
    engine = ReadbackSpy(name=f"fake-arm-{uuid.uuid4().hex[:10]}")
    tenant_id, agent_id, agent_ref = await _routed_agent(engine)
    _, arm_ref = await _running_arm(engine, tenant_id, agent_id)

    await _vendor_holds_the_agent(engine, tenant_id, agent_id, agent_ref)
    # The vendor-console edit: the arm now holds its script and nothing beneath it.
    engine.stripped.add(arm_ref)

    with _engine(engine):
        await _run_agent_sweep()

    assert await _drift_verdict(engine, agent_ref) == "applied"
    # `truthful_answer_missing` since D-562: a strict REFINEMENT of `not_applied` that
    # names WHICH property failed, because that is the one divergence the dial gate
    # refuses on (`compliance.service.truthful_answer_drift_blocker`). An arm is exactly
    # the case that makes it matter — it has its own script and its own live callers.
    assert await _drift_verdict(engine, arm_ref) == "truthful_answer_missing", (
        "an arm answering callers without the truthful-answer rule must be a PROVEN "
        "divergence, not a verdict inherited from the agent nobody was dialling"
    )


async def _run_agent_sweep() -> str:
    """One agent-drift tick with the batch cap widened to cover this file's fixtures."""
    previous = engine_reconciliation.SWEEP_BATCH_SIZE
    engine_reconciliation.SWEEP_BATCH_SIZE = 50
    try:
        return await engine_reconciliation._sweep()
    finally:
        engine_reconciliation.SWEEP_BATCH_SIZE = previous

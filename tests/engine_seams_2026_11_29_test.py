"""What the sweeps and the step list must keep.

1. A running experiment arm's settings are compared with the arm's own config: compared with
   its agent's, the arm's empty step list and its own business line read as drift, and the
   repair wrote the agent's steps onto the arm under test.
2. The close bullet a script with its own [ENDING] gets moves the platform revision, so a
   change to it reaches live agents at the next worker start.
3. A stage whose examples are all in other languages than the call's still fits the
   600-character step, ending with the pointer to its step-by-step list.

The arm test runs on the shared database: every organisation is minted here.
"""

from __future__ import annotations

from collections.abc import Sequence

import pytest
from apps.api.agents import engine_settings
from apps.api.agents.live_apply import platform_prompt_revision
from apps.api.engine.fake import FakeEngine
from calevate_shared import engine as shared_engine
from calevate_shared.call_script import (
    STAGE_DETAIL_MAX,
    CallScript,
    ConversationStage,
    ProcedureStep,
    StepExamples,
    check_wait,
    native_steps,
    procedure_pointer,
)
from calevate_shared.engine import AgentConfig, EngineAgentRef
from tests.prompt_experiment_test import CHALLENGER, _arm_ref, _running

# --- 1. an experiment arm --------------------------------------------------------------------


class _Probe(FakeEngine):
    def __init__(self) -> None:
        super().__init__()
        self.compared: list[AgentConfig] = []

    async def settings_drift(self, ref: EngineAgentRef, cfg: AgentConfig) -> list[str]:
        self.compared.append(cfg)
        return []

    async def repair_settings(
        self, ref: EngineAgentRef, cfg: AgentConfig, drifted: Sequence[str]
    ) -> None:
        raise AssertionError("nothing drifted")


@pytest.mark.rls
async def test_an_arms_settings_are_checked_against_the_arms_own_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, agent_id, _engine, experiment_id = await _running()
    arm_ref = await _arm_ref(tenant_id, experiment_id, "B")
    probe = _Probe()
    monkeypatch.setattr(engine_settings, "get_engine", lambda: probe)

    checked = await engine_settings.check_agent_settings(
        tenant_id=tenant_id, agent_id=agent_id, engine_agent_ref=arm_ref
    )

    assert checked is not None and checked.drifted == ()
    (compared,) = probe.compared
    assert CHALLENGER in compared.system_prompt, "the arm was compared with its agent's script"
    assert compared.agent_id != str(agent_id)
    assert compared.script_steps == ()


# --- 2. the platform revision ----------------------------------------------------------------


def test_the_ending_close_bullet_moves_the_platform_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = platform_prompt_revision()
    monkeypatch.setattr(
        shared_engine, "_SCRIPT_CLOSE_BULLET", "- Close as [ENDING] says, then goodbye."
    )
    assert platform_prompt_revision() != before


# --- 3. a step whose examples the call does not show -------------------------------------------


def test_a_step_without_its_examples_still_fits_and_points_at_its_steps() -> None:
    stage = ConversationStage(
        id="s",
        name="Install",
        instruction="Help them put the app on their phone. " * 10,
        sounds_like="Calm and slow, one thing at a time, the way a neighbour would explain it. "
        * 2,
        procedure=[ProcedureStep(action="Open the app", wait_for=check_wait("the home page"))],
        examples={"en-IN": StepExamples(turns=["Open the app."], confused="The blue icon.")},
    )
    script = CallScript(schema_version=2, stages=[stage])

    (english,) = native_steps(script, languages=["en-IN"])
    (telugu,) = native_steps(script, languages=["te-IN"])

    assert "Open the app" in english.detail, "the shown examples' actions left the step"
    assert len(telugu.detail) <= STAGE_DETAIL_MAX
    assert telugu.detail.endswith(procedure_pointer("Install"))

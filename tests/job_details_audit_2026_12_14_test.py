"""What a campaign or line says it is for reaches the passes that judge its agent's work.

Agents hold no script of their own (D-1019): the line or campaign does. These pin that the
after-call reading, the call-outcomes draft and the caller-help judgement read it there, and
that "Start again" on Lead details writes the set its screen lists.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from apps.api.agents import caller_help, lead_fields
from apps.api.db.session import tenant_session
from apps.api.inbound import lines
from apps.workers import business_outcomes_draft, pipeline
from apps.workers import caller_help as passer
from apps.workers.agent_jobs import script_outline
from calevate_shared.call_script import CallScript, ConversationStage, Pronunciation, SpeakingStyle
from sqlalchemy import text
from tests.lead_fields_test import _agent_id, _call, _job_keys, _line, _refs, _tenant
from tests.pipeline_audit_test import _completed_call


def _script(goal: str, step: str, **more: Any) -> CallScript:
    return CallScript(
        schema_version=2,
        identity="You answer calls for a shop.",
        goal=goal,
        stages=[ConversationStage(id="one", name=step, instruction=f"{step}.")],
        **more,
    )


async def _run(tenant_id: uuid.UUID, sql: str, **params: Any) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(text(sql), params)


async def _scriptless(tenant_id: uuid.UUID, agent_id: uuid.UUID) -> None:
    await _run(
        tenant_id,
        "UPDATE agents SET system_prompt_id = NULL, live_prompt_id = NULL WHERE id = :a",
        a=agent_id,
    )


async def test_start_again_writes_the_kept_draft_the_screen_lists() -> None:
    tenant_id, token = await _tenant("retail")
    await _line(tenant_id)
    await _run(
        tenant_id,
        "INSERT INTO lead_field_drafts (id, tenant_id, status, requested_at, completed_at, "
        "reviewed_at, fields) VALUES (:id, :t, 'done', now(), now(), now(), CAST(:f AS jsonb))",
        id=uuid.uuid4(),
        t=tenant_id,
        f=json.dumps([{"key": "produce", "label": "Produce", "type": "text"}]),
    )
    _code, body = await _call("GET", "/v1/lead-fields", token)
    assert [f["key"] for f in body["starting_fields"]] == ["produce"]
    jobs = await _refs(token)
    code, body = await _call("POST", "/v1/lead-fields/replace", token, {"jobs": jobs})
    assert code == 200 and body["jobs_changed"] == 1, body
    assert await _job_keys(tenant_id) == [["produce"]]


def test_an_older_script_shape_is_outlined_from_its_steps() -> None:
    outline = script_outline({"goal": None, "steps": [{"instruction": "Greet them"}, "stray", {}]})
    assert (outline.goal, outline.steps) == ("", ("Greet them",))
    assert script_outline("not a script").steps == ()
    assert script_outline({"goal": "Help callers"}).goal == "Help callers"


async def test_a_calls_reading_knows_the_script_its_job_spoke() -> None:
    tenant_id, _execution, call_id = await _completed_call("jobbrief")
    agent_id = await _agent_id(tenant_id)
    await _scriptless(tenant_id, agent_id)
    line_id, campaign_id = uuid.uuid4(), uuid.uuid4()
    on_line = _script(
        "Take orders",
        "Take the order",
        business_line="Chilli powder shop",
        style=SpeakingStyle(pronunciations=[Pronunciation(word="Anjali", say_as="అంజలి")]),
    )
    await _run(
        tenant_id,
        "INSERT INTO inbound_lines (id, tenant_id, name, agent_id, script) "
        "VALUES (:id, :t, 'Front desk', :a, CAST(:s AS jsonb))",
        id=line_id,
        t=tenant_id,
        a=agent_id,
        s=on_line.model_dump_json(),
    )
    await _run(tenant_id, "UPDATE agents SET name = 'Anjali' WHERE id = :a", a=agent_id)
    await _run(
        tenant_id,
        "UPDATE calls SET inbound_line_id = :l WHERE id = :c",
        l=line_id,
        c=call_id,
    )
    brief = await pipeline.load_moments_brief(tenant_id, agent_id, call_id=call_id)
    assert (brief.business_line, brief.agent_goal) == ("Chilli powder shop", "Take orders")
    assert brief.script_steps == ["Take the order"]
    agents, _businesses = await pipeline._agent_self_names(tenant_id, call_id)
    assert "అంజలి" in agents, "a name taught on the line's script is the agent's own"

    # A campaign's Test call is only in `test_call_ids`, and speaks the campaign's script.
    await _run(
        tenant_id,
        "INSERT INTO campaigns (id, tenant_id, agent_id, name, classification, status, script, "
        "test_call_ids) VALUES (:id, :t, :a, 'Renewals', 'service', 'draft', CAST(:s AS jsonb), "
        "ARRAY[CAST(:c AS uuid)])",
        id=campaign_id,
        t=tenant_id,
        a=agent_id,
        s=_script("Renew the plan", "Offer the renewal").model_dump_json(),
        c=call_id,
    )
    brief = await pipeline.load_moments_brief(tenant_id, agent_id, call_id=call_id)
    assert (brief.agent_goal, brief.script_steps) == ("Renew the plan", ["Offer the renewal"])


async def test_the_agents_passes_read_its_lines_and_judge_again_when_one_changes() -> None:
    tenant_id, _token = await _tenant("retail")
    agent_id = await _agent_id(tenant_id)
    await _scriptless(tenant_id, agent_id)
    assert (await passer.gather(tenant_id, agent_id)).has_agent_words is False

    line_id = await _line(tenant_id, "App help")
    await _run(tenant_id, "UPDATE agents SET caller_help_state = 'done' WHERE id = :a", a=agent_id)
    async with tenant_session(tenant_id) as session:
        await lines.update_line(session, line_id, main_task="Help callers install the app")
        state = await caller_help.read_state(session, agent_id=agent_id)
    assert state.state == "queued", "what the line is for decides the judgement"
    await _run(
        tenant_id,
        "UPDATE inbound_lines SET script = CAST(:s AS jsonb) WHERE id = :l",
        s=_script("Get the app installed", "Install the app").model_dump_json(),
        l=line_id,
    )

    inputs = await passer.gather(tenant_id, agent_id)
    assert inputs.has_agent_words is True
    assert "Inbound line 'App help': what it does: Help callers install" in inputs.description
    assert "Its script on 'App help':" in inputs.description

    told = await business_outcomes_draft.agent_context(
        tenant_id, agent_id, name="Anjali", direction="both"
    )
    assert "answers and places calls" in told
    assert "What 'App help' is for, in its script: Get the app installed" in told
    assert "The steps of 'App help': Install the app" in told


async def test_a_custom_business_with_nothing_kept_has_nothing_to_start_again_from() -> None:
    tenant_id, token = await _tenant("custom")
    await _line(tenant_id)
    async with tenant_session(tenant_id) as session:
        (row,) = await lead_fields.jobs_with_fields(session, starting=[])
    jobs = [{"kind": row.kind, "id": str(row.id), "digest": row.digest}]
    code, body = await _call("POST", "/v1/lead-fields/replace", token, {"jobs": jobs})
    assert code == 422 and body["type"].endswith("lead_fields_nothing_to_replace_with")

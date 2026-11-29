"""What a job asks and what it offers to stop noting follow its current list and request.

Two seams between a job's "What it notes" and the rest of the call:

* a saved step that still collects a detail the job stopped noting was compiled as stored, so
  the engine asked it on every call while the extraction (which reads only the current list)
  never wrote the answer down;
* a waiting "Stop noting" worked out from an earlier request stayed on offer once the request
  changed and nothing new was offered, asking to drop details the current request keeps.

SHARED DATABASE DISCIPLINE: every account is minted here.
"""

from __future__ import annotations

from typing import Any

import pytest
from apps.api.agents.script_builder import asking_only_noted
from apps.api.agents.service import campaign_agent_row
from apps.api.db.session import tenant_session
from calevate_shared.call_script import CallScript, CollectField, ConversationStage
from sqlalchemy import text
from tests.details_to_note_2026_11_29_test import (
    OLD,
    _http,
    _keep_script,
    _old_campaign,
    _suggestions,
)
from tests.script_heal_2026_11_24_test import OPENING, PLAIN, _account, _campaign

pytestmark = pytest.mark.rls


def _collecting(*collect: str) -> CallScript:
    return CallScript(
        schema_version=2,
        opening_line=OPENING,
        stages=[
            ConversationStage.model_validate(
                {
                    "id": "ask",
                    "name": "Ask",
                    "instruction": "Ask which phone they use.",
                    "sounds_like": PLAIN,
                    "collect": list(collect),
                }
            ),
            ConversationStage.model_validate(
                {
                    "id": "close",
                    "name": "Close",
                    "instruction": "Thank them.",
                    "sounds_like": "Thank you for your time, have a good day.",
                    "mode": "say",
                }
            ),
        ],
    )


def test_a_step_keeps_only_the_details_the_job_notes() -> None:
    script = _collecting("Phone Type", "Setup Progress: when known", "Name: only if not known")
    noted = [CollectField(label="Name"), CollectField(label="Phone Type")]
    held = asking_only_noted(script, noted)
    assert held.stages[0].collect == ["Phone Type", "Name: only if not known"]
    assert held.stages[1] is script.stages[1]
    # Nothing to cut: the same script back.
    assert asking_only_noted(held, noted) is held


async def test_a_detail_the_job_stopped_noting_is_not_asked_by_its_saved_step() -> None:
    """FAILS IF: a step's saved `collect` reaches the engine with a detail the campaign's
    list no longer holds."""
    tenant_id, agent_id = await _account("notes-stale-ask", pip_on=False)
    campaign_id = await _campaign(
        tenant_id, agent_id, _collecting("Phone Type", "Customer Barrier")
    )
    phone = next(f for f in OLD if f.key == "phone_type")
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE campaigns SET extraction_fields = CAST(:f AS jsonb) WHERE id = :c"),
            {"f": "[" + phone.model_dump_json(exclude_none=True) + "]", "c": campaign_id},
        )
        row: Any = await campaign_agent_row(session, tenant_id=tenant_id, campaign_id=campaign_id)
    sent = CallScript.model_validate(row["structured_script"])
    assert sent.stages[0].collect == ["Phone Type"]
    assert "Customer Barrier" not in row["prompt"]


async def test_a_stop_noting_from_an_earlier_request_goes_when_the_request_changes() -> None:
    """FAILS IF: the request is changed to one that lists no details, nothing new is on
    offer, and the waiting "Stop noting" from the old request stays."""
    tenant_id, _agent_id, campaign_id = await _old_campaign("notes-stale-stop")
    # No detail here judges the call itself, so a request with no list offers nothing.
    kept = OLD[4:]
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE campaigns SET extraction_fields = CAST(:f AS jsonb) WHERE id = :c"),
            {
                "f": "[" + ",".join(f.model_dump_json(exclude_none=True) for f in kept) + "]",
                "c": campaign_id,
            },
        )
    await _keep_script(tenant_id, campaign_id)
    first = await _suggestions(tenant_id, campaign_id)
    assert first[0]["kind"] == "remove_fields"

    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE campaigns SET script_request = NULL WHERE id = :c"), {"c": campaign_id}
        )
    await _keep_script(tenant_id, campaign_id)
    again = await _suggestions(tenant_id, campaign_id)
    assert "remove_fields" not in [s["kind"] for s in again]


async def test_another_tenant_reads_none_of_the_jobs_suggestions() -> None:
    tenant_id, _agent_id, campaign_id = await _old_campaign("notes-stale-own")
    await _keep_script(tenant_id, campaign_id)
    stranger, _ = await _account("notes-stale-stranger", pip_on=False)
    async with tenant_session(stranger) as session:
        seen = (
            await session.execute(
                text("SELECT count(*) FROM campaigns WHERE id = :c"), {"c": campaign_id}
            )
        ).scalar_one()
    assert seen == 0
    read = await _http(stranger, "GET", f"/v1/campaigns/{campaign_id}/lead-suggestions")
    assert read.status_code == 404

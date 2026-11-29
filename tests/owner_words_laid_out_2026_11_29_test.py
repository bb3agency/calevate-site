"""A main task written under bare headings is read in parts, as a request is.

The owner's request for a draft is laid out where it is stored (`owner_plan_text.laid_out`),
but a main task is saved as typed, and a first run puts the owner's whole brief there
(`first_run.work.main_task_of`). A brief whose headings stand alone on their lines with no
colon ("OPENING") therefore reached the writer and the script checks as one paragraph.
"""

from __future__ import annotations

import uuid
from uuid import uuid4

import pytest
from apps.api.agents import script_heal
from apps.api.agents.owner_plan_text import laid_out, owner_sections
from apps.api.campaigns import workspace
from apps.api.db.session import tenant_session
from apps.workers.script_assist import ScriptBrief
from apps.workers.script_context import ScriptContext
from sqlalchemy import text
from tests.agent_starters_test import _tenant

TASK = (
    "Call people who signed up but have not used the app yet.\n"
    "\n"
    "OPENING\n"
    "Greet them by name and say why you are calling.\n"
    "WHY NOT YET\n"
    "Ask what stopped them.\n"
    "forgot -> remind them in one sentence what it does\n"
    "ADD IT TO THE PHONE\n"
    "Android: open the website, tap the three dots, tap Add to Home screen.\n"
    "iPhone: open the website in Safari, tap Share, tap Add to Home Screen.\n"
)


def test_bare_headings_are_not_read_as_parts_until_laid_out() -> None:
    assert owner_sections(TASK) == ()
    assert [s.name for s in owner_sections(laid_out(TASK))] == [
        "OPENING",
        "WHY NOT YET",
        "ADD IT TO THE PHONE",
    ]


def test_the_writer_reads_a_main_task_under_bare_headings_in_parts() -> None:
    """FAILS IF: the main task reaches the writer as typed, so its parts are not found."""
    context = ScriptContext(
        tenant_id=uuid4(),
        kind="campaign",
        holder_id=uuid4(),
        agent_id=uuid4(),
        brief=ScriptBrief(business_name="Sunrise", direction="outbound", language="en-IN"),
        main_task=TASK,
        saved=None,
        asked_from=None,
    )
    assert [s.name for s in owner_sections(context.owners_words)] == [
        "OPENING",
        "WHY NOT YET",
        "ADD IT TO THE PHONE",
    ]


@pytest.mark.rls
async def test_the_script_checks_read_the_main_task_in_the_same_parts() -> None:
    """FAILS IF: Save, Keep and the heal pass check the script against the main task as
    typed while the writer wrote it from the parts."""
    tenant_id, _token = await _tenant("real_estate", "Laid Out Homes")
    campaign_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        agent_id = (
            await session.execute(text("SELECT id FROM agents ORDER BY created_at LIMIT 1"))
        ).scalar_one()
        await session.execute(
            text(
                "INSERT INTO campaigns (id, tenant_id, agent_id, name, classification) "
                "VALUES (:id, :t, :a, 'Install the app', 'service')"
            ),
            {"id": campaign_id, "t": tenant_id, "a": agent_id},
        )
        await workspace.save_main_task(session, campaign_id, TASK)
        lint = await script_heal.holder_lint_context(session, "campaign", campaign_id, agent_id)
    assert [s.name for s in owner_sections(lint.owner_text)] == [
        "OPENING",
        "WHY NOT YET",
        "ADD IT TO THE PHONE",
    ]

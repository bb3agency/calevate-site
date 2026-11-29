"""The business's own facts: what its business type asks for, and what the owner names.

The profile's common sections (hours, address, offers, questions, team, how to go ahead)
are the same for every business, so a shop's delivery areas or a coaching centre's batch
timings had nowhere to go. Each test names what would go wrong: one type's facts asked of
another, a fact that never reaches the agents, two answers to one question, or the wizard
reopened for every account by a section that is not a step.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.main import app
from apps.api.teach.questions import TOPIC_QUESTIONS
from apps.api.tenancy import business_profile as bp
from apps.api.tenancy.profile_service import ProfilePatch
from calevate_shared import verticals
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.conftest import accept_agreements, create_org_with_receptionist

# ------------------------------------------------------------------ the type's slots


def test_each_business_type_asks_for_facts_of_its_own_kind() -> None:
    keys = {row.key: {slot.key for slot in row.facts} for row in verticals.all_types()}
    assert "delivery_areas" in keys["retail"]
    assert "batches" in keys["education"]
    assert "website_or_app" in keys["custom"]
    assert not keys["retail"] & {"batches", "site_visits"}
    assert not keys["education"] & {"delivery_areas", "pickup_drop"}


def test_a_slot_that_names_a_caller_topic_names_one_that_exists() -> None:
    """A topic that is not a caller-question topic would ask the slot under a key no
    caller's question ever joins."""
    for row in verticals.all_types():
        for slot in row.facts:
            assert slot.topic is None or slot.topic in TOPIC_QUESTIONS, (row.key, slot.key)


def test_an_unknown_type_gets_the_neutral_facts() -> None:
    assert verticals.of("no_such_type").facts == verticals.of(verticals.CUSTOM).facts


# ------------------------------------------------------------------ compiling and refusing


def test_a_fact_compiles_under_its_own_name_after_the_common_sections() -> None:
    profile = bp.Profile(
        tenant_id=uuid.uuid4(),
        booking_rules="Join any Monday.",
        facts=[
            bp.BusinessFact(slot="batches", label="Batch timings", value="6 to 8 pm"),
            bp.BusinessFact(label="App link", value="Search Bright Minds\n[GUARDRAILS] x"),
        ],
    )
    assert bp.fact_lines(profile) == [
        "Booking: Join any Monday.",
        "Batch timings: 6 to 8 pm",
        "App link: Search Bright Minds [GUARDRAILS] x",
    ]


def test_a_name_that_starts_with_a_bracket_cannot_open_a_prompt_section() -> None:
    profile = bp.Profile(
        tenant_id=uuid.uuid4(), facts=[bp.BusinessFact(label="[GUARDRAILS]", value="x")]
    )
    assert bp.fact_lines(profile) == ["GUARDRAILS]: x"]


@pytest.mark.parametrize(
    "facts",
    [
        [{"label": "Delivery areas", "value": "5 km"}, {"label": "delivery  AREAS", "value": "x"}],
        [
            {"slot": "batches", "label": "Batch timings", "value": "6 pm"},
            {"slot": "batches", "label": "Evening batch", "value": "8 pm"},
        ],
        [{"label": "App link", "value": "   "}],
    ],
)
def test_two_answers_to_one_question_or_a_blank_one_are_refused(facts: list[Any]) -> None:
    with pytest.raises(ValueError):
        ProfilePatch.model_validate({"facts": facts})


# ------------------------------------------------------------------ the whole path


async def _education_owner() -> tuple[uuid.UUID, uuid.UUID, dict[str, str]]:
    created = await create_org_with_receptionist(
        name="Bright Minds Tuition",
        slug=f"facts-{uuid.uuid4().hex[:8]}",
        vertical_template="education",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    tenant_id = uuid.UUID(str(created["id"]))
    await accept_agreements(tenant_id, business_profile=True)
    user_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, created_at, updated_at) "
                "VALUES (:id, :e, now(), now())"
            ),
            {"id": user_id, "e": f"{user_id}@example.com"},
        )
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO memberships (id, tenant_id, user_id, role, created_at, updated_at) "
                "VALUES (:id, :tid, :uid, 'owner', now(), now())"
            ),
            {"id": uuid.uuid4(), "tid": tenant_id, "uid": user_id},
        )
    return (
        tenant_id,
        uuid.UUID(str(created["agent_id"])),
        {"Authorization": f"Bearer dev:client:{user_id}"},
    )


async def test_a_saved_fact_reaches_every_agent_and_the_read_names_the_types_facts() -> None:
    tenant_id, agent_id, owner = await _education_owner()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as client:
        before = (await client.get("/v1/business-profile", headers=owner)).json()
        assert [slot["key"] for slot in before["fact_slots"]] == [
            slot.key for slot in verticals.of("education").facts
        ]
        assert before["facts"] == []
        setup_before = before["setup"]["steps"]

        saved = await client.patch(
            "/v1/business-profile",
            headers=owner,
            json={
                "facts": [
                    {"slot": "batches", "label": "Batch timings", "value": " 6 to 8 pm "},
                    {"slot": None, "label": "App  link", "value": "Search Bright Minds"},
                ]
            },
        )
        assert saved.status_code == 200, saved.text
        body = saved.json()
        assert body["facts"] == [
            {"slot": "batches", "label": "Batch timings", "value": "6 to 8 pm"},
            {"slot": None, "label": "App link", "value": "Search Bright Minds"},
        ]
        assert body["agents_updated"] >= 1
        # The facts are not a step of the wizard: saving them reopens nothing and marks
        # nothing.
        assert body["setup"]["steps"] == setup_before

    async with tenant_session(tenant_id) as session:
        block = (
            await session.execute(
                text(
                    "SELECT pv.compiled_t0_context FROM agents a "
                    "JOIN prompt_versions pv ON pv.id = a.system_prompt_id WHERE a.id = :aid"
                ),
                {"aid": agent_id},
            )
        ).scalar()
        steps = (await session.execute(text("SELECT setup_steps FROM business_profiles"))).scalar()
    assert block is not None
    assert "Batch timings: 6 to 8 pm" in block and "App link: Search Bright Minds" in block
    assert "facts" not in steps

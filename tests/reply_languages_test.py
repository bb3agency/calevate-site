"""Each agent's reply languages (D-815, founder 18 Oct 2026).

Up to four languages per agent, its main language first; a new agent starts from the business
profile's languages, else Telugu then English. The list is the agent's own
(`agents.language_primary` then `agents.languages_extra`) and is shown on the roster. It
shapes the prompt and what the engine is sent; what Bolna is sent is
`tests/bolna_adapter_test.py`'s.
"""

from __future__ import annotations

import uuid

import pytest
from apps.api.agents.languages import default_extra_languages
from apps.api.agents.routes import AgentCreateIn, AgentUpdateIn
from apps.api.agents.service import _load_agent
from apps.api.db.session import tenant_session
from pydantic import ValidationError
from sqlalchemy import text
from tests.agent_lifecycle_test import _app, _client, _code, _tenant

pytestmark = [pytest.mark.rls]


# --- the request ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("languages", "why"),
    [
        ([], "at least one"),
        (["te-IN", "en-IN", "te-IN"], "only once"),
        (["te-IN", "hi-IN", "en-IN", "te-IN", "hi-IN"], "at most 4"),
    ],
)
def test_a_list_that_cannot_be_sent_is_refused_in_words(languages: list[str], why: str) -> None:
    with pytest.raises(ValidationError) as refused:
        AgentUpdateIn.model_validate({"reply_languages": languages})
    assert why in str(refused.value)


def test_an_empty_update_names_the_fields_it_could_have_sent() -> None:
    with pytest.raises(ValidationError) as refused:
        AgentUpdateIn.model_validate({})
    assert "send at least one of name, direction" in str(refused.value)


def test_the_first_reply_language_is_the_main_language() -> None:
    update = AgentUpdateIn.model_validate({"reply_languages": ["en-IN", "te-IN"]})
    assert update.main_language == "en-IN" and update.extra_languages == ["te-IN"]
    with pytest.raises(ValidationError):
        AgentUpdateIn.model_validate(
            {"language_primary": "te-IN", "reply_languages": ["en-IN", "te-IN"]}
        )
    created = AgentCreateIn.model_validate({"name": "Front desk", "reply_languages": ["hi-IN"]})
    assert created.main_language == "hi-IN" and created.extra_languages == []


@pytest.mark.parametrize(
    ("primary", "business", "expected"),
    [
        # No business list: the main language, then Telugu, then English.
        ("te-IN", None, ["en-IN"]),
        ("en-IN", [], ["te-IN"]),
        ("hi-IN", None, ["te-IN", "en-IN"]),
        # The business list is the starting list, in its order, without the main language.
        ("te-IN", ["hi-IN", "te-IN"], ["hi-IN"]),
        ("en-IN", ["en-IN"], []),
    ],
)
def test_a_new_agent_starts_from_the_business_list_else_telugu_then_english(
    primary: str, business: list[str] | None, expected: list[str]
) -> None:
    assert default_extra_languages(primary, business) == expected


# --- the store and the roster --------------------------------------------------------------


async def _roster_languages(token: str, agent_id: uuid.UUID) -> list[str]:
    async with _client(_app()) as http:
        response = await http.get(
            f"/v1/agents/{agent_id}", headers={"Authorization": f"Bearer {token}"}
        )
    assert response.status_code == 200, response.text
    return list(response.json()["reply_languages"])


async def test_a_new_agent_replies_in_telugu_then_english() -> None:
    _tenant_id, _seeded, token = await _tenant()
    async with _client(_app()) as http:
        response = await http.post(
            "/v1/agents",
            json={"name": "Front desk", "direction": "inbound"},
            headers={"Authorization": f"Bearer {token}"},
        )
        english = await http.post(
            "/v1/agents",
            json={"name": "Desk two", "direction": "inbound", "language_primary": "en-IN"},
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 201, response.text
    assert response.json()["reply_languages"] == ["te-IN", "en-IN"]
    assert english.json()["reply_languages"] == ["en-IN", "te-IN"]


@pytest.mark.parametrize(
    ("business", "expected"),
    [
        # The profile's first language this account may choose is the main language.
        (["hi-IN", "en-IN"], ["hi-IN", "en-IN"]),
        # A staged language switched off is skipped, not refused.
        (["ta-IN", "en-IN"], ["en-IN"]),
    ],
)
async def test_a_new_agent_with_no_language_speaks_the_business_profiles_first(
    business: list[str], expected: list[str]
) -> None:
    tenant_id, _seeded, token = await _tenant()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO business_profiles (id, tenant_id, languages) "
                "VALUES (:id, :tid, CAST(:langs AS text[])) "
                "ON CONFLICT (tenant_id) DO UPDATE SET languages = EXCLUDED.languages"
            ),
            {"id": uuid.uuid4(), "tid": tenant_id, "langs": business},
        )
    async with _client(_app()) as http:
        response = await http.post(
            "/v1/agents",
            json={"name": "Front desk", "direction": "inbound"},
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 201, response.text
    assert response.json()["language_primary"] == expected[0]
    assert response.json()["reply_languages"] == expected


async def test_the_owner_sets_the_order_and_the_main_language_follows() -> None:
    tenant_id, agent_id, token = await _tenant()
    async with _client(_app()) as http:
        response = await http.patch(
            f"/v1/agents/{agent_id}",
            json={"reply_languages": ["hi-IN", "en-IN", "te-IN"]},
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 200, response.text
    assert response.json()["language_primary"] == "hi-IN"
    assert response.json()["reply_languages"] == ["hi-IN", "en-IN", "te-IN"]
    async with tenant_session(tenant_id) as session:
        row = await _load_agent(session, tenant_id, agent_id)
    assert row["language_primary"] == "hi-IN"
    assert list(row["languages_extra"]) == ["en-IN", "te-IN"]


async def test_a_new_main_language_alone_leaves_the_others_and_is_not_repeated() -> None:
    _tenant_id, agent_id, token = await _tenant()
    headers = {"Authorization": f"Bearer {token}"}
    async with _client(_app()) as http:
        await http.patch(
            f"/v1/agents/{agent_id}", json={"reply_languages": ["te-IN", "en-IN"]}, headers=headers
        )
        response = await http.patch(
            f"/v1/agents/{agent_id}", json={"language_primary": "en-IN"}, headers=headers
        )
    assert response.status_code == 200, response.text
    assert await _roster_languages(token, agent_id) == ["en-IN"]


async def test_the_database_refuses_a_language_the_product_does_not_sell() -> None:
    tenant_id, agent_id, _token = await _tenant()
    with pytest.raises(Exception, match="ck_agents_languages_extra_offered"):
        async with tenant_session(tenant_id) as session:
            await session.execute(
                text("UPDATE agents SET languages_extra = ARRAY['bn-IN'] WHERE id = :aid"),
                {"aid": agent_id},
            )


async def test_a_refusal_names_its_reason_for_the_client() -> None:
    _tenant_id, agent_id, token = await _tenant()
    async with _client(_app()) as http:
        response = await http.patch(
            f"/v1/agents/{agent_id}",
            json={"reply_languages": ["te-IN", "te-IN"]},
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 422
    assert "only once" in response.text
    assert _code(response.json())

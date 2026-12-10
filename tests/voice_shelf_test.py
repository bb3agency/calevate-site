"""The voice shelf (W10.1, D-1053): an operator tags each voice's tone and gender, clients
filter by them, and an owner hears an offered Studio voice say the agent's own opening before
choosing it. A Clear voice cannot say it, and the answer says so instead of a sample.
"""

from __future__ import annotations

import uuid
from typing import Any
from uuid import UUID

import pytest
from apps.api.agents import engine_catalogue_routes, first_words_audio
from apps.api.agents.engine_catalogue_routes import engine_catalogue
from apps.api.agents.first_words_audio import CLEAR_AUDITION_REASON, NOT_STUDIO_RULE, router
from apps.api.core.context import Principal
from apps.api.core.errors import install_error_handlers
from apps.api.core.rbac import assert_policy_registry_complete
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.main import app
from calevate_shared.call_script import CallScript
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.call_handling_test import _tenant
from tests.engine_choice_test import _clear
from tests.first_words_audio_test import OPENING, _line
from tests.hosted_voice_fakes import CatalogueRows, HostingEngine, selected
from tests.studio_voice_tuning_test import _speaking


def _http() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://api")


def _first_words_app() -> AsyncClient:
    application = FastAPI()
    install_error_handlers(application)
    application.include_router(router)
    assert_policy_registry_complete(application)
    return AsyncClient(transport=ASGITransport(app=application), base_url="http://api")


@pytest.fixture
async def operator() -> dict[str, str]:
    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Ops', 'superadmin', now(), now())"
            ),
            {"id": admin_id},
        )
    return {"Authorization": f"Bearer dev:admin:{admin_id}"}


@pytest.fixture
def priced(monkeypatch: pytest.MonkeyPatch) -> None:
    keys = frozenset({"platform", "premium", "studio", "byok_voice"})

    async def _keys(session: Any, *, engine: str, at: Any) -> frozenset[str]:
        return keys

    monkeypatch.setattr(engine_catalogue_routes, "attested_rate_keys", _keys)
    monkeypatch.setattr(engine_catalogue_routes, "tts_price_is_billable", lambda provider: True)


@pytest.fixture
def studio_open(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _open(_session: object, *, tenant_id: UUID | None) -> bool:
        return True

    monkeypatch.setattr(first_words_audio, "studio_open_to", _open)


async def test_an_operator_tags_tone_and_gender_audited_and_clients_read_them(
    operator: dict[str, str], hosted_rows: CatalogueRows, priced: None
) -> None:
    voice = await _clear(hosted_rows, label="Anjali", accent="te-IN")
    with selected(HostingEngine()):
        async with _http() as http:
            tagged = await http.patch(
                "/v1/ops/voices/hosted/tags",
                headers=operator,
                # Sent out of order and twice: stored once each, in the vocabulary's order.
                json={"voice_id": voice, "tones": ["warm", "calm", "warm"], "gender_tag": "female"},
            )
            unknown = await http.patch(
                "/v1/ops/voices/hosted/tags",
                headers=operator,
                json={"voice_id": voice, "tones": ["sultry"]},
            )
        client = Principal(
            realm="client", user_id=uuid.uuid4(), tenant_id=uuid.uuid4(), role="owner"
        )
        catalogue = await engine_catalogue(client)
    assert tagged.status_code == 200, tagged.text
    assert tagged.json()["voice"]["tones"] == ["calm", "warm"]
    assert tagged.json()["voice"]["gender_tag"] == "female"
    assert unknown.status_code == 422, unknown.text
    async with untenanted_session() as session:
        audited = (
            await session.execute(
                text(
                    "SELECT count(*) FROM audit_log WHERE action = 'ops.hosted_voice_tags_set' "
                    "AND object_id = :v"
                ),
                {"v": voice},
            )
        ).scalar_one()
    assert audited == 1
    shelf = {v.voice_id: v for v in catalogue.voices}[voice]
    assert shelf.tones == ["calm", "warm"]
    assert shelf.gender == "female"
    # A platform voice speaks every agent language, Telugu as its own.
    assert shelf.native_language == "te-IN"
    assert set(shelf.languages) >= {"te-IN", "hi-IN", "en-IN"}


async def test_clearing_the_tags_leaves_the_listings_gender_in_force(
    operator: dict[str, str], hosted_rows: CatalogueRows
) -> None:
    voice = await hosted_rows.add("byok", label="Meera", accent="te")
    async with untenanted_session() as session:
        await session.execute(
            text("UPDATE platform_voice_catalog SET gender = 'Male' WHERE voice_id = :v"),
            {"v": voice},
        )
    with selected(HostingEngine()):
        async with _http() as http:
            await http.patch(
                "/v1/ops/voices/hosted/tags",
                headers=operator,
                json={"voice_id": voice, "tones": ["calm"], "gender_tag": "female"},
            )
            cleared = await http.patch(
                "/v1/ops/voices/hosted/tags",
                headers=operator,
                json={"voice_id": voice, "tones": [], "gender_tag": None},
            )
    body = cleared.json()["voice"]
    assert body["tones"] == [] and body["gender_tag"] is None and body["gender"] == "Male"
    async with untenanted_session() as session:
        from apps.api.agents.hosted_voices import read_hosted_voice

        row = await read_hosted_voice(session, voice)
    assert row.shelf_gender == "male"


async def _set_voice(tenant_id: UUID, agent_id: UUID, voice_id: str) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET engine_voice_id = :v WHERE id = :aid"),
            {"v": voice_id, "aid": agent_id},
        )


async def test_an_offered_studio_voice_says_the_agents_own_opening_and_nothing_is_saved(
    monkeypatch: pytest.MonkeyPatch, hosted_rows: CatalogueRows, studio_open: None
) -> None:
    tenant_id, agent_id, headers = await _tenant()
    clear = await _clear(hosted_rows, label="Anjali")
    await _set_voice(tenant_id, agent_id, clear)
    studio = await hosted_rows.add("byok", label="Meera", accent="te")
    monkeypatch.setattr(first_words_audio, "_CACHE_PREFIX", f"test:{uuid.uuid4().hex}:")
    await _line(tenant_id, agent_id, CallScript(opening_line=OPENING))
    engine = HostingEngine()
    _speaking(monkeypatch, engine)
    async with _first_words_app() as client:
        heard = await client.post(
            f"/v1/agents/{agent_id}/first-words", headers=headers, json={"voice_id": studio}
        )
    assert heard.status_code == 200, heard.text
    body = heard.json()
    assert body["playable"] is True and body["parts"]
    assert OPENING.split(".")[0] in body["text"]
    assert engine.preview_lines
    async with tenant_session(tenant_id) as session:
        kept = (
            await session.execute(
                text("SELECT engine_voice_id FROM agents WHERE id = :aid"), {"aid": agent_id}
            )
        ).scalar_one()
    assert kept == clear


async def test_a_clear_voice_says_plainly_it_cannot_say_the_opening(
    monkeypatch: pytest.MonkeyPatch, hosted_rows: CatalogueRows, studio_open: None
) -> None:
    tenant_id, agent_id, headers = await _tenant()
    clear = await _clear(hosted_rows, label="Kiran")
    await _line(tenant_id, agent_id, CallScript(opening_line=OPENING))
    engine = HostingEngine()
    _speaking(monkeypatch, engine)
    async with _first_words_app() as client:
        answer = await client.post(
            f"/v1/agents/{agent_id}/first-words", headers=headers, json={"voice_id": clear}
        )
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["playable"] is False and body["unavailable_rule"] == NOT_STUDIO_RULE
    assert body["unavailable_reason"] == CLEAR_AUDITION_REASON
    assert engine.preview_lines == []


async def test_a_voice_not_on_offer_or_studio_closed_to_the_account_is_refused(
    monkeypatch: pytest.MonkeyPatch, hosted_rows: CatalogueRows
) -> None:
    tenant_id, agent_id, headers = await _tenant()
    hidden = await hosted_rows.add("byok", label="Hidden", state="disabled")
    studio = await hosted_rows.add("byok", label="Meera")
    await _line(tenant_id, agent_id, CallScript(opening_line=OPENING))
    engine = HostingEngine()
    _speaking(monkeypatch, engine)

    async def _closed(_session: object, *, tenant_id: UUID | None) -> bool:
        return False

    monkeypatch.setattr(first_words_audio, "studio_open_to", _closed)
    path = f"/v1/agents/{agent_id}/first-words"
    async with _first_words_app() as client:
        not_offered = await client.post(path, headers=headers, json={"voice_id": hidden})
        closed = await client.post(path, headers=headers, json={"voice_id": studio})
    assert not_offered.status_code == 404, not_offered.text
    assert closed.status_code == 422, closed.text
    assert closed.json()["type"].endswith("/first_words_studio_not_open")
    assert engine.preview_lines == []

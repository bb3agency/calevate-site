"""How a Studio voice sounds on one agent: the operator's door and the client's (D-843)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from apps.api.agents import lifecycle, prompts, voice_tuning, voice_tuning_routes
from apps.api.agents.service import _load_agent, _to_config
from apps.api.agents.voice_tuning_routes import admin_router
from apps.api.agents.voice_tuning_routes import router as client_router
from apps.api.billing.plans import IST
from apps.api.core.errors import ProblemError, install_error_handlers
from apps.api.core.rbac import assert_policy_registry_complete
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.engine.bolna import BolnaEngine, _AgentVoice, _spoken
from apps.api.engine.vendor_http import EngineRejectedError, vendor_audio_request
from calevate_shared.engine import AgentConfig, ByokVoiceTuning
from calevate_shared.engine_scope import vendor_id
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from tests.agent_config_fixtures import _cfg
from tests.call_handling_test import _make_live, _operator, _runs, _tenant
from tests.engine_subjects.bolna import BolnaDouble, over
from tests.hosted_voice_fakes import HostingEngine

VOICE = "cv-1"
TUNED = ByokVoiceTuning(
    speed=Decimal("0.95"), volume=Decimal("1.40"), emotion="calm", model="sonic-3.6"
)


# --- what Bolna is sent ----------------------------------------------------------------


@pytest.fixture
def bolna_keys(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in ("sarvam_voice_api_key", "gemini_api_key", "cartesia_api_key"):
        monkeypatch.setattr(get_settings(), name, f"{name}-value")
    monkeypatch.setattr(get_settings(), "engine_actions_base_url", "https://api.calevate.example")
    yield


def _bolna_studio(tuning: ByokVoiceTuning | None) -> AgentConfig:
    # `cv-female` is a Cartesia voice `BolnaDouble` lists.
    return _cfg(
        engine_byok_voice_id="cv-female",
        engine_own_voice_key=True,
        engine_byok_voice_tuning=tuning,
        webhook_url="https://hooks.calevate.example/hooks/v1/engine/bolna",
    )


def _voice_configs(document: dict[str, Any]) -> list[dict[str, Any]]:
    tools = document["tasks"][0]["tools_config"]
    legs = [tools["synthesizer"]] + [
        entry["synthesizer"]
        for entry in tools.get("multilingual_config", {}).get("languages", {}).values()
    ]
    return [leg["provider_config"] for leg in legs]


@pytest.mark.usefixtures("bolna_keys")
async def test_a_studio_publish_carries_speed_and_dictionary_on_every_version() -> None:
    vendor = BolnaDouble()
    tuning = TUNED.model_copy(update={"dictionary_id": "pdict_1"})
    ref = await over(vendor).create_agent(_bolna_studio(tuning))
    raw = vendor_id(ref)
    for document in (vendor.agents[raw], vendor.placed(raw)["body"]["agent_config"]):
        for config in _voice_configs(document):
            assert (config["speed"], config["pronunciation_dict_id"]) == (0.95, "pdict_1")


def test_the_model_an_operator_picked_is_the_one_spoken() -> None:
    cfg = _bolna_studio(ByokVoiceTuning(model="sonic-3.5"))
    voice = _AgentVoice(spoken=_spoken(cfg), name="Asha")
    assert BolnaEngine._synthesizer(cfg, voice, "te")["provider_config"]["model"] == "sonic-3.5"


@pytest.mark.usefixtures("bolna_keys")
async def test_a_speed_moved_on_bolna_is_voice_drift_and_is_put_back() -> None:
    vendor = BolnaDouble()
    engine, cfg = over(vendor), _bolna_studio(TUNED)
    ref = await engine.create_agent(cfg)
    raw = vendor_id(ref)
    vendor.agents[raw]["tasks"][0]["tools_config"]["synthesizer"]["provider_config"]["speed"] = 1.2
    assert await engine.settings_drift(ref, cfg) == ["voice"]
    await engine.repair_settings(ref, cfg, ["voice"])
    assert await engine.settings_drift(ref, cfg) == []


async def test_a_samples_audio_request_refuses_a_vendor_error_like_any_other() -> None:
    client = httpx.AsyncClient(
        base_url="https://api.cartesia.ai",
        transport=httpx.MockTransport(lambda r: httpx.Response(502, json={"error": "x"})),
    )
    with pytest.raises(EngineRejectedError):
        await vendor_audio_request(client, "POST", "/x", engine="cartesia", route="/x")


# --- what may be chosen --------------------------------------------------------------


@pytest.mark.parametrize(
    ("values", "code"),
    [
        ({"speed": "0.5"}, "voice_speed_out_of_range"),
        ({"speed": "0.955"}, "voice_speed_out_of_range"),
        ({"volume": "2.5"}, "voice_volume_out_of_range"),
        ({"emotion": "furious"}, "voice_emotion_unknown"),
        ({"model": "sonic-1"}, "voice_model_unknown"),
        ({"dictionary_id": "a b"}, "voice_dictionary_id_invalid"),
        ({"model": "sonic-2", "emotion": "calm"}, "voice_tuning_needs_newer_model"),
    ],
)
def test_what_the_platform_refuses_is_refused_first(values: dict[str, str], code: str) -> None:
    with pytest.raises(ProblemError) as caught:
        voice_tuning.refuse_invalid_tuning(voice_tuning.tuning_of(values))
    assert caught.value.code == code


def test_the_older_model_alone_and_a_dictionary_are_accepted() -> None:
    voice_tuning.refuse_invalid_tuning(
        voice_tuning.tuning_of({"model": "sonic-2", "dictionary_id": "pdict_123"})
    )


# --- storage, routes, publish ----------------------------------------------------------


def _client() -> AsyncClient:
    application = FastAPI()
    install_error_handlers(application)
    application.include_router(admin_router)
    assert_policy_registry_complete(application)
    return AsyncClient(transport=ASGITransport(app=application), base_url="http://api")


async def _studio_agent() -> tuple[uuid.UUID, uuid.UUID]:
    tenant_id, agent_id, _headers = await _tenant()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET engine_voice_id = :v WHERE id = :aid"),
            {"v": f"byok:{VOICE}", "aid": agent_id},
        )
    return tenant_id, agent_id


def _path(tenant_id: uuid.UUID, agent_id: uuid.UUID) -> str:
    return f"/v1/admin/tenants/{tenant_id}/agents/{agent_id}/voice-tuning"


async def test_the_columns_refuse_what_the_platform_refuses() -> None:
    tenant_id, agent_id = await _studio_agent()
    for assignment in (
        "studio_voice_speed = 1.6",
        "studio_voice_volume = 0.4",
        "studio_voice_emotion = 'furious'",
        "studio_voice_model = 'sonic-1'",
        "studio_voice_dictionary_id = 'a b'",
        "studio_voice_model = 'sonic-2', studio_voice_speed = 1.0",
    ):
        with pytest.raises(IntegrityError):
            async with tenant_session(tenant_id) as session:
                await session.execute(
                    text(f"UPDATE agents SET {assignment} WHERE id = :aid"), {"aid": agent_id}
                )


async def test_an_operator_sets_and_clears_settings_audited_and_applied_live() -> None:
    tenant_id, agent_id = await _studio_agent()
    await _make_live(tenant_id, agent_id)
    operator = await _operator()
    async with _client() as client:
        first = await client.get(_path(tenant_id, agent_id), headers=operator)
        assert first.status_code == 200, first.text
        assert first.json()["studio"] is True and first.json()["speed"] is None
        assert "sonic-3.6" in first.json()["options"]["models"]

        saved = await client.patch(
            _path(tenant_id, agent_id),
            headers=operator,
            json={"speed": 0.95, "emotion": "calm"},
        )
        assert saved.status_code == 200, saved.text
        assert (Decimal(saved.json()["speed"]), saved.json()["emotion"]) == (
            Decimal("0.95"),
            "calm",
        )
        # A field left out is kept; null clears one.
        cleared = await client.patch(
            _path(tenant_id, agent_id), headers=operator, json={"emotion": None}
        )
        assert cleared.json()["emotion"] is None
        assert Decimal(cleared.json()["speed"]) == Decimal("0.95")

        refused = await client.patch(
            _path(tenant_id, agent_id), headers=operator, json={"volume": 3}
        )
        assert refused.status_code == 422, refused.text
        assert refused.json()["type"].endswith("/voice_volume_out_of_range")

    assert [reasons for _scope, _aid, reasons in await _runs(tenant_id)] == [["voice_tuning"]]
    async with tenant_session(tenant_id) as session:
        actions = (
            await session.execute(
                text(
                    "SELECT action FROM audit_log WHERE tenant_id = :tid "
                    "AND action = 'admin.agent_voice_tuning_set'"
                ),
                {"tid": tenant_id},
            )
        ).all()
    assert len(actions) == 2


async def test_an_agent_on_a_platform_voice_takes_its_speed_only() -> None:
    tenant_id, agent_id, _headers = await _tenant()
    operator = await _operator()
    async with _client() as client:
        refused = await client.patch(
            _path(tenant_id, agent_id), headers=operator, json={"volume": 1.1}
        )
        assert refused.status_code == 422, refused.text
        assert refused.json()["type"].endswith("/voice_tuning_needs_studio_voice")
        saved = await client.patch(
            _path(tenant_id, agent_id), headers=operator, json={"speed": 1.1}
        )
        assert saved.status_code == 200, saved.text
        body = saved.json()
        assert body["studio"] is False and Decimal(body["speed"]) == Decimal("1.10")
        assert (body["options"]["speed_min"], body["options"]["speed_max"]) == ("0.7", "1.3")


async def test_a_client_cannot_reach_the_operator_routes() -> None:
    tenant_id, agent_id, headers = await _tenant()
    async with _client() as client:
        got = await client.get(_path(tenant_id, agent_id), headers=headers)
    assert got.status_code in (401, 403)


async def test_the_publish_config_carries_the_settings_for_a_studio_voice_only() -> None:
    tenant_id, agent_id = await _studio_agent()
    async with tenant_session(tenant_id) as session:
        await voice_tuning.set_voice_tuning(
            session, tenant_id=tenant_id, agent_id=agent_id, changes={"volume": "1.40"}
        )
        row = await _load_agent(session, tenant_id, agent_id)
    tuning = voice_tuning.config_tuning(row["voice_tuning"], byok_voice_id=VOICE)
    assert tuning is not None and tuning.volume == Decimal("1.40")
    assert voice_tuning.config_tuning(row["voice_tuning"], byok_voice_id=None) is None
    # Nothing set is no tuning at all, so an untuned agent publishes as before.
    assert voice_tuning.config_tuning((None,) * 5, byok_voice_id=VOICE) is None


async def test_the_config_built_for_publish_names_the_settings() -> None:
    tenant_id, agent_id = await _studio_agent()
    async with tenant_session(tenant_id) as session:
        await prompts.write_prompt_version(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            body="Greet the caller and take their order.",
            notes=None,
            created_by=None,
        )
        await voice_tuning.set_voice_tuning(
            session, tenant_id=tenant_id, agent_id=agent_id, changes={"emotion": "happy"}
        )
        row = await _load_agent(session, tenant_id, agent_id)
    cfg = _to_config(tenant_id, row, engine=HostingEngine())
    assert cfg.engine_byok_voice_id == VOICE
    assert cfg.engine_byok_voice_tuning == ByokVoiceTuning(emotion="happy")
    # Excluded from dumps, so stored configs and their digests do not move.
    assert "engine_byok_voice_tuning" not in cfg.model_dump()


async def test_the_preview_speaks_the_agents_studio_voice_with_the_settings_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, agent_id = await _studio_agent()
    engine = HostingEngine()
    monkeypatch.setattr(voice_tuning_routes, "get_engine", lambda: engine)
    operator = await _operator()
    async with _client() as client:
        heard = await client.post(
            f"{_path(tenant_id, agent_id)}/preview",
            headers=operator,
            json={"volume": 1.4, "emotion": "calm"},
        )
        assert heard.status_code == 200, heard.text
        assert heard.headers["content-type"] == "audio/mpeg"
        refused = await client.post(
            f"{_path(tenant_id, agent_id)}/preview", headers=operator, json={"speed": 9}
        )
        assert refused.status_code == 422
    assert engine.previews == [VOICE]
    [tuning] = engine.preview_tunings
    assert tuning is not None and (tuning.volume, tuning.emotion) == (Decimal("1.4"), "calm")


# --- the client's door (D-843) -----------------------------------------------------------


def _client_app() -> AsyncClient:
    application = FastAPI()
    install_error_handlers(application)
    application.include_router(client_router)
    application.include_router(admin_router)
    assert_policy_registry_complete(application)
    return AsyncClient(transport=ASGITransport(app=application), base_url="http://api")


async def _studio_client_agent() -> tuple[uuid.UUID, uuid.UUID, dict[str, str]]:
    tenant_id, agent_id, headers = await _tenant()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET engine_voice_id = :v WHERE id = :aid"),
            {"v": f"byok:{VOICE}", "aid": agent_id},
        )
    return tenant_id, agent_id, headers


def _speaking(monkeypatch: pytest.MonkeyPatch, engine: HostingEngine) -> None:
    monkeypatch.setattr(voice_tuning_routes, "get_engine", lambda: engine)


_VENDOR = ("cartesia", "sonic", "bolna")


async def test_a_client_sets_speed_loudness_and_emotion_audited_and_applied_live() -> None:
    tenant_id, agent_id, headers = await _studio_client_agent()
    await _make_live(tenant_id, agent_id)
    path = f"/v1/agents/{agent_id}/voice-tuning"
    async with _client_app() as client:
        first = await client.get(path, headers=headers)
        assert first.status_code == 200, first.text
        body = first.json()
        assert body["studio"] is True and body["speed"] is None
        assert "model" not in body and "dictionary_id" not in body
        assert body["options"]["emotions"] == list(voice_tuning.EMOTIONS)
        assert body["previews_left_today"] == voice_tuning.CLIENT_PREVIEWS_PER_DAY

        saved = await client.patch(
            path, headers=headers, json={"speed": 1.2, "volume": 0.8, "emotion": "happy"}
        )
        assert saved.status_code == 200, saved.text
        assert (Decimal(saved.json()["speed"]), saved.json()["emotion"]) == (
            Decimal("1.20"),
            "happy",
        )
        cleared = await client.patch(path, headers=headers, json={"emotion": None})
        assert cleared.json()["emotion"] is None
        assert Decimal(cleared.json()["volume"]) == Decimal("0.80")

    assert [reasons for _scope, _aid, reasons in await _runs(tenant_id)] == [["voice_tuning"]]
    async with tenant_session(tenant_id) as session:
        actions = (
            await session.execute(
                text(
                    "SELECT count(*) FROM audit_log WHERE tenant_id = :tid "
                    "AND action = 'agent.voice_tuning_set'"
                ),
                {"tid": tenant_id},
            )
        ).scalar_one()
    assert actions == 2


@pytest.mark.parametrize("field", [{"model": "sonic-3.6"}, {"dictionary_id": "pdict_123"}])
async def test_a_client_cannot_set_the_model_or_the_dictionary(field: dict[str, str]) -> None:
    tenant_id, agent_id, headers = await _studio_client_agent()
    async with _client_app() as client:
        refused = await client.patch(
            f"/v1/agents/{agent_id}/voice-tuning", headers=headers, json=field
        )
    assert refused.status_code == 422, refused.text
    async with tenant_session(tenant_id) as session:
        state = await voice_tuning.read_voice_tuning(session, agent_id)
    assert state.tuning.is_empty


async def test_a_clients_refusals_name_no_provider_or_model() -> None:
    tenant_id, agent_id, headers = await _studio_client_agent()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET studio_voice_model = 'sonic-2' WHERE id = :aid"),
            {"aid": agent_id},
        )
    async with _client_app() as client:
        refused = await client.patch(
            f"/v1/agents/{agent_id}/voice-tuning", headers=headers, json={"emotion": "calm"}
        )
    assert refused.status_code == 422, refused.text
    assert refused.json()["type"].endswith("/voice_tuning_needs_newer_model")
    assert not any(word in refused.text.lower() for word in _VENDOR)


async def test_a_neighbours_agent_is_not_found() -> None:
    _tenant_a, agent_a, _headers_a = await _studio_client_agent()
    _tenant_b, _agent_b, headers_b = await _studio_client_agent()
    async with _client_app() as client:
        for method, suffix, body in (
            ("GET", "", None),
            ("PATCH", "", {"speed": 1.1}),
            ("POST", "/preview", {"speed": 1.1}),
        ):
            got = await client.request(
                method, f"/v1/agents/{agent_a}/voice-tuning{suffix}", headers=headers_b, json=body
            )
            assert got.status_code == 404, (method, got.text)


async def test_a_client_hears_a_fixed_line_and_the_21st_sample_of_the_day_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, agent_id, headers = await _studio_client_agent()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET studio_voice_model = 'sonic-3.5' WHERE id = :aid"),
            {"aid": agent_id},
        )
    engine = HostingEngine()
    _speaking(monkeypatch, engine)
    await get_redis().set(
        voice_tuning._preview_key(tenant_id, None), voice_tuning.CLIENT_PREVIEWS_PER_DAY - 1
    )
    path = f"/v1/agents/{agent_id}/voice-tuning/preview"
    async with _client_app() as client:
        heard = await client.post(path, headers=headers, json={"emotion": "sad"})
        assert heard.status_code == 200, heard.text
        refused = await client.post(path, headers=headers, json={"emotion": "sad"})
        left = (await client.get(f"/v1/agents/{agent_id}/voice-tuning", headers=headers)).json()
    assert refused.status_code == 429, refused.text
    assert refused.json()["type"].endswith("/voice_preview_daily_cap")
    assert left["previews_left_today"] == 0
    assert engine.previews == [VOICE]
    # The saved model travels with the sample; the emotion is the one the client sent.
    [tuning] = engine.preview_tunings
    assert tuning is not None and (tuning.emotion, tuning.model) == ("sad", "sonic-3.5")
    # A fixed line in the agent's main language, never anything the client sent.
    [(line, language)] = engine.preview_lines
    assert language == "te-IN"
    assert line is not None and "Call Handling Store" in line
    assert line == voice_tuning.sample_line(
        language="te-IN", direction="inbound", business="Call Handling Store"
    )


async def test_a_sample_the_voice_refuses_is_not_counted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _tenant_id, agent_id, headers = await _studio_client_agent()

    class _KeepsItsPace(HostingEngine):
        async def preview_own_key_voice(self, **_kwargs: Any) -> Any:
            raise ProblemError(
                kind="business_rule",
                code="voice_speed_not_for_this_voice",
                title="This voice's speed cannot be changed",
                detail="This voice keeps the pace it was recorded at.",
            )

    _speaking(monkeypatch, _KeepsItsPace())
    async with _client_app() as client:
        refused = await client.post(
            f"/v1/agents/{agent_id}/voice-tuning/preview", headers=headers, json={"speed": 1.3}
        )
        left = (await client.get(f"/v1/agents/{agent_id}/voice-tuning", headers=headers)).json()
    assert refused.json()["type"].endswith("/voice_speed_not_for_this_voice")
    assert left["previews_left_today"] == voice_tuning.CLIENT_PREVIEWS_PER_DAY


async def test_a_refund_across_ist_midnight_lands_on_the_day_it_was_counted() -> None:

    tenant_id = uuid.uuid4()
    late = datetime(2026, 10, 26, 23, 59, 59, tzinfo=IST)
    next_day = voice_tuning._preview_key(tenant_id, datetime(2026, 10, 27, 0, 0, 1, tzinfo=IST))
    redis = get_redis()
    counted = await voice_tuning.take_client_preview(tenant_id, now=late)
    await voice_tuning.refund_client_preview(counted)
    assert int(await redis.get(counted) or 0) == 0
    assert await redis.get(next_day) is None
    # A counter already gone is not recreated at -1 with no expiry.
    await redis.delete(counted)
    await voice_tuning.refund_client_preview(counted)
    assert await redis.exists(counted) == 0


# --- the default emotion (D-843) -----------------------------------------------------------


async def _choose_voice(
    monkeypatch: pytest.MonkeyPatch, tenant_id: uuid.UUID, agent_id: uuid.UUID, voice: str
) -> str | None:
    # Whether the voice may be chosen is `engine_choice`'s subject, not this one.
    async def _any_choice(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(lifecycle, "_check_engine_choice", _any_choice)
    async with tenant_session(tenant_id) as session:
        await lifecycle.update_agent(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            engine_voice_id=voice,
            set_engine_voice_id=True,
        )
        emotion = (
            await session.execute(
                text("SELECT studio_voice_emotion FROM agents WHERE id = :aid"), {"aid": agent_id}
            )
        ).scalar_one()
    return None if emotion is None else str(emotion)


async def test_an_emotion_a_person_set_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_id, agent_id, _headers = await _tenant()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET studio_voice_emotion = 'happy' WHERE id = :aid"),
            {"aid": agent_id},
        )
    assert await _choose_voice(monkeypatch, tenant_id, agent_id, f"byok:{VOICE}") == "happy"


async def test_moving_between_studio_voices_keeps_a_chosen_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, agent_id, _headers = await _studio_client_agent()
    assert await _choose_voice(monkeypatch, tenant_id, agent_id, "byok:cv-2") is None

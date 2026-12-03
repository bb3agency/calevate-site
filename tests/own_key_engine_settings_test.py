"""Keys, probes and readiness of the engines that run on our own keys (D-1097)."""

from __future__ import annotations

import base64

import httpx
import pytest
from apps.api.core.settings import (
    get_settings,
    own_key_engine_missing,
    runtime_config_missing_keys,
    webhook_receiver_missing_keys,
)
from apps.api.engine import engine_named, reset_engine_cache
from apps.api.ops import secret_probes
from apps.api.ops.secret_probes import probe_credential
from calevate_shared.config import Settings


def _cfg(**changes: object) -> Settings:
    held = {
        "sarvam_voice_api_key": "s",
        "gemini_api_key": "g",
        "voice_worker_stream_url": "wss://calls.example.com",
        "voice_worker_api_token": "t" * 40,
        "plivo_auth_id": "MA1",
        "plivo_auth_token": "p",
    }
    return get_settings().model_copy(update={**held, **changes})


# --- readiness ------------------------------------------------------------------------------


def test_our_own_loop_names_the_chosen_carriers_keys() -> None:
    assert own_key_engine_missing(_cfg(engine="pipecat")) == []
    assert own_key_engine_missing(_cfg(engine="pipecat", plivo_auth_token=None)) == [
        "plivo_auth_token"
    ]
    assert own_key_engine_missing(_cfg(engine="pipecat", carrier="exotel")) == [
        "exotel_account_sid",
        "exotel_api_key",
        "exotel_api_token",
        "exotel_flow_id",
    ]


def test_bolna_needs_our_speech_and_model_keys_and_no_carrier_of_ours() -> None:
    cfg = _cfg(engine="bolna", plivo_auth_token=None, gemini_api_key=None)
    assert own_key_engine_missing(cfg) == ["gemini_api_key"]


def test_thinnest_needs_none_of_them() -> None:
    assert own_key_engine_missing(_cfg(engine="thinnest", sarvam_voice_api_key=None)) == []


@pytest.mark.parametrize("engine", ["thinnest", "bolna", "pipecat"])
def test_every_real_engine_needs_the_intake_key_and_public_addresses(engine: str) -> None:
    cfg = _cfg(
        engine=engine,
        app_env="prod",
        engine_intake_kek=None,
        webhook_base_url="http://localhost:8100",
        engine_actions_base_url=None,
    )
    missing = runtime_config_missing_keys(cfg)
    assert {"ENGINE_INTAKE_KEK", "WEBHOOK_BASE_URL", "ENGINE_ACTIONS_BASE_URL"} <= set(missing)
    assert "ENGINE_INTAKE_KEK" in webhook_receiver_missing_keys(cfg)


def test_the_receiver_needs_the_loops_address_only_on_our_own_loop() -> None:
    assert webhook_receiver_missing_keys(_cfg(engine="pipecat", voice_worker_stream_url=None)) == [
        "VOICE_WORKER_STREAM_URL"
    ]
    assert webhook_receiver_missing_keys(_cfg(engine="bolna", voice_worker_stream_url=None)) == []


# --- a key saved in the console -------------------------------------------------------------


def test_a_bolna_key_saved_in_the_console_reaches_the_next_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reset_engine_cache()
    monkeypatch.setattr(get_settings(), "bolna_api_key", None)
    assert engine_named("bolna").holds_credentials() is False
    monkeypatch.setattr(get_settings(), "bolna_api_key", "first")
    held = engine_named("bolna")
    assert held.holds_credentials() is True
    assert engine_named("bolna") is held
    monkeypatch.setattr(get_settings(), "bolna_api_key", "second")
    assert engine_named("bolna") is not held
    reset_engine_cache()


# --- probes ---------------------------------------------------------------------------------


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        secret_probes.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    return seen


def _basic(user: str, password: str) -> str:
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


async def test_bolna_is_asked_for_our_account(asked: list[httpx.Request]) -> None:
    assert (await probe_credential("bolna_api_key", "candidate")).outcome == "accepted"
    assert str(asked[0].url) == "https://api.bolna.ai/user/me"
    assert asked[0].headers["authorization"] == "Bearer candidate"


async def test_plivos_token_is_tried_with_the_saved_id(
    asked: list[httpx.Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "plivo_auth_id", None)
    waiting = await probe_credential("plivo_auth_token", "candidate")
    assert waiting.outcome == "incomplete"
    assert "Plivo auth ID" in waiting.detail
    assert asked == []

    monkeypatch.setattr(get_settings(), "plivo_auth_id", "MA1")
    assert (await probe_credential("plivo_auth_token", "candidate")).outcome == "accepted"
    assert str(asked[0].url) == "https://api.plivo.com/v1/Account/MA1/"
    assert asked[0].headers["authorization"] == _basic("MA1", "candidate")


async def test_each_half_of_exotels_pair_is_tried_with_the_other(
    asked: list[httpx.Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "exotel_account_sid", "acct1")
    monkeypatch.setattr(get_settings(), "exotel_api_key", "key1")
    monkeypatch.setattr(get_settings(), "exotel_api_token", None)
    assert (await probe_credential("exotel_api_key", "candidate")).outcome == "incomplete"
    assert (await probe_credential("exotel_api_token", "candidate")).outcome == "accepted"
    assert asked[0].url.host == "api.in.exotel.com"
    assert asked[0].url.path == "/v2_beta/Accounts/acct1/IncomingPhoneNumbers"
    assert asked[0].headers["authorization"] == _basic("key1", "candidate")

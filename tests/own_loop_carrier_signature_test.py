"""A stream on our own server opens a call only with Plivo's signature over its address
(`worker/voice_service._carrier_signed`). Past that gate the claim is judged as always, so a
stream that passes it is refused here for its unsigned claim instead."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from typing import Any

import pytest
from apps.api.core.alerting import alert_scope
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.reliability import carrier_signing
from apps.api.reliability.call_claims import placed_claim, stream_address
from apps.api.worker import voice_service as service
from calevate_shared.plivo_signature import signature
from calevate_shared.voice_session import CarrierSignature, OpenSession, RefusedSession
from tests.own_loop_fakes import LOOP_SETTINGS

NONCE = "a-nonce-of-plivos"
TOKEN = str(LOOP_SETTINGS["plivo_auth_token"])
CALL = "plivo-call-1"
#: Gets past the gate and no further: no call row is needed to tell the two refusals apart.
PAST_THE_GATE = "claim_not_ours"


@pytest.fixture(autouse=True)
async def _loop_settings(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    for name, value in LOOP_SETTINGS.items():
        monkeypatch.setattr(get_settings(), name, value)
    await get_redis().delete(carrier_signing.KEY)
    carrier_signing.forget()
    yield
    await get_redis().delete(carrier_signing.KEY)
    carrier_signing.forget()


def _address() -> str:
    claim = placed_claim("pipecat:00000000-0000-7000-8000-000000000001:x", carrier_call_id=CALL)
    return stream_address(get_settings(), "plivo", claim=claim)


def _sent(**changed: str) -> CarrierSignature:
    address = _address()
    stated = {
        "query": address.partition("?")[2],
        "nonce": NONCE,
        "signature": signature(TOKEN, "GET", address, NONCE),
        "main_signature": "",
    }
    return CarrierSignature(**{**stated, **changed})


async def _refused_for(signed: CarrierSignature | None, carrier: Any = "plivo") -> str:
    request = OpenSession(
        carrier=carrier,
        carrier_call_id=CALL,
        claim="not-a-claim",
        signature="0" * 22,
        announces=True,
        carrier_signature=signed,
    )
    with alert_scope() as raised:
        answer = await service.open_session(request)
    assert isinstance(answer, RefusedSession)
    if answer.reason == "carrier_unsigned":
        assert raised == ["voice_call_refused"]
    return answer.reason


async def test_a_stream_plivo_signed_gets_past_the_gate() -> None:
    assert await _refused_for(_sent()) == PAST_THE_GATE


async def test_the_main_account_signature_alone_is_enough() -> None:
    good = _sent().signature
    assert await _refused_for(_sent(signature="", main_signature=good)) == PAST_THE_GATE


async def test_a_client_sub_account_numbers_stream_is_taken_on_the_main_signature() -> None:
    """A client's number lives in its own sub-account (D-1126): Plivo signs V3 with that
    sub-account's token, which we never hold, and Ma-V3 with our main one."""
    address, good = _address(), _sent().signature
    theirs = signature("a-sub-account-token", "GET", address, NONCE)
    assert await _refused_for(_sent(signature=theirs, main_signature=good)) == PAST_THE_GATE
    assert await _refused_for(_sent(signature=theirs, main_signature=theirs)) == "carrier_unsigned"


async def test_a_rotated_pair_of_signatures_is_enough() -> None:
    assert await _refused_for(_sent(signature=f"c29tZQ==,{_sent().signature}")) == PAST_THE_GATE


@pytest.mark.parametrize(
    "wrong",
    [
        {"signature": "", "nonce": ""},
        {"signature": ""},
        {
            "signature": signature(
                "another-accounts-token", "GET", "wss://loop.example.test/ws/plivo", NONCE
            )
        },
        {"query": "body=somebody-elses"},
        {"nonce": "a-nonce-plivo-did-not-sign"},
    ],
)
async def test_an_unsigned_or_wrongly_signed_stream_opens_nothing(wrong: dict[str, str]) -> None:
    assert await _refused_for(_sent(**wrong)) == "carrier_unsigned"


async def test_without_our_plivo_token_nothing_signed_is_taken(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    signed = _sent()
    monkeypatch.setattr(get_settings(), "plivo_auth_token", "")
    assert await _refused_for(signed) == "carrier_unsigned"


async def test_a_stream_signed_with_the_token_just_replaced_is_taken_for_an_hour(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Plivo signs with both tokens while both are active; voice-runtime's routes accept the
    replaced one for `RETIRED_S`, and the stream must too or calls placed in that hour fail."""
    replaced = _sent()
    await carrier_signing.keep_plivo_token(TOKEN)
    await carrier_signing.keep_plivo_token("the-new-token")
    carrier_signing.forget()
    monkeypatch.setattr(get_settings(), "plivo_auth_token", "the-new-token")
    assert await _refused_for(replaced) == PAST_THE_GATE

    later = time.time() + carrier_signing.RETIRED_S + 1
    monkeypatch.setattr(carrier_signing.time, "time", lambda: later)
    carrier_signing.forget()
    assert await _refused_for(replaced) == "carrier_unsigned"


async def test_a_loop_that_cannot_see_plivos_request_is_judged_by_our_claim_alone() -> None:
    """Pipecat Cloud's gateway hands the bot a socket of its own, so nothing is sent at all."""
    assert await _refused_for(None) == PAST_THE_GATE


async def test_exotel_is_not_asked_for_plivos_signature() -> None:
    assert await _refused_for(CarrierSignature(), carrier="exotel") == PAST_THE_GATE

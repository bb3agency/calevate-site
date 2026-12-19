"""Whole calls: the real server, a phone that speaks and listens in real time, and a double
behind every provider."""

from __future__ import annotations

import asyncio
import hashlib
import io
import struct
import wave

import pytest
from whyb_shared.loop_places import shared_build

from voice_worker_tests.conftest import OPENING, PROMPT, Stand, report_of, said_by
from voice_worker_tests.doubles import Reply
from voice_worker_tests.fake_carrier import claim_query, short_claim


@pytest.mark.parametrize(
    ("carrier", "voice"),
    [("plivo", "sarvam"), ("plivo", "cartesia"), ("exotel", "sarvam"), ("exotel", "cartesia")],
)
async def test_a_call_from_hello_to_its_report(stand: Stand, carrier: str, voice: str) -> None:
    key, call = stand.call(
        Reply(["We are open ", "from nine to six. ", "Anything else?"]),
        words=("when are you open",),
        voice=voice,
    )
    phone = await stand.phone(key, carrier)  # type: ignore[arg-type]
    await phone.until_agent_stops()
    phone.say(1.0)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)

    assert report["engine_call_id"] == f"pipecat:t:{key}"
    assert report["end_reason"] == "caller_hung_up"
    assert report["failed_provider"] == ""
    assert report["prompt_sha256"] == hashlib.sha256(PROMPT.encode()).hexdigest()
    assert said_by(report, "agent") == [
        OPENING,
        "We are open from nine to six. Anything else?",
    ]
    assert said_by(report, "caller") == ["when are you open"]
    assert report["interruptions"] == 0

    opened = call.opened[0]
    assert opened["carrier"] == carrier
    if carrier == "exotel":
        assert opened["from_number"] == "+919876543210"

    # The model saw the opening as said, and only the conversation.
    asked = call.asked[0]
    assert asked["systemInstruction"]["parts"][0]["text"] == PROMPT
    turns = [(c["role"], c["parts"][0]["text"]) for c in asked["contents"]]
    assert turns == [("model", OPENING), ("user", "when are you open")]
    # Google reads either spelling of a field.
    assert set(asked["generationConfig"]["thinkingConfig"].values()) == {0}

    timing = report["timings"][0]
    assert 0 < timing["first_token_ms"] <= timing["first_audio_ms"] < 1500
    assert timing["filler_first"] is False

    spend = report["spend"]
    assert spend["spoken_characters"] == sum(map(len, call.spoken))
    assert (spend["input_tokens"], spend["cached_input_tokens"]) == (1000, 600)
    assert spend["output_tokens"] == 30
    assert spend["heard_seconds"] == pytest.approx((report_seconds(report)), abs=1.5), (
        "all of the caller's audio goes to the hearing and is counted"
    )

    # Both carriers' smallest message, and nothing smaller.
    assert phone.chunk_sizes == ({320} if carrier == "plivo" else {3200})

    # The recording holds both sides, the caller on the left, in step with the call.
    assert report["recorded"] is True
    assert call.recording_type == "audio/wav"
    with wave.open(io.BytesIO(call.recording)) as audio:
        assert (audio.getnchannels(), audio.getframerate()) == (2, 8000)
        seconds = audio.getnframes() / 8000
        samples = struct.unpack(f"<{audio.getnframes() * 2}h", audio.readframes(1 << 30))
    assert seconds == pytest.approx(report_seconds(report), abs=1.0)
    caller_turn = next(t for t in report["turns"] if t["speaker"] == "caller")
    agent_turn = report["turns"][0]
    assert loudest(samples, 0, caller_turn) > 5000 and loudest(samples, 1, caller_turn) < 100
    assert loudest(samples, 1, agent_turn) > 5000 and loudest(samples, 0, agent_turn) < 100


def report_seconds(report: dict) -> float:  # type: ignore[type-arg]
    from datetime import datetime

    began, ended = (datetime.fromisoformat(report[k]) for k in ("answered_at", "ended_at"))
    return (ended - began).total_seconds()


def loudest(samples: tuple[int, ...], side: int, turn: dict) -> int:  # type: ignore[type-arg]
    """The loudest sample of one side in the middle of a turn."""
    middle = (turn["start_ms"] + turn["end_ms"]) // 2
    at = middle * 8
    return max(abs(s) for s in samples[side::2][at : at + 800])


async def test_two_calls_at_once_do_not_meet(stand: Stand) -> None:
    one, first = stand.call("Reply to the first.", words=("first caller",))
    two, second = stand.call("Reply to the second.", words=("second caller",))
    phones = await asyncio.gather(stand.phone(one), stand.phone(two, "exotel"))
    await asyncio.gather(*(p.until_agent_stops() for p in phones))
    for phone in phones:
        phone.say(0.8)
    await asyncio.gather(*(p.until_agent_stops() for p in phones))
    await asyncio.gather(*(p.hang_up() for p in phones))
    reports = await asyncio.gather(report_of(first), report_of(second))
    assert [said_by(r, "caller") for r in reports] == [["first caller"], ["second caller"]]
    assert [said_by(r, "agent")[-1] for r in reports] == [
        "Reply to the first.",
        "Reply to the second.",
    ]


@pytest.mark.parametrize("stripped", [True, False])
async def test_an_exotel_call_is_known_from_its_first_message(stand: Stand, stripped: bool) -> None:
    """Exotel may take the parameters off the address and give them back in `start`."""
    key, call = stand.call()
    query = "" if stripped else "c=somebody-elses.signed"
    phone = await stand.phone(key, "exotel", query=query, parameters=short_claim(key))
    await phone.until_agent_speaks()
    await phone.hang_up()
    await report_of(call)
    assert (call.opened[0]["claim"], call.opened[0]["signature"]) == (key, "signed")


async def test_plivos_signature_goes_to_our_api_with_the_address_it_signed(stand: Stand) -> None:
    """The loop holds no Plivo key, so what Plivo signed travels to the API that does."""
    key, call = stand.call()
    signed = {
        "X-Plivo-Signature-V3": "sig-1,sig-2",
        "X-Plivo-Signature-Ma-V3": "main-sig",
        "X-Plivo-Signature-V3-Nonce": "nonce-1",
    }
    phone = await stand.phone(key, query=claim_query(key) + "&serviceHost=x.y", headers=signed)
    await phone.until_agent_speaks()
    await phone.hang_up()
    await report_of(call)
    assert call.opened[0]["carrier_signature"] == {
        "query": claim_query(key) + "&serviceHost=x.y",
        "nonce": "nonce-1",
        "signature": "sig-1,sig-2",
        "main_signature": "main-sig",
    }


@pytest.mark.parametrize("carrier", ["plivo", "exotel"])
async def test_a_call_on_our_own_server_says_so_and_which_build_took_it(
    stand: Stand, carrier: str
) -> None:
    """Hosting is charged by this word, on either phone company."""
    key, call = stand.call()
    parameters = short_claim(key) if carrier == "exotel" else None
    phone = await stand.phone(key, carrier, parameters=parameters)  # type: ignore[arg-type]
    await phone.until_agent_speaks()
    await phone.hang_up()
    await report_of(call)
    assert (call.opened[0]["place"], call.opened[0]["build"]) == ("own_server", shared_build())


async def test_an_exotel_stream_carries_no_plivo_signature(stand: Stand) -> None:
    key, call = stand.call()
    phone = await stand.phone(key, "exotel", query="", parameters=short_claim(key))
    await phone.until_agent_speaks()
    await phone.hang_up()
    await report_of(call)
    assert call.opened[0]["carrier_signature"] is None


async def test_what_a_newer_api_adds_costs_no_call(stand: Stand) -> None:
    key, call = stand.call()
    call.session["weather"] = "fine"
    call.session["manners"]["hum"] = True
    call.session["tools"] = [
        {
            "name": "book",
            "description": "Book.",
            "properties": {},
            "required": [],
            "url": "http://x",
            "headers": {},
            "colour": "red",
        }
    ]
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    await phone.hang_up()
    assert said_by(await report_of(call), "agent") == [OPENING]

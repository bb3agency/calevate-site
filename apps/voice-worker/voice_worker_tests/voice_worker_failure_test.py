"""What a caller hears when something behind the call breaks: never nothing, and the line always
closes with its reason."""

from __future__ import annotations

import asyncio
import re
import signal
import time
from pathlib import Path

import httpx
import pytest
import serve
import uvicorn
import websockets
from calevate_shared import voice_lines
from voice_worker import api_client
from voice_worker import call as call_module
from voice_worker.call import RECORDING_PATIENCE_S, SETTLE_BUDGET_S

from voice_worker_tests.conftest import (
    OPENING,
    Stand,
    report_of,
    said_by,
    start_stand,
    worker_settings,
)
from voice_worker_tests.doubles import Reply

OUR_SECRET = {"Authorization": f"Bearer {'t' * 32}"}
SAY_AGAIN = voice_lines.said("say_again", "te-IN").text
TROUBLE = voice_lines.said("trouble", "te-IN").text


async def test_a_stalled_answer_is_asked_for_again(stand: Stand) -> None:
    key, call = stand.call(
        Reply(["Never heard."], wait_s=30), "We are open.", words=("are you open",)
    )
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    asked = time.monotonic()
    await phone.until_agent_speaks(8.0)
    assert 3.0 < time.monotonic() - asked < 5.5
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [OPENING, "We are open."]
    assert report["failed_provider"] == "", "the caller was answered"


async def test_a_model_that_errors_or_says_nothing_is_tried_twice_and_owned_up_to(
    stand: Stand,
) -> None:
    key, call = stand.call(
        Reply(status=503),
        Reply([""]),
        "It is open now.",
        words=("are you open", "are you open"),
    )
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_stops()
    assert len(call.asked) == 2
    phone.say(0.6)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [OPENING, SAY_AGAIN, "It is open now."]
    assert report["failed_provider"] == "thinking"
    assert report["end_reason"] == "caller_hung_up"


async def test_a_model_that_stays_down_ends_the_call(stand: Stand) -> None:
    key, call = stand.call(*[Reply(status=503)] * 4, words=("are you open", "are you open"))
    phone = await stand.phone(key)
    for _ in range(2):
        await phone.until_agent_stops()
        phone.say(0.6)
    await asyncio.wait_for(phone.closed.wait(), 15)
    report = await report_of(call)
    assert report["end_reason"] == "provider_failed"
    assert report["failed_provider"] == "thinking"
    assert said_by(report, "agent") == [OPENING, SAY_AGAIN, TROUBLE]


async def test_what_is_said_while_the_hearing_reconnects_is_heard(stand: Stand) -> None:
    key, call = stand.call("Nine to six.", words=("lost", "when are you open"))
    call.drop_hearing = 1
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    phone.say(1.2)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert call.hearing_sockets == 2
    assert said_by(report, "caller") == ["when are you open"]
    assert said_by(report, "agent")[-1] == "Nine to six."


async def test_a_caller_who_cannot_be_heard_is_told_and_let_go(stand: Stand) -> None:
    key, call = stand.call()
    call.refuse_hearing = True
    phone = await stand.phone(key)
    await asyncio.wait_for(phone.closed.wait(), 25)
    report = await report_of(call)
    assert (report["end_reason"], report["failed_provider"]) == ("provider_failed", "hearing")
    assert said_by(report, "agent")[-1].endswith(TROUBLE)


@pytest.mark.parametrize(("voice", "how"), [("sarvam", "drop"), ("cartesia", "silent")])
async def test_speech_the_voice_lost_is_said_again(stand: Stand, voice: str, how: str) -> None:
    key, call = stand.call("Nine to six.", words=("when are you open",), voice=voice)
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    call.drop_speech, call.silent_speech = (1, 0) if how == "drop" else (0, 1)
    phone.say(0.6)
    await phone.until_agent_speaks(8.0)
    await phone.until_agent_stops()
    await phone.hang_up()
    report = await report_of(call)
    assert said_by(report, "agent") == [OPENING, "Nine to six."]
    assert len(call.spoken) == 3, "both tries are billed"
    assert report["spend"]["spoken_characters"] == sum(map(len, call.spoken))


@pytest.mark.parametrize("voice", ["sarvam", "cartesia"])
async def test_a_dead_voice_still_gets_its_last_line_said(stand: Stand, voice: str) -> None:
    key, call = stand.call(voice=voice)
    call.refuse_speech = True
    phone = await stand.phone(key)
    await asyncio.wait_for(phone.closed.wait(), 25)
    report = await report_of(call)
    assert (report["end_reason"], report["failed_provider"]) == ("provider_failed", "speaking")
    assert call.spoken_http == [TROUBLE]
    assert said_by(report, "agent") == [TROUBLE]
    assert phone.heard_seconds > 1


async def test_nothing_can_speak_and_the_line_still_closes(stand: Stand) -> None:
    key, call = stand.call()
    call.refuse_speech = call.refuse_speech_http = True
    phone = await stand.phone(key)
    await asyncio.wait_for(phone.closed.wait(), 25)
    report = await report_of(call)
    assert report["failed_provider"] == "speaking" and not phone.received


async def test_a_call_that_breaks_leaves_the_others_alone(stand: Stand) -> None:
    good, well = stand.call("Still here.", words=("are you there",))
    phone = await stand.phone(good)
    # A voice this build cannot make: the second call fails while it is being put together.
    bad, broken = stand.call(voice="cartesia", keys={"cartesia": None})
    # It is let go at once, and not when our API has taken the report.
    broken.report_failures = 4
    other = await stand.phone(bad)
    await asyncio.wait_for(other.closed.wait(), 10)
    assert not broken.reports
    await phone.until_agent_stops()
    phone.say(0.6)
    await phone.until_agent_stops()
    await phone.hang_up()
    assert said_by(await report_of(well), "agent")[-1] == "Still here."
    assert (await report_of(broken))["end_reason"] == "provider_failed"


async def test_a_call_that_could_not_be_put_together_lets_the_caller_go_before_its_report(
    stand: Stand,
) -> None:
    bad, broken = stand.call(voice="cartesia", keys={"cartesia": None})
    broken.report_failures = 3
    phone = await stand.phone(bad)
    await asyncio.wait_for(phone.closed.wait(), 2)
    assert not broken.reports, "the caller is not held on a silent line while the API is asked"
    assert (await report_of(broken))["end_reason"] == "provider_failed"


async def test_exotels_stop_ends_the_call_with_the_socket_open(stand: Stand) -> None:
    key, call = stand.call()
    phone = await stand.phone(key, "exotel")
    await phone.until_agent_stops()
    await phone.stop_message()
    await asyncio.wait_for(phone.closed.wait(), 5)
    assert (await report_of(call))["end_reason"] == "caller_hung_up"


async def test_the_report_is_tried_until_the_api_takes_it(stand: Stand) -> None:
    key, call = stand.call()
    call.report_failures = 2
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    await phone.hang_up()
    assert (await report_of(call))["end_reason"] == "caller_hung_up"


async def test_a_stranger_and_a_refused_call_are_let_go(stand: Stand) -> None:
    key, call = stand.call()
    forged = await stand.phone(key, query="body=bm90LWpzb24")
    await asyncio.wait_for(forged.closed.wait(), 5)
    unknown = await stand.phone("nobody")
    await asyncio.wait_for(unknown.closed.wait(), 5)
    refused, world = stand.call()
    world.session = {"refused": True, "reason": "no_credit"}
    phone = await stand.phone(refused)
    await asyncio.wait_for(phone.closed.wait(), 5)
    assert not phone.received and not call.reports and not world.reports
    assert stand.board.sockets == 0


async def test_a_full_process_refuses_the_next_call_and_says_so() -> None:
    stand, running = await start_stand(max_calls=1)
    health = stand.address.replace("ws", "http") + "/healthz"
    try:
        key, _ = stand.call()
        phone = await stand.phone(key)
        await phone.until_agent_speaks()
        async with httpx.AsyncClient() as http:
            # How many are on is nobody's business but ours.
            assert (await http.get(health)).json() == {"status": "ok", "api": "ok"}
            wrong = {"Authorization": "Bearer guess"}
            assert "calls" not in (await http.get(health, headers=wrong)).json()
            facts = (await http.get(health, headers=OUR_SECRET)).json()
        assert (facts["calls"], facts["full"], facts["status"]) == (1, True, "ok")
        second, world = stand.call()
        with pytest.raises(Exception, match="403"):
            await stand.phone(second)
        assert not world.opened
        await phone.hang_up()
        await asyncio.sleep(1)
        third, _ = stand.call()
        await (await stand.phone(third)).until_agent_speaks()
    finally:
        for phone in stand.phones[:1] + stand.phones[2:]:
            await phone.hang_up()
        for server, task in reversed(running):
            server.should_exit = True
            await task


async def test_strangers_on_the_address_take_no_callers_place() -> None:
    stand, running = await start_stand(max_calls=1)
    strangers = []
    try:
        for _ in range(3):
            strangers.append(await websockets.connect(f"{stand.address}/ws/plivo"))
        assert not stand.board.full
        key, _ = stand.call()
        await (await stand.phone(key)).until_agent_speaks()
        assert stand.board.full
    finally:
        for stranger in strangers:
            await stranger.close()
        for phone in stand.phones:
            await phone.hang_up()
        for server, task in reversed(running):
            server.should_exit = True
            await task


async def test_stopping_lets_calls_finish_and_delivers_their_reports() -> None:
    stand, running = await start_stand(drain_seconds=3)
    (behind, behind_task), (server, server_task) = running
    ending, one = stand.call()
    staying, two = stand.call()
    first, second = await stand.phone(ending), await stand.phone(staying)
    await asyncio.gather(first.until_agent_stops(), second.until_agent_stops())
    server.handle_exit(15, None)
    await asyncio.sleep(0.1)
    async with httpx.AsyncClient() as http:
        assert (await http.get(stand.address.replace("ws", "http") + "/healthz")).status_code == 503
    with pytest.raises(Exception, match="403"):
        await stand.phone(stand.call()[0])
    assert not second.closed.is_set(), "a call is not cut off by a deploy"
    await first.hang_up()
    await asyncio.wait_for(server_task, 25)
    assert (await report_of(one))["end_reason"] == "caller_hung_up"
    report = await report_of(two)
    assert report["end_reason"] == "shut_down"
    assert said_by(report, "agent")[-1].endswith(TROUBLE)
    behind.should_exit = True
    await behind_task


async def test_a_stopping_process_waits_for_a_report_our_api_is_not_taking_yet(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A deploy of the API and of the loop at once: the report outlasts the drain."""
    monkeypatch.setattr(api_client, "REPORT_WAITS_S", (1.0,) * 6)
    stand, running = await start_stand(drain_seconds=0)
    (behind, behind_task), (server, server_task) = running
    key, call = stand.call()
    call.report_failures = 4
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    await phone.hang_up()
    while not stand.board.settling:  # noqa: ASYNC110 - the board counts, it does not signal
        await asyncio.sleep(0.01)
    server.handle_exit(signal.SIGTERM, None)
    await asyncio.wait_for(server_task, 30)
    assert call.report_failures == 0 and len(call.reports) == 1
    behind.should_exit = True
    await behind_task


def test_a_stopping_process_waits_out_every_report_it_still_owes() -> None:
    assert SETTLE_BUDGET_S >= RECORDING_PATIENCE_S + api_client.REPORT_BUDGET_S
    assert serve.SETTLE_BUDGET_S is SETTLE_BUDGET_S
    assert not hasattr(serve, "_LAST_REPORTS_S"), "one limit on the reports, the settle's own"


def test_the_sweep_waits_longer_than_a_report_can_take() -> None:
    """`workers/voice_calls` closes a call whose report has not come as lost. A report the loop
    is still entitled to deliver must not meet that."""
    source = Path(serve.__file__).parents[2] / "apps" / "workers" / "voice_calls.py"
    grace = re.search(
        r"^REPORT_GRACE: Final = timedelta\(minutes=(\d+)\)$",
        source.read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    assert grace is not None
    assert int(grace.group(1)) * 60 > SETTLE_BUDGET_S


def test_docker_waits_longer_than_the_drain_and_the_reports_behind_it() -> None:
    compose = (Path(serve.__file__).parents[2] / "compose.voice.yml").read_text(encoding="utf-8")
    defaults = dict(re.findall(r"\$\{([A-Z_]+):-([^}]+)\}", compose))
    grace = float(defaults["VOICE_STOP_GRACE"].removesuffix("s"))
    uvicorn_s = serve.make_server(
        worker_settings("http://api.test")
    ).config.timeout_graceful_shutdown
    assert uvicorn_s is not None
    needed = float(defaults["VOICE_DRAIN_SECONDS"]) + serve._LAST_CALLS_S + SETTLE_BUDGET_S
    assert grace > needed + uvicorn_s


async def test_a_second_sigterm_leaves_a_draining_process_to_finish(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`docker compose up` stopping a loop that a deploy before has already told to drain. A
    second SIGINT is a person at a terminal, and it is passed to uvicorn."""
    passed: list[int] = []
    # Recorded rather than run: uvicorn raises a signal it was handed again once it has stopped.
    monkeypatch.setattr(uvicorn.Server, "handle_exit", lambda _s, sig, _f: passed.append(sig))
    stand, running = await start_stand(drain_seconds=30)
    (behind, behind_task), (server, server_task) = running
    key, _ = stand.call()
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    server.handle_exit(signal.SIGTERM, None)
    server.handle_exit(signal.SIGTERM, None)
    await asyncio.sleep(0.5)
    assert not passed and not phone.closed.is_set(), "the call is still on"
    server.handle_exit(signal.SIGINT, None)
    assert passed == [signal.SIGINT]
    await phone.hang_up()
    await asyncio.wait_for(server_task, 15)
    behind.should_exit = True
    await behind_task


async def test_a_store_that_will_not_take_the_audio_costs_the_recording_not_the_report(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def never(*_args: object) -> bool:
        await asyncio.sleep(3600)
        return True

    monkeypatch.setattr(api_client.ApiClient, "put_recording", never)
    monkeypatch.setattr(call_module, "RECORDING_PATIENCE_S", 0.5)
    key, call = stand.call()
    phone = await stand.phone(key)
    await phone.until_agent_stops()
    await phone.hang_up()
    assert (await report_of(call, 5))["recorded"] is False

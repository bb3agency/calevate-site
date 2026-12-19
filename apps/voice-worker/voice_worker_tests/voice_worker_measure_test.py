"""The delay measure (`voice_worker/measure.py`, `voice_worker/latency.py`): its arithmetic, its
report, and one whole run through the loop's own call against the local doubles."""

from __future__ import annotations

import base64
import json
import socket
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
import pytest_asyncio
import websockets
from voice_worker import measure as m
from voice_worker import measure_voices
from voice_worker.latency import (
    LEGS,
    NOT_MEASURED,
    Probe,
    TurnRecord,
    figures,
    leg_figures,
    report,
    table,
)
from voice_worker.measure import (
    CallerLine,
    MeasureError,
    Options,
    Phone,
    PhoneTurn,
    QuietApi,
    SpokenLine,
    Target,
)
from voice_worker.providers import gnani_link, stand_in_link
from voice_worker.settings import BYTES_PER_SECOND, SAMPLE_RATE
from whyb_shared.voice_session import MeasureRequest, TurnTiming, VoiceSession

from voice_worker_tests.conftest import Stand, free_port, session_for, worker_settings
from voice_worker_tests.doubles import Reply, tone

LINE = CallerLine("one two", "te-IN")
LINES = [LINE, CallerLine("three four", "te-IN")]


def timing(**fields: Any) -> TurnTiming:
    return TurnTiming(turn=0, **fields)


# -- the figures --------------------------------------------------------------------------------


def test_figures_take_the_median_and_the_nearest_rank_p90() -> None:
    assert figures([]) is None
    one = figures([7])
    assert one is not None and (one.n, one.median_ms, one.p90_ms) == (1, 7.0, 7.0)
    odd = figures([5, 1, 3])
    assert odd is not None and (odd.median_ms, odd.min_ms, odd.max_ms) == (3.0, 1, 5)
    even = figures(range(1, 11))
    assert even is not None and (even.median_ms, even.p90_ms) == (5.5, 9.0)
    many = figures(range(1, 21))
    assert many is not None and many.p90_ms == 18.0


def test_each_leg_reads_its_own_steps_and_skips_a_turn_that_did_not_reach_it() -> None:
    whole = TurnRecord(
        "a",
        "te-IN",
        timing(
            caller_stopped_ms=1000,
            heard_ms=600,
            decided_ms=650,
            asked_ms=300,
            first_token_ms=900,
            first_sentence_ms=1100,
            first_audio_ms=1400,
            answer_audio_ms=1400,
        ),
        phone_first_audio_ms=1420,
        stop_estimate_offset_ms=-30,
    )
    unanswered = TurnRecord("b", "en-IN", timing(caller_stopped_ms=5000, heard_ms=700))
    nothing = TurnRecord("c", "en-IN")
    found = leg_figures([whole, unanswered, nothing])
    heard = found["heard"]
    assert heard is not None and (heard.n, heard.median_ms) == (2, 650.0)
    model, voice = found["model_wait"], found["voice_wait"]
    assert model is not None and model.median_ms == 600.0
    assert voice is not None and voice.median_ms == 300.0
    sentence = found["sentence_wait"]
    assert sentence is not None and sentence.median_ms == 200.0
    total = found["phone_first_audio"]
    assert total is not None and (total.n, total.max_ms) == (1, 1420)
    offset = found["stop_estimate_offset"]
    assert offset is not None and offset.min_ms == -30
    assert {leg.key for leg in LEGS} == set(found)


def test_the_table_and_the_report_say_what_was_and_was_not_measured() -> None:
    turns = [TurnRecord("a", "te-IN", timing(caller_stopped_ms=1, heard_ms=500))]
    probes = [
        Probe("sarvam", "api.sarvam.ai", 443, True, dns_ms=[3], tcp_ms=[20, 22], tls_ms=[40]),
        Probe("plivo", "in.phone.plivo.com", 5060, False, failures=["TimeoutError"]),
    ]
    text = table(leg_figures(turns), probes)
    assert "caller stop -> recogniser's final words" in text
    assert "not reached" in text
    assert "sarvam tcp (api.sarvam.ai:443)" in text
    assert "plivo: 1 failed (TimeoutError)" in text
    made = report(turns=turns, probes=probes, about={"machine": {"hostname": "h"}})
    assert made["legs"]["heard"]["n"] == 1 and made["legs"]["answer_audio"] == {
        "label": "caller stop -> answer's first sound out",
        "n": 0,
    }
    assert made["turns"][0]["timing"]["heard_ms"] == 500
    assert made["network"][0]["figures"]["tcp"]["median_ms"] == 21.0
    assert made["network"][1]["figures"]["tls"] is None
    assert made["not_measured"] == list(NOT_MEASURED)
    assert "Voice response time" in made["from_real_calls"]
    json.dumps(made)


# -- the caller's lines --------------------------------------------------------------------------


def test_a_line_starts_at_its_first_sound_and_knows_where_its_last_ends() -> None:
    quiet, sound = bytes(SAMPLE_RATE // 10 * 2), tone(0.5)
    line = m.shaped(LINE, quiet + sound + quiet)
    assert len(line.pcm) < len(quiet) * 2 + len(sound)
    # 30 ms are kept before the first sound for a soft first consonant.
    assert line.pcm[: SAMPLE_RATE * 30 // 1000 * 2] == bytes(SAMPLE_RATE * 30 // 1000 * 2)
    end = line.pcm[line.last_sound - 2 : line.last_sound]
    assert abs(int.from_bytes(end, "little", signed=True)) >= m.SILENT_BELOW
    assert not any(line.pcm[line.last_sound :])
    long = m.shaped(LINE, tone(m.MAX_LINE_S + 2))
    assert long.seconds == pytest.approx(m.MAX_LINE_S, abs=0.01)
    assert long.last_sound <= len(long.pcm)
    with pytest.raises(MeasureError):
        m.shaped(LINE, quiet)


def test_the_agents_language_is_said_first_then_english() -> None:
    lines = m.caller_lines("te-IN")
    assert lines[-1].language == "en-IN" and lines[0].language == "te-IN"
    assert {line.language for line in m.caller_lines("en-IN")} == {"en-IN"}
    assert {line.language for line in m.caller_lines("kn-IN")} == {"en-IN"}


def test_what_a_run_will_spend_is_bounded_by_its_own_limits(stand: Stand) -> None:
    session = VoiceSession.model_validate(session_for("s", stand.doubles))
    lines = [CallerLine("abcde", "te-IN"), CallerLine("xyz", "en-IN")]
    ceiling = session.thinking.max_tokens
    spent = m.spend_before(session, lines, 2, 1000)
    assert spent.voice_characters == 8
    assert spent.model_requests_most == 4
    assert spent.input_tokens_most == 2 * 1000 + 2 * (1000 + ceiling + 100)
    assert spent.output_tokens_most == 4 * ceiling
    assert spent.hearing_seconds_most == m.OPENING_LIMIT_S + 2 * (
        m.MAX_LINE_S + m.REPLY_LIMIT_S + m.QUIET_S
    )
    checked = session.model_copy(
        update={"turn_taking": session.turn_taking.model_copy(update={"mode": "check"})}
    )
    both = m.spend_before(checked, lines, 2, None)
    assert (both.model_requests_most, both.input_tokens_most) == (6, None)
    assert m.spend_before(checked, lines, 1, 10).input_tokens_most == 20 + 400
    text = m.spend_text(session, both, 2)
    assert "8 characters" in text and "not counted" in text
    assert "1000 tokens" not in text
    assert "1,000 tokens, counted just now by Google" in m.spend_text(session, spent, 2)


# -- matching the phone's turns to the ledger's --------------------------------------------------


def _spoken(text: str) -> SpokenLine:
    return SpokenLine(CallerLine(text, "te-IN"), tone(0.2), 100)


def test_each_line_gets_the_last_answered_turn_inside_its_own_window() -> None:
    phone = Phone("ws://x", [_spoken("a"), _spoken("b")], 3)
    phone.log = [
        PhoneTurn(started_at=100.0, stopped_at=101.0, first_sound_at=102.2),
        PhoneTurn(started_at=110.0, stopped_at=111.5, first_sound_at=None),
        PhoneTurn(started_at=120.0, stopped_at=None),
    ]
    zero = 90.0
    timings = [
        # A pause in the first line was taken for a turn, then the rest of it answered.
        timing(caller_stopped_ms=10_400),
        timing(caller_stopped_ms=10_950, answer_audio_ms=1200),
        timing(caller_stopped_ms=21_600),
        timing(caller_stopped_ms=None),
    ]
    first, second, third = m.match_turns(phone, timings, zero, phone.lines)
    assert first.timing is timings[1] and first.extra_turns == 1
    assert first.stop_estimate_offset_ms == -50
    assert first.phone_first_audio_ms == 1200
    assert (first.line, second.line, third.line) == ("a", "b", "a")
    assert second.timing is timings[2] and second.extra_turns == 0
    assert second.phone_first_audio_ms is None
    assert second.stop_estimate_offset_ms == 100
    assert third.timing is None and third.phone_first_audio_ms is None


def test_a_line_is_framed_as_plivo_frames_it_and_its_last_sound_marked() -> None:
    phone = Phone("ws://x", [], 1)
    line = SpokenLine(LINE, tone(0.05), m.FRAME_BYTES + 10)
    phone.queue(line)
    assert [last for _, last in phone._frames] == [False, True, False]
    assert all(len(frame) == m.FRAME_BYTES for frame, _ in phone._frames)
    sent = json.loads(phone._media(phone._frames[0][0], 3))
    assert sent["event"] == "media" and sent["media"]["chunk"] == 3
    assert len(base64.b64decode(sent["media"]["payload"])) == m.FRAME_BYTES // 2
    start = json.loads(phone._start())["start"]
    assert start["mediaFormat"] == {"encoding": "audio/x-mulaw", "sampleRate": SAMPLE_RATE}


# -- connections ----------------------------------------------------------------------------------


def test_the_addresses_are_the_loops_own_and_plivos_mumbai_hosts() -> None:
    cfg = worker_settings("http://127.0.0.1:1")
    found = m.targets(cfg)
    hosts = [(t.host, t.tls) for t in found]
    assert hosts.count(("127.0.0.1", True)) == 1
    assert ("api.plivo.com", True) in hosts and ("in.phone.plivo.com", False) in hosts
    production = m.targets(
        worker_settings(
            "http://x",
            hearing_url="wss://api.sarvam.ai/a",
            sarvam_speech_url="wss://api.sarvam.ai/b",
            cartesia_speech_url="wss://api.cartesia.ai/c",
            gnani_speech_url="wss://api.vachana.ai/d",
            thinking_url="",
        )
    )
    names = {t.host for t in production}
    assert {"api.sarvam.ai", "api.cartesia.ai", "api.vachana.ai"} <= names
    assert urlsplit(m.google_address()).hostname in names
    assert urlsplit(m.google_address()).scheme == "https"
    assert [t.host for t in production].count("api.sarvam.ai") == 1
    plain = next(t for t in production if not t.tls)
    assert "TCP connection only" in plain.note


def test_a_connection_is_timed_and_a_refused_one_counted_by_its_kind() -> None:
    with socket.socket() as listening:
        listening.bind(("127.0.0.1", 0))
        listening.listen(8)
        port = listening.getsockname()[1]
        timed = m.probe(Target("here", "127.0.0.1", port, False), tries=3)
    assert len(timed.tcp_ms) == 3 and len(timed.dns_ms) == 3 and not timed.tls_ms
    assert not timed.failures
    refused = m.probe(Target("gone", "127.0.0.1", free_port(), True), tries=2)
    assert refused.failures == ["ConnectionRefusedError"] * 2 and not refused.tcp_ms


# -- our API -------------------------------------------------------------------------------------


async def test_the_session_is_asked_with_the_loops_secret_and_a_refusal_is_said(
    stand: Stand,
) -> None:
    cfg = worker_settings(stand.doubles)
    with pytest.raises(MeasureError, match="switched off"):
        await m.fetch_session(cfg, MeasureRequest(rung="studio"))
    assert stand.world.measure_asked == [{"rung": "studio"}]
    wrong = worker_settings(stand.doubles, worker_api_token="x" * 32)
    with pytest.raises(MeasureError, match="WORKER_API_TOKEN"):
        await m.fetch_session(wrong, MeasureRequest())


async def test_our_api_is_told_nothing_of_the_measured_call(stand: Stand) -> None:
    api = QuietApi(worker_settings("http://127.0.0.1:1"))
    try:
        report: Any = None
        await api.leaving("measure-1", 0)
        assert await api.so_far(report) is True
        assert await api.report(report) is True
    finally:
        await api.aclose()


# -- a whole run ----------------------------------------------------------------------------------


@pytest_asyncio.fixture
async def measured(stand: Stand) -> AsyncIterator[tuple[Stand, str]]:
    key, _world = stand.call(
        Reply(["We open at nine."]),
        Reply(["Yes, we have many kinds."]),
        words=("when do you open", "which tiles do you have"),
    )
    stand.world.measured = key
    yield stand, key


async def test_without_yes_it_says_what_it_would_spend_and_spends_nothing(
    measured: tuple[Stand, str],
) -> None:
    stand, key = measured
    said: list[str] = []

    async def say(text: str) -> None:
        said.append(text)

    cfg = worker_settings(stand.doubles)
    assert await m.measure(cfg, Options(turns=2), say) is None
    assert "spends at the most" in said[0] and "counted just now by Google" in said[0]
    assert "Nothing was spent" in said[-1]
    call = stand.world.calls[key]
    assert not call.spoken_http and not call.hearing_sockets and not call.asked


async def test_a_run_times_every_turn_through_the_loops_own_call(
    measured: tuple[Stand, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    stand, key = measured
    cfg = worker_settings(stand.doubles)
    made: list[tuple[str, str]] = []

    async def caller_voice(
        _cfg: Any, session: VoiceSession, text: str, language: str, *, timeout_s: float
    ) -> bytes:
        # The doubles' hearing hears the caller's tone and not their voices' own, so the lines
        # are the caller's tone here; `test_the_lines_are_made_in_the_agents_own_voice` covers
        # the voices.
        assert session.engine_call_id == f"pipecat:t:{key}" and timeout_s > 0
        made.append((text, language))
        return bytes(SAMPLE_RATE // 10 * 2) + tone(1.0)

    monkeypatch.setattr(m, "in_own_voice", caller_voice)

    async def say(_text: str) -> None:
        return None

    result = await m.measure(
        cfg, Options(turns=2, where="here", confirmed=True, network=False), say
    )
    assert result is not None
    call = stand.world.calls[key]
    # Every line was made once, and nothing went back to our API.
    assert made == [(line.text, line.language) for line in m.caller_lines("te-IN")]
    assert not call.reports and not call.so_far
    assert result["turns_said"] == 2
    assert result["machine"]["where"] == "here"
    for leg in ("heard", "decided", "first_token", "answer_audio", "phone_first_audio"):
        assert result["legs"][leg]["n"] == 2, leg
    answered = [turn["timing"]["answer_audio_ms"] for turn in result["turns"]]
    assert all(isinstance(ms, int) and ms > 0 for ms in answered)
    assert all(turn["phone_first_audio_ms"] > 0 for turn in result["turns"])
    assert result["spend"]["hearing_seconds"] > 0 and result["spend"]["output_tokens"] > 0
    sent = result["providers"]["sent"]
    # What the report says is sent is what the recogniser was really asked for.
    really = {k: str(v) for k, v in sent["hearing"]["query"].items()}
    assert {k: really[k] for k in call.hearing_query} == call.hearing_query
    assert call.hearing_query["sample_rate"] == "8000"
    assert sent["hearing"]["query"]["model"] == "saaras:v4"
    assert sent["hearing"]["query"]["stream_type"] == "fast"
    assert sent["thinking"]["generation"]["max_output_tokens"] == 300
    assert sent["voice"]["config"]["model"] == "bulbul:v4-flash"
    assert result["network"] == []
    text = m.summary(result)
    assert "TOTAL at the phone" in text and "NOT MEASURED" in text
    assert "key-" not in json.dumps(result)


@pytest.mark.parametrize("voice", ["sarvam", "cartesia", "gnani"])
async def test_the_lines_are_made_in_the_agents_own_voice(stand: Stand, voice: str) -> None:
    key, world = stand.call(voice=voice)
    stand.world.measured = key
    cfg = worker_settings(stand.doubles)
    session = await m.fetch_session(cfg, MeasureRequest())
    lines = [CallerLine("one two three", "te-IN"), CallerLine("four", "en-IN")]
    spoken = await m.speak_lines(cfg, session, lines)
    assert world.spoken_http == ["one two three", "four"]
    assert [s.line for s in spoken] == lines and all(s.seconds > 0 for s in spoken)


async def test_a_cartesia_voice_reports_the_message_it_sends(stand: Stand) -> None:
    key, _world = stand.call(voice="cartesia")
    stand.world.measured = key
    cfg = worker_settings(stand.doubles)
    session = await m.fetch_session(cfg, MeasureRequest())
    sent = m.what_is_sent(cfg, session)
    assert sent["voice"]["message"]["model_id"] == "sonic-3.6"
    assert "transcript" not in sent["voice"]["message"]
    assert "key-" not in json.dumps(sent)


async def test_a_gnani_voice_is_timed_alone_beside_its_stand_in(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(measure_voices, "TRIES", 2)
    monkeypatch.setattr(measure_voices, "_BETWEEN_SOCKETS_S", 0.05)
    key, world = stand.call(voice="gnani")
    stand.world.measured = key
    # One sentence late enough to leave a quiet after the short one before it.
    world.gnani_waits.extend([0.0, 1.0])
    cfg = worker_settings(stand.doubles)
    session = await m.fetch_session(cfg, MeasureRequest())
    assert "timed alone" in m.spend_text(session, m.spend_before(session, LINES, 2, 10), 2)
    found = await measure_voices.time_voices(
        {
            "gnani": lambda: gnani_link(cfg, session),
            "sarvam": lambda: stand_in_link(cfg, session),
        },
        LINES,
    )
    gnani, sarvam = found["gnani"], found["sarvam"]
    for voice in (gnani, sarvam):
        assert voice["connect"]["n"] == 2 and voice["reopen"]["n"] == 2
        assert voice["first_sound"]["n"] == 4 and voice["gap"]["n"] == 2
        assert voice["failures"] == []
    assert gnani["first_sound"]["worst_ms"] >= 900
    assert gnani["gap"]["worst_ms"] > 0 and sarvam["gap"]["worst_ms"] == 0
    text = measure_voices.voices_table(found)
    assert "caller cuts in" in text and "gnani" in text
    sent = m.what_is_sent(cfg, session)["voice"]["message"]
    assert sent["model"] == "timbre-v3.0" and "text" not in sent


async def test_a_voice_that_cannot_be_reached_is_counted_and_not_hidden(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(measure_voices, "TRIES", 1)
    monkeypatch.setattr(measure_voices, "_BETWEEN_SOCKETS_S", 0.01)
    key, world = stand.call(voice="gnani")
    world.gnani_refuses.extend([401] * 10)
    cfg = worker_settings(stand.doubles)
    session = VoiceSession.model_validate(world.session)
    found = await measure_voices.time_voices({"gnani": lambda: gnani_link(cfg, session)}, LINES)
    assert found["gnani"]["connect"] is None and found["gnani"]["first_sound"] is None
    assert "connect: key" in found["gnani"]["failures"]
    assert "not reached" in measure_voices.voices_table(found) and key


# -- Pipecat Cloud ---------------------------------------------------------------------------------


class _Socket:
    def __init__(self, first: str) -> None:
        self.first = first
        self.sent: list[dict[str, Any]] = []
        self.closed = False

    async def receive_text(self) -> str:
        return self.first

    async def send_text(self, text: str) -> None:
        self.sent.append(json.loads(text))

    async def close(self) -> None:
        self.closed = True


async def test_a_session_without_the_loops_secret_spends_nothing(
    measured: tuple[Stand, str],
) -> None:
    stand, _key = measured
    cfg = worker_settings(stand.doubles)
    wrong: Any = _Socket(json.dumps({"token": "nope"}))
    await m.measure_for_a_client(wrong, {"measure": {}}, cfg)
    assert wrong.sent == [{"error": "refused"}] and wrong.closed
    assert not stand.world.measure_asked
    right: Any = _Socket(json.dumps({"token": "t" * 32}))
    await m.measure_for_a_client(right, {"measure": {"turns": 1}}, cfg)
    assert "spends at the most" in right.sent[0]["note"]
    assert right.sent[-1] == {"result": None}
    bad: Any = _Socket(json.dumps({"token": "t" * 32}))
    await m.measure_for_a_client(bad, {"measure": {"turns": 99}}, cfg)
    assert "turns must be" in bad.sent[-1]["error"]
    broken: Any = _Socket("not json")
    await m.measure_for_a_client(broken, {"measure": {}}, cfg)
    assert broken.sent == [{"error": "JSONDecodeError"}]


def test_the_remote_address_carries_the_options_and_never_the_secret() -> None:
    options = Options(turns=3, request=MeasureRequest(rung="clear"), confirmed=True)
    address = m.remote_address("wss://ap-south.example/ws/generic/a.b", options)
    body = parse_qs(urlsplit(address).query)["body"][0]
    asked = json.loads(base64.b64decode(body))
    assert m.is_measure(asked) and not m.is_measure({"c": "claim", "s": "sig"})
    assert m.options_of(asked["measure"]) == Options(
        turns=3, request=MeasureRequest(rung="clear"), where="unstated", confirmed=True
    )
    assert "t" * 32 not in address
    assert "&body=" in m.remote_address("wss://x/ws/generic?serviceHost=a.b", options)


async def test_the_command_reads_a_remote_sessions_notes_and_result() -> None:
    seen: list[str] = []

    async def session(connection: Any) -> None:
        seen.append(json.loads(await connection.recv())["token"])
        await connection.send(json.dumps({"note": "spends"}))
        await connection.send(json.dumps({"result": {"legs": {}}}))

    port = free_port()
    async with websockets.serve(session, "127.0.0.1", port):
        cfg = worker_settings("http://127.0.0.1:1")
        notes: list[str] = []

        async def say(text: str) -> None:
            notes.append(text)

        got = await m.measure_remotely(cfg, f"ws://127.0.0.1:{port}/ws", Options(), say)
    assert got == {"legs": {}} and notes == ["spends"] and seen == ["t" * 32]

    async def refusing(connection: Any) -> None:
        await connection.recv()
        await connection.send(json.dumps({"error": "refused"}))

    async with websockets.serve(refusing, "127.0.0.1", port):
        with pytest.raises(MeasureError, match="refused"):
            await m.measure_remotely(cfg, f"ws://127.0.0.1:{port}/ws", Options(), say)

    async def silent(connection: Any) -> None:
        await connection.recv()

    async with websockets.serve(silent, "127.0.0.1", port):
        with pytest.raises(MeasureError, match="without a result"):
            await m.measure_remotely(cfg, f"ws://127.0.0.1:{port}/ws", Options(), say)


async def test_the_command_writes_the_report_and_says_why_it_failed(
    measured: tuple[Stand, str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    stand, _key = measured
    monkeypatch.setattr(m, "settings", lambda: worker_settings(stand.doubles))
    assert await m._main(["--turns", "1"]) == 0
    assert "Nothing was spent" in capsys.readouterr().err

    async def made(_cfg: Any, _options: Any, _say: Any) -> dict[str, Any]:
        return report(turns=[], probes=[], about=_about())

    monkeypatch.setattr(m, "measure", made)
    out = tmp_path / "r.json"
    assert await m._main(["--yes", "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["turns"] == []
    assert await m._main(["--yes"]) == 0
    printed = capsys.readouterr()
    assert json.loads(printed.out)["turns"] == [] and "NOT MEASURED" in printed.err

    async def fails(_cfg: Any, _options: Any, _say: Any) -> None:
        raise MeasureError("no voice")

    monkeypatch.setattr(m, "measure", fails)
    assert await m._main(["--yes"]) == 1
    assert "measure failed: no voice" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        m._arguments(["--turns", "0"])


def _about() -> dict[str, Any]:
    return {
        "measured_at_utc": "2026-12-11T00:00:00+00:00",
        "machine": m.machine("here"),
        "providers": {
            "hearing": {"model": "saaras:v4"},
            "thinking": {"model": "gemini"},
            "voice": {"provider": "sarvam", "model": "bulbul", "voice": "v", "language": "te-IN"},
            "turn_taking": "ear",
            "silence_ms": 250,
        },
        "prompt_tokens_counted": 10,
        "turns_said": 0,
        "turns_asked": 1,
        "spend": {
            "hearing_seconds": 0.0,
            "input_tokens": 0,
            "cached_input_tokens": 0,
            "output_tokens": 0,
            "voice_characters_by_agent": 0,
            "voice_characters_for_lines": 0,
        },
    }


def test_a_line_lasts_as_long_as_its_sound() -> None:
    assert SpokenLine(LINE, bytes(BYTES_PER_SECOND), 2).seconds == 1.0

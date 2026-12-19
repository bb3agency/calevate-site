"""What covers a wait, and what is said once it is over: the conductor alone, on a clock of ours."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest
from pipecat.processors.aggregators.llm_context import LLMContext
from voice_worker.ledger import CallLedger
from voice_worker.manners import Conductor, _asks
from whyb_shared.voice_session import CallManners, VoiceSession


class _Stage:
    asked_at, asked_twice = float("-inf"), False

    def __init__(self) -> None:
        self.frames: list[Any] = []

    async def queue_frame(self, frame: Any) -> None:
        self.frames.append(frame)


class Line:
    """A conversation that has been opened, moved on a tenth of a second at a time."""

    def __init__(self, **manners: Any) -> None:
        self.now = 1000.0
        self.ledger = CallLedger(LLMContext())
        given = {
            "max_call_seconds": 600,
            "end_when_finished": True,
            "interrupt_words": 2,
            "filler_lines": ["One moment."],
            "filler_after_ms": 3500,
            "lookup_filler_after_ms": 2200,
            **manners,
        }
        session = SimpleNamespace(
            manners=CallManners.model_validate(given),
            came_back=None,
            first_words="Hello.",
            speech=SimpleNamespace(ask_again_filler_ms=700),
            speaking=SimpleNamespace(language="en-IN", other_languages=[]),
            said_names=[],
        )

        async def nothing(*_: Any) -> None:
            return None

        self.it = Conductor(
            cast("VoiceSession", session),
            self.ledger,
            say_over_http=nothing,
            hang_up=nothing,
            leaving=nothing,
            now=lambda: self.now,
        )
        self.voice, self.model = _Stage(), _Stage()
        self.it.connect(voice=self.voice, model=self.model, speaker=_Stage())
        self.it.ready()
        self.it._opened = self.it._opening_heard = True
        # The opening was over some time ago.
        self.now += 10
        self.it.streamed()

    async def passes(self, seconds: float) -> None:
        for _ in range(round(seconds * 10)):
            self.now += 0.1
            self.it.streamed()
            await self.it.tick()

    def caller_stopped(self, ago_s: float = 0.0) -> int:
        """A turn that began now, of a caller whose last sound was `ago_s` ago."""
        self.it.turn_began(self.ledger.now_ms() - round(ago_s * 1000))
        return self.it.reply_started()


async def test_a_look_up_is_covered_however_many_steps_it_takes() -> None:
    """1.2 s of the model, 1.5 s of the search and 3.3 s of the model again were six seconds of
    silence: each step began the wait again."""
    line = Line(lookup_filler_after_ms=None)
    reply = line.caller_stopped()
    await line.passes(1.2)
    await line.it.reply_ended(reply, False, True)
    line.it.tool_started()
    line.it.looking_up()
    await line.passes(1.5)
    line.it.tool_ended()
    await line.passes(0.7)
    assert line.voice.frames == []
    await line.passes(0.2)
    assert [frame.text for frame in line.voice.frames] == ["One moment."]


async def test_a_look_up_is_covered_sooner_than_a_slow_reply() -> None:
    """Half a second past an ordinary reply, counted from the caller's last sound, once."""
    line = Line()
    reply = line.caller_stopped(ago_s=1.0)
    await line.passes(0.8)
    await line.it.reply_ended(reply, False, True)
    line.it.tool_started()
    line.it.looking_up()
    await line.passes(0.3)
    assert line.voice.frames == []
    await line.passes(0.3)
    assert len(line.voice.frames) == 1
    await line.passes(2.0)
    assert len(line.voice.frames) == 1

    plain = Line()
    plain.caller_stopped(ago_s=1.0)
    await plain.passes(3.3)
    assert plain.voice.frames == [], "a reply that looks nothing up waits as it did"
    await plain.passes(0.4)
    assert len(plain.voice.frames) == 1


async def test_what_was_done_meanwhile_is_told_when_the_line_is_quiet() -> None:
    line = Line()
    line.caller_stopped()
    line.it.reply_speaks(line.it._turn)
    line.it.told_late()
    line.it.caller_stopped()
    await line.passes(0.4)
    assert line.model.frames == []
    await line.passes(0.4)
    assert len(line.model.frames) == 1
    told = cast("dict[str, Any]", line.ledger.context.messages[-1])
    assert told["role"] == "developer" and "what came of it" in told["content"]
    line.it.reply_speaks(line.it.reply_started())
    await line.passes(2)
    assert len(line.model.frames) == 1, "once"


async def test_a_reply_asked_for_since_has_told_it_already() -> None:
    line = Line()
    line.caller_stopped()
    line.it.told_late()
    line.model.asked_at = line.now + 0.1
    line.it.reply_speaks(line.it._turn)
    line.it.caller_stopped()
    await line.passes(2)
    assert line.model.frames == []


@pytest.mark.parametrize(
    ("line", "asks"),
    [
        ("How can I help?", True),
        ("How can I help? This call is recorded.", True),
        ("How can I help? We are open till six.", False),
        ("This call is recorded.", False),
        ("", False),
    ],
)
def test_a_question_followed_by_the_recording_notice_is_still_asked(line: str, asks: bool) -> None:
    assert _asks(line) is asks

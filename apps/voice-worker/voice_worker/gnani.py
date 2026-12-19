"""The Gnani voice, with a Sarvam voice ready behind it.

ONE SERVICE AND TWO SOCKETS, rather than Pipecat's `ServiceSwitcher` as a Cartesia voice has
(`providers.stand_in_behind`). The switcher moves the call between two services and leaves what
the first had not said to be found and said again a whole reply at a time, so a reply that
failed in its second sentence lost the rest of it. Here one piece of text is asked of one voice
after another inside `run_tts`, and whatever sound comes goes into the same piece of speech: it
is said once, in its place, and an interruption, the transcript and the conversation see no seam.

ONE CHANGE OF VOICE AT THE MOST. A call that has moved to the stand-in stays there, and goes back
only if the stand-in fails too: an agent that changes its voice twice sounds like two people.

`run_tts` yields the sound itself, where Pipecat's WebSocket voices send the text and return.
Gnani takes one request at a time, so there is nothing to gain from sending ahead, and it makes
the interruption simple: Pipecat cancels the frame in hand, which ends `VoiceLink.say`, which
drops the socket and opens the next behind it.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Any, Final

from loguru import logger
from pipecat.frames.frames import (
    CancelFrame,
    EndFrame,
    Frame,
    InterruptionFrame,
    MetricsFrame,
    TTSAudioRawFrame,
)
from pipecat.metrics.metrics import TTSUsageMetricsData
from pipecat.processors.frame_processor import FrameDirection, FrameProcessorSetup
from pipecat.services.settings import TTSSettings
from pipecat.services.tts_service import TTSService
from pipecat.utils.errors import ErrorCategory

from voice_worker.ledger import STAND_IN_VOICE, CallLedger
from voice_worker.providers import _Accounted, _without_lead_in
from voice_worker.settings import BYTES_PER_SECOND, SAMPLE_RATE
from voice_worker.voice_links import GnaniLink, SarvamLink, VoiceLink, VoiceLostError, Why

#: The stand-in is what is left, so it is given longer than the agent's own voice. The two waits
#: together stay under the conductor's `SPEECH_LOST_S`.
_STAND_IN_S: Final = 2.5
#: What a stand-in needs to make its first sound. A voice that is late while its last sentence is
#: still being heard costs the caller nothing until this long before that sentence ends.
_STAND_IN_LEAD_S: Final = 0.5
#: The silence a later sentence of a reply keeps of what its sound begins with, as a breath.
_BREATH_BYTES: Final = BYTES_PER_SECOND * 150 // 1000
_WORD: Final = re.compile(r"\S+")
#: Pipecat's word for each, which the call's report carries (`CallReport.failure_category`).
_CATEGORIES: Final[dict[Why, ErrorCategory]] = {
    "key": ErrorCategory.AUTHENTICATION,
    "busy": ErrorCategory.RATE_LIMIT,
    "refused": ErrorCategory.CONNECTIVITY,
    "slow": ErrorCategory.CONNECTIVITY,
    "lost": ErrorCategory.CONNECTIVITY,
    "error": ErrorCategory.SERVER,
}


def left_to_say(text: str, heard_s: float, chars_per_s: float) -> str:
    """What to say again of `text` when its sound broke off after `heard_s`: from the word before
    the one it had got to, because the place is an estimate and a word said twice costs less than
    one never said. Digits read out one by one are begun again: half of a phone number is none."""
    words = list(_WORD.finditer(text))
    reached = heard_s * chars_per_s
    at = sum(1 for word in words if word.end() <= reached)
    at = max(0, min(at, len(words) - 1) - 1)
    while at > 0 and all(words[i][0].strip(".,;:").isdigit() for i in (at - 1, at)):
        at -= 1
    return text[words[at].start() :] if words else ""


class GnaniVoice(_Accounted, TTSService):
    def __init__(
        self,
        ledger: CallLedger,
        *,
        own: GnaniLink,
        stand_in: SarvamLink | None,
        languages: tuple[str, list[str]],
        first_sound_s: float,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            push_start_frame=True,
            push_stop_frames=True,
            settings=TTSSettings(model=own.model, voice=own.voice, language=languages[0]),
            **kwargs,
        )
        self._ledger = ledger
        self._languages, self._spoken_in, self._sounding = languages, {}, set()
        self._own, self._behind = own, stand_in
        self._link: VoiceLink = own
        self._first_sound_s = first_sound_s
        #: Until when the caller is still hearing what has been made, on the loop's clock.
        self._heard_until = 0.0

    def can_generate_metrics(self) -> bool:
        return True

    @property
    def supports_processing_metrics(self) -> bool:
        """False as for Pipecat's WebSocket voices, so the two compare."""
        return False

    # -- the sockets --------------------------------------------------

    async def setup(self, setup: FrameProcessorSetup) -> None:  # type: ignore[override]
        """Begins to open both and waits for neither: the call is put together meanwhile, and the
        first words wait for whatever is left."""
        await super().setup(setup)
        for link in self._links():
            link.open()

    async def stop(self, frame: EndFrame) -> None:
        await super().stop(frame)
        self._let_go()

    async def cancel(self, frame: CancelFrame) -> None:
        await super().cancel(frame)
        self._let_go()

    async def cleanup(self) -> None:
        await super().cleanup()
        self._let_go()

    def _links(self) -> list[VoiceLink]:
        return [self._own, *([self._behind] if self._behind is not None else [])]

    def _let_go(self) -> None:
        for link in self._links():
            link.close()

    # -- speech --------------------------------------------------

    async def _handle_interruption(
        self, frame: InterruptionFrame, direction: FrameDirection
    ) -> None:
        self._heard_until = 0.0
        await super()._handle_interruption(frame, direction)

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame | None, None]:
        language = self._language_for(text, context_id)
        self._account(text, context_id, charged=False)
        left, category = text, ErrorCategory.UNKNOWN
        for _ in range(2):
            link, got = self._link, 0
            try:
                async with aclosing(self._said_by(link, left, language, context_id)) as sounds:
                    async for sound in sounds:
                        got += len(sound)
                        yield TTSAudioRawFrame(sound, SAMPLE_RATE, 1, context_id=context_id)
                return
            except VoiceLostError as lost:
                logger.bind(why=lost.why, stand_in=link is self._behind, began=got > 0).warning(
                    "voice_lost"
                )
                if got:
                    left = left_to_say(left, got / BYTES_PER_SECOND, self._ledger.pace())
                self._move_on(link, lost)
                category = _CATEGORIES[lost.why]
        await self.push_error(
            "no voice can speak", category=category, force_treat_as_permanent=True
        )

    def _move_on(self, link: VoiceLink, lost: VoiceLostError) -> None:
        """The next voice to try. With no stand-in it is the same one on a new socket."""
        if self._behind is None:
            link.reopen()
            return
        # Given up and not kept open beside the other: it may hold one of the few places the
        # account has, and it is not going to be asked again unless the stand-in fails.
        link.close()
        self._link = self._own if link is self._behind else self._behind
        if link is self._own and not self._ledger.stand_in_why:
            self._ledger.stand_in_why = lost.why

    async def _said_by(
        self, link: VoiceLink, text: str, language: str, context_id: str
    ) -> AsyncGenerator[bytes, None]:
        for piece in link.pieces(text):
            async with aclosing(self._piece(link, piece, language, context_id)) as sounds:
                async for sound in sounds:
                    yield sound

    async def _piece(
        self, link: VoiceLink, piece: str, language: str, context_id: str
    ) -> AsyncGenerator[bytes, None]:
        """One request of `link`, without the silence its sound begins with."""
        loop = asyncio.get_running_loop()
        stand_in = link is self._behind
        patience = _STAND_IN_S if stand_in else self._first_sound_s
        late_at = loop.time() + patience

        def by() -> float:
            return max(late_at, self._heard_until - _STAND_IN_LEAD_S)

        async def sent() -> None:
            await self._charge(piece, stand_in=stand_in)

        heard, odd = False, b""
        async with aclosing(link.say(piece, language, by=by, sent=sent)) as sounds:
            async for part in sounds:
                # A sample may be cut in two between one message and the next.
                whole = odd + part
                odd = whole[len(whole) // 2 * 2 :]
                sound = whole[: len(whole) // 2 * 2]
                if not heard:
                    breath = _BREATH_BYTES if context_id in self._sounding else None
                    sound = _without_lead_in(sound, breath)
                if not sound:
                    continue
                heard, now = True, loop.time()
                late_at = now + patience
                self._heard_until = max(now, self._heard_until) + len(sound) / BYTES_PER_SECOND
                yield sound
        if not heard:
            # It answered, and there was nothing to hear in it.
            raise VoiceLostError("error")

    async def _charge(self, text: str, *, stand_in: bool) -> None:
        self._ledger.charged(len(text), stand_in=stand_in)
        if not stand_in:
            await self.start_tts_usage_metrics(text)
        elif self._behind is not None and self.usage_metrics_enabled:
            # Under the stand-in's own name, by which it is counted apart (`gauges.Gauges`).
            used = TTSUsageMetricsData(
                processor=STAND_IN_VOICE, model=self._behind.model, value=len(text)
            )
            await self.push_frame(MetricsFrame(data=[used]))


__all__ = ["GnaniVoice", "left_to_say"]

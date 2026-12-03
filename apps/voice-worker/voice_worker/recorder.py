"""The call's own recording: the caller on the left, the agent on the right.

Both sides are spooled to disk as they happen, because an hour of both in memory is 115 MB a
call and one process carries many. Each side is held to the call's clock: the agent is silent
most of the time and a carrier drops packets, and a side that simply appended would slide
against the other and against the transcript's times.
"""

from __future__ import annotations

import asyncio
import shutil
import tempfile
import time
import wave
from contextlib import suppress
from pathlib import Path
from typing import IO, Final, Literal

import numpy as np
from loguru import logger

from voice_worker.settings import BYTES_PER_SECOND, SAMPLE_RATE

#: A gap shorter than this is the network's jitter, and filling it would stretch the audio.
_JITTER_BYTES: Final = BYTES_PER_SECOND * 300 // 1000
_COPY_FRAMES: Final = SAMPLE_RATE * 20
_PREFIX: Final = "calevate-call-"


def clear_left_over_audio() -> None:
    """Remove what a process that was killed left on disk: a call's audio is kept only where
    our API said to put it. Run before any call is taken."""
    for folder in Path(tempfile.gettempdir()).glob(f"{_PREFIX}*"):
        shutil.rmtree(folder, ignore_errors=True)


def start_recording() -> Recorder | None:
    """None when this machine cannot hold one: the call is worth more than its recording."""
    try:
        return Recorder()
    except OSError as exc:
        logger.bind(error=type(exc).__name__).error("recording_not_started")
        return None


class Recorder:
    """Writes nothing at all once `discard` or `finish` has run, or once the disk has failed: the
    call goes on, and is reported without a recording."""

    def __init__(self) -> None:
        self._folder = tempfile.TemporaryDirectory(prefix=_PREFIX, ignore_cleanup_errors=True)
        root = Path(self._folder.name)
        self._files: dict[str, IO[bytes]] = {
            side: (root / f"{side}.pcm").open("wb", buffering=1 << 16)
            for side in ("caller", "agent")
        }
        self._written = {"caller": 0, "agent": 0}
        self._began = time.monotonic()
        self._open = True

    def add(self, side: Literal["caller", "agent"], audio: bytes) -> None:
        if not self._open:
            return
        # Where this audio starts on the call's clock: it has just finished arriving.
        due = int((time.monotonic() - self._began) * BYTES_PER_SECOND) - len(audio)
        gap = due - self._written[side]
        try:
            if gap > _JITTER_BYTES:
                gap -= gap % 2
                self._files[side].write(bytes(gap))
                self._written[side] += gap
            self._files[side].write(audio)
        except OSError as exc:
            logger.bind(error=type(exc).__name__).error("recording_stopped")
            self._close()
            return
        self._written[side] += len(audio)

    async def finish(self) -> Path | None:
        """The whole call as one stereo WAV file; None when nothing was heard or said."""
        if not self._open:
            return None
        self._close()
        if not any(self._written.values()):
            return None
        return await asyncio.to_thread(self._interleave)

    def discard(self) -> None:
        self._close()
        self._folder.cleanup()

    def _close(self) -> None:
        if self._open:
            self._open = False
            for spool in self._files.values():
                # Closing writes what is left, which a full disk refuses again.
                with suppress(OSError):
                    spool.close()

    def _interleave(self) -> Path:
        root = Path(self._folder.name)
        out = root / "call.wav"
        with (
            (root / "caller.pcm").open("rb") as caller,
            (root / "agent.pcm").open("rb") as agent,
            wave.open(str(out), "wb") as both,
        ):
            both.setnchannels(2)
            both.setsampwidth(2)
            both.setframerate(SAMPLE_RATE)
            while True:
                left, right = caller.read(_COPY_FRAMES * 2), agent.read(_COPY_FRAMES * 2)
                if not left and not right:
                    return out
                stereo = np.zeros((max(len(left), len(right)) // 2, 2), dtype=np.int16)
                for column, side in enumerate((left, right)):
                    samples = np.frombuffer(side, dtype=np.int16)
                    stereo[: len(samples), column] = samples
                both.writeframes(stereo.tobytes())


def joined(before: Path | None, after: Path, began_ms: int) -> Path:
    """One file of a call that had two parts: `before` up to `began_ms`, silence where it is
    shorter, then `after`. Joining a file that was joined already gives the same one, so an upload
    that is repeated loses nothing."""
    out = after.with_name("whole.wav")
    wanted = began_ms * SAMPLE_RATE // 1000
    with wave.open(str(out), "wb") as whole, wave.open(str(after), "rb") as end:
        whole.setnchannels(2)
        whole.setsampwidth(2)
        whole.setframerate(SAMPLE_RATE)
        if before is not None:
            with wave.open(str(before), "rb") as start:
                while wanted and (frames := start.readframes(min(wanted, _COPY_FRAMES))):
                    whole.writeframes(frames)
                    wanted -= len(frames) // 4
        while wanted:
            quiet = min(wanted, _COPY_FRAMES)
            whole.writeframes(bytes(quiet * 4))
            wanted -= quiet
        while frames := end.readframes(_COPY_FRAMES):
            whole.writeframes(frames)
    return out


__all__ = ["Recorder", "clear_left_over_audio", "joined"]

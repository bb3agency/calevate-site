"""The sound of an office under a call, for an agent whose owner chose one.

It is made here from noise when the process starts, not read from a recording, so there is no
file to license and nobody's conversation in it: air conditioning, a far-off murmur with no words,
and a keyboard now and then. A recording the founder owns would sound better and would replace
`_office`. It is mixed in at the carrier's end, so the recording holds what the caller heard.
"""

from __future__ import annotations

from functools import cache
from typing import Final, Literal

import numpy as np
from numpy.typing import NDArray
from pipecat.audio.mixers.base_audio_mixer import BaseAudioMixer
from pipecat.frames.frames import MixerControlFrame

from voice_worker.settings import SAMPLE_RATE

Sound = Literal["office", "office-quiet"]
_Samples = NDArray[np.float64]

_SECONDS: Final = 24
_LENGTH: Final = SAMPLE_RATE * _SECONDS
#: How loud the whole sound is before the client's volume, as a share of full scale: 15% of it
#: is about -38 dBFS, under a voice and above a phone line's own noise.
_LEVEL: Final = {"office": 0.085, "office-quiet": 0.05}
_FULL: Final = 32767.0


def _shaped(rng: np.random.Generator, low: float, high: float, tilt: float) -> _Samples:
    """Noise between two frequencies, quieter as they rise. Shaped as one circle, so the end
    meets the beginning without a click."""
    hertz = np.fft.rfftfreq(_LENGTH, 1 / SAMPLE_RATE)
    inside = (hertz >= low) & (hertz <= high)
    gain = np.zeros_like(hertz)
    gain[inside] = (hertz[inside] / low) ** -tilt
    phases = rng.uniform(0, 2 * np.pi, hertz.size)
    sound: _Samples = np.fft.irfft(gain * np.exp(1j * phases), _LENGTH)
    level = float(np.sqrt(np.mean(sound**2)))
    return np.divide(sound, level)


def _murmur(rng: np.random.Generator) -> _Samples:
    """Several voices too far off to be words: speech's own frequencies, swelling and falling at
    the pace of syllables."""
    beat = np.arange(_LENGTH) / SAMPLE_RATE
    out = np.zeros(_LENGTH)
    for _ in range(4):
        # Whole turns in the loop, so this too meets itself.
        turns = rng.integers(int(2.5 * _SECONDS), int(4.5 * _SECONDS))
        slow = rng.integers(2, 5)
        swell = np.clip(np.sin(2 * np.pi * turns / _SECONDS * beat + rng.uniform(0, 6)), 0, None)
        talks = np.clip(np.sin(2 * np.pi * slow / _SECONDS * beat + rng.uniform(0, 6)), 0, None)
        out += _shaped(rng, 220, 1100, 0.8) * swell * talks
    return out


def _keys(rng: np.random.Generator, bursts: int) -> _Samples:
    out = np.zeros(_LENGTH)
    press = SAMPLE_RATE // 80
    for _ in range(bursts):
        at = int(rng.uniform(0, _LENGTH - SAMPLE_RATE * 3))
        for _ in range(rng.integers(3, 12)):
            fall = np.exp(-np.arange(press) / (press / 5))
            out[at : at + press] += rng.normal(0, rng.uniform(0.5, 1.0), press) * fall
            at += int(rng.uniform(0.09, 0.24) * SAMPLE_RATE)
    return out


@cache
def office(sound: Sound) -> NDArray[np.int16]:
    """One loop of it at full volume, the same in every process."""
    rng = np.random.default_rng(7)
    air = _shaped(rng, 90, 3400, 0.9)
    if sound == "office":
        mixed = air * 0.7 + _murmur(rng) * 1.1 + _keys(rng, 5) * 0.5
    else:
        mixed = air + _keys(rng, 2) * 0.35
    mixed *= _LEVEL[sound] * _FULL / np.sqrt(np.mean(mixed**2))
    return np.clip(mixed, -_FULL, _FULL).astype(np.int16)


class Ambience(BaseAudioMixer):
    def __init__(self, sound: Sound, volume_pct: int) -> None:
        self._sound = office(sound).astype(np.float32) * (volume_pct / 100)
        self._at = 0

    async def start(self, sample_rate: int) -> None:
        if sample_rate != SAMPLE_RATE:
            raise ValueError("the office sound is made for a phone line")

    async def stop(self) -> None:
        """Nothing is held."""

    async def process_frame(self, frame: MixerControlFrame) -> None:
        """Set once for the call."""

    async def mix(self, audio: bytes) -> bytes:
        voice = np.frombuffer(audio, dtype=np.int16)
        under = np.take(self._sound, np.arange(self._at, self._at + voice.size), mode="wrap")
        self._at = (self._at + voice.size) % self._sound.size
        mixed: bytes = np.clip(voice + under, -32768, 32767).astype(np.int16).tobytes()
        return mixed


__all__ = ["Ambience", "Sound", "office"]

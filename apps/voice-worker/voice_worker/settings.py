"""What this process is told by its environment.

Everything about a call comes from our API when the call connects; only where that API is, and
how much one process may carry, is configured here.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Final

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

#: Both carriers stream telephone audio at this rate, and so do we to every provider: a
#: conversion in between would cost delay and sound for nothing.
SAMPLE_RATE: Final = 8000
#: Bytes in a second of one side of the call, as 16-bit samples.
BYTES_PER_SECOND: Final = SAMPLE_RATE * 2


class WorkerSettings(BaseSettings):
    # A value that does not fit is quoted in the error, and so in the log, unless it is hidden here.
    model_config = SettingsConfigDict(extra="ignore", hide_input_in_errors=True)

    worker_api_base_url: str = Field(pattern=r"^https?://\S+$")
    #: The same value as the API's `voice_worker_api_token`.
    worker_api_token: SecretStr = Field(min_length=32)
    #: Calls this process takes at once; the next socket is refused. Set from the measured
    #: figures in `docs/VOICE-WORKER.md` for the CPU the process really has.
    max_calls: int = Field(default=20, ge=1, le=1000)
    #: How long a stopping process lets its calls finish. Whoever stops the process (Docker,
    #: systemd) must wait at least this long before killing it.
    drain_seconds: int = Field(default=600, ge=0, le=7200)
    host: str = "0.0.0.0"
    port: int = Field(default=8080, ge=1, le=65535)
    log_level: str = Field(default="INFO", pattern=r"^(DEBUG|INFO|WARNING|ERROR)$")

    # The providers' addresses, so the end-to-end tests and the load test can put a local
    # double behind each one. Never set in production.
    hearing_url: str = "wss://api.sarvam.ai/speech-to-text-realtime/ws"
    hearing_http_url: str = "https://api.sarvam.ai/speech-to-text"
    sarvam_speech_url: str = "wss://api.sarvam.ai/text-to-speech/ws"
    sarvam_speech_http_url: str = "https://api.sarvam.ai/text-to-speech"
    cartesia_speech_url: str = "wss://api.cartesia.ai/tts/websocket"
    cartesia_speech_http_url: str = "https://api.cartesia.ai/tts/bytes"
    gnani_speech_url: str = "wss://api.vachana.ai/api/v1/tts"
    gnani_speech_http_url: str = "https://api.vachana.ai/api/v1/tts/inference"
    #: Empty leaves Google's own.
    thinking_url: str = ""


@lru_cache(maxsize=1)
def settings() -> WorkerSettings:
    return WorkerSettings()


__all__ = ["BYTES_PER_SECOND", "SAMPLE_RATE", "WorkerSettings", "settings"]

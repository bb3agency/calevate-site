"""Do once, before the first call, what would otherwise stop every call for a moment.

One process carries many calls on one thread, so work that is slow once is heard by all of
them. Measured on this build: a full garbage collection over Pipecat's and the provider SDKs'
objects holds the loop for about 110 ms, and the first use of the model SDK for about as long.
"""

from __future__ import annotations

import gc

from google.genai.types import GenerateContentConfig, GenerateContentResponse
from loguru import logger
from whyb_shared import voice_lines
from whyb_shared.loop_places import shared_build
from whyb_shared.said_aloud import said_aloud

from voice_worker.ambience import office
from voice_worker.providers import warm_tls


def warm_up() -> None:
    warm_tls()
    # The SDK builds these two's validators on first use.
    GenerateContentConfig(max_output_tokens=1)
    GenerateContentResponse.model_validate({"candidates": []})
    shared_build()
    said_aloud(voice_lines.said("say_again", "te-IN").text, "te-IN")
    office("office")
    office("office-quiet")
    gc.collect()
    # What has been imported is never garbage, and is most of what a collection walks.
    gc.freeze()
    logger.info("warmed_up")


__all__ = ["warm_up"]

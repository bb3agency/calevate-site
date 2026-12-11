---
agent:
  instructions: Use this search API to find relevant content across this site with keywords or natural-language queries, instead of crawling individual pages. Results are returned in Markdown.
  endpoint: https://docs.pipecat.ai/.well-known/search?q={query}
  method: GET
  documentation: https://developers.cloudflare.com/ai-search/how-to/search-for-agents/
---

> ## Documentation Index
> Fetch the complete documentation index at: https://docs.pipecat.ai/llms.txt
> Use this file to discover all available pages before exploring further.

# Beyond Presence Transport

> BeyTransport generates real-time Beyond Presence video avatars for Pipecat agents, built on Daily's WebRTC infrastructure.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [bey-dev](https://github.com/bey-dev)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/bey-dev/pipecat-bey)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`BeyTransport` generates real-time video avatars for your Pipecat agents using
[Beyond Presence](https://www.beyondpresence.ai/). The Beyond Presence avatar
provides synchronized video and audio output while your bot handles the
conversation logic. The transport is built on top of the Daily transport: the
Pipecat bot, the Bey avatar, and the user all join the same Daily room.

> [card] [Source Repository](https://github.com/bey-dev/pipecat-bey)
>
> Source code, examples, and issues for the Beyond Presence integration

> [card] [PyPI Package](https://pypi.org/project/pipecat-ai-bey/)
>
> The `pipecat-ai-bey` package on PyPI

> [card] [Beyond Presence](https://www.beyondpresence.ai/)
>
> Learn more about Beyond Presence video avatars

> [card] [Beyond Presence Docs](https://docs.bey.dev)
>
> Documentation, including the default avatar IDs

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-ai-bey
```

## Prerequisites

Before using the Beyond Presence transport, you need:

* A [Beyond Presence API key](https://www.beyondpresence.ai/)
* A [Daily.co API key](https://www.daily.co/) (the transport is built on Daily)
* API keys for your STT/TTS/LLM services (e.g., OpenAI)

### Required Environment Variables

* `BEY_API_KEY`: Your Beyond Presence API key
* `DAILY_API_KEY`: Your Daily API key
* `DAILY_ROOM_URL`: The Daily room URL where the session takes place

## Configuration

`BeyTransport` constructor parameters:

**bot\_name** `str` *required*

The name of the Pipecat bot.

**session** `aiohttp.ClientSession` *required*

aiohttp session used for async HTTP requests.

**bey\_api\_key** `str` *required*

Beyond Presence API key for authentication.

**daily\_api\_key** `str` *required*

Daily API key for Daily services.

**avatar\_id** `str` *required*

ID of the avatar to use for video generation. See the [Beyond Presence
docs](https://docs.bey.dev) for available avatar IDs.

**room\_url** `str` *required*

Daily room URL for the session.

**params** `BeyParams` (default: BeyParams())

Bey-specific configuration parameters. See [Params](#params) below.

**input\_name** `str` (default: None)

Optional name for the input transport.

**output\_name** `str` (default: None)

Optional name for the output transport.

### Params

`BeyParams` extends Pipecat's `DailyParams` and adds the following fields. Pass
it via the `params` constructor argument using `BeyParams(...)`.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `audio_in_enabled` | `bool` | `True` | Whether to enable audio input from participants. |
| `audio_out_enabled` | `bool` | `True` | Whether to enable audio output to participants. |
| `microphone_out_enabled` | `bool` | `False` | Whether to enable the microphone output track. |

> [!NOTE]
>
> `BeyParams` inherits all `DailyParams` fields (for example,
> `transcription_enabled`). See the [source
> repository](https://github.com/bey-dev/pipecat-bey) for the authoritative,
> up-to-date list.

## Usage

```python theme={null}
import os

import aiohttp
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.pipeline.pipeline import Pipeline
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)

from pipecat_bey import BeyParams, BeyTransport

async with aiohttp.ClientSession() as session:
    transport = BeyTransport(
        bot_name="Pipecat bot",
        session=session,
        bey_api_key=os.environ["BEY_API_KEY"],
        daily_api_key=os.environ["DAILY_API_KEY"],
        avatar_id="b9be11b8-89fb-4227-8f86-4a881393cbdb",  # Default "Ege" avatar
        room_url=os.environ["DAILY_ROOM_URL"],
        params=BeyParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            microphone_out_enabled=False,
        ),
    )

    context_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=0.2)),
        ),
    )

    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            context_aggregator.user(),
            llm,
            tts,
            transport.output(),
            context_aggregator.assistant(),
        ]
    )
```

See [example.py](https://github.com/bey-dev/pipecat-bey/blob/main/example.py) in
the source repository for a complete working example.

## Compatibility

Tested with Pipecat v0.0.89. Check the [source
repository](https://github.com/bey-dev/pipecat-bey) for the latest tested
version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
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

# Mirai Text-to-Speech

> MiraiTTSService streams natural Hindi, Hinglish and Gujarati speech from Mirai's TTS API.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [snehmehta](https://github.com/snehmehta)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/MiraiMinds/pipecat-mirai)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`MiraiTTSService` converts text into speech using [Mirai's](https://miraiminds.co)
streaming text-to-speech API, built for Indian languages: Hindi, Hinglish (Devanagari
with English words in Latin script) and Gujarati. Audio streams over HTTP with about
100 ms to first audio, and is resampled from Mirai's 48 kHz to your pipeline's output
rate, including 8 kHz for phone calls.

The package also includes:

* `MiraiRealtimeLLMService`, for Mirai's speech-to-speech Realtime API (OpenAI
  Realtime protocol). Speech recognition, turn detection, the model and the voice
  run together on Mirai's side, and this one service replaces STT, LLM and TTS.
* `apply_output_lead()`, which stops audio breaking up on phone calls over Pipecat's
  websocket transports when the bot's server is busy. It works with any TTS service.

> [card] [Source Repository](https://github.com/MiraiMinds/pipecat-mirai)
>
> Source code, examples, benchmark and issues for the Mirai integration

> [card] [Mirai](https://docs.miraiminds.co)
>
> Learn more about Mirai's text-to-speech API

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-mirai
```

## Prerequisites

### Mirai Account Setup

Before using the Mirai text-to-speech service, you need:

1. **Mirai Account**: Sign up in the [Mirai console](https://sandbox.voice.miraiminds.co)
2. **API Key**: Create an API key (`sk_live_...`) in the console
3. **Voice Selection**: Choose `ashu`, `neha`, `shruti` or `sameer`

### Required Environment Variables

* `MIRAI_API_KEY`: Your Mirai API key for authentication

## Configuration

**api\_key** `str` (default: None)

Mirai API key. Defaults to the `MIRAI_API_KEY` environment variable.

**settings** `MiraiTTSService.Settings` (default: None)

Runtime-configurable settings: `voice` (default `"neha"`) and `model` (default
`"mira-tts"`).

**sample\_rate** `int` (default: None)

Output sample rate. Defaults to the pipeline's `audio_out_sample_rate`.

**base\_url** `str` (default: [https://sandbox.voice.miraiminds.co/v1](https://sandbox.voice.miraiminds.co/v1))

API base URL.

## Usage

```python theme={null}
import os

from pipecat.pipeline.pipeline import Pipeline
from pipecat_mirai import MiraiTTSService

tts = MiraiTTSService(
    api_key=os.getenv("MIRAI_API_KEY"),
    settings=MiraiTTSService.Settings(voice="shruti"),
)

pipeline = Pipeline([
    transport.input(),
    stt,
    context_aggregator.user(),
    llm,
    tts,
    transport.output(),
    context_aggregator.assistant(),
])
```

### Phone calls

Pipecat's websocket transports send audio at exactly real time, so a stalled event
loop starves the phone provider and the caller hears the voice break. Let the
transport run slightly ahead:

```python theme={null}
from pipecat_mirai import apply_output_lead

transport = FastAPIWebsocketTransport(websocket, FastAPIWebsocketParams(serializer=serializer, ...))
apply_output_lead(transport)  # up to 0.4 s ahead of real time
```

On 8 kHz Twilio-protocol calls with event-loop stalls, measured speech stretched by
breaks dropped from 6.6% to 0.08% at 3 concurrent calls and from 29.1% to 0.01% at 10.

## Compatibility

Tested with Pipecat v1.8.1 and v1.12.0.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
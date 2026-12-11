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

# Floe Speech-to-Text

> Streaming speech-to-text service over Floe's transcription WebSocket with per-call spend caps

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [Floe Labs](https://github.com/Floe-Labs)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/Floe-Labs/pipecat-floe)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`FloeSTTService` provides streaming speech-to-text through
[Floe](https://floelabs.xyz) — a unified billing ledger for voice AI where one
key powers the LLM, STT, and TTS legs of an agent, metered per call and bounded
by pre-call spend caps.

Unlike the LLM and TTS legs, streaming STT is **keyless-only** — it runs on
Floe's managed Deepgram key, so there is no per-request BYOK (`provider_key`) on
this leg. Metering and spend caps still apply.

Unlike the LLM and TTS legs (which are OpenAI-compatible base-URL swaps), Floe
streaming STT is a dedicated plugin: it opens a WebSocket to Floe, streams raw
PCM audio up, and receives JSON transcript messages back. It extends Pipecat's
`WebsocketSTTService` (the same base used by the Deepgram and Gladia services),
so connect/receive/reconnect scaffolding, audio buffering, and metrics are
inherited. Non-final results are emitted as `InterimTranscriptionFrame` and
final results as `TranscriptionFrame`.

> [card] [Source Repository](https://github.com/Floe-Labs/pipecat-floe)
>
> Source code, examples, and issues for the Floe integration

> [card] [PyPI Package](https://pypi.org/project/pipecat-floe/)
>
> The `pipecat-floe` package on PyPI

> [card] [Floe](https://floe-labs.gitbook.io/docs)
>
> Documentation and supported models for Floe

> [card] [API Keys](https://dev-dashboard.floelabs.xyz)
>
> Create and manage your Floe agent keys

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-floe
```

## Prerequisites

### Floe Account Setup

Before using the Floe STT service, you need:

1. **Floe Account**: Sign up at the [Floe dashboard](https://dev-dashboard.floelabs.xyz)
2. **API Key**: Create an agent key from your dashboard. New keys come with
   welcome credit that covers the first calls.

### Required Environment Variables

* `FLOE_API_KEY`: Your Floe agent key for authentication

## Configuration

**api\_key** `str` (default: None)

Floe agent key. Falls back to the `FLOE_API_KEY` environment variable if not
provided. Raises `ValueError` if neither is set.

**model** `str` (default: deepgram/nova-3)

Fully qualified `provider/model` STT identifier (for example
`"deepgram/nova-3"`).

**encoding** `str` (default: linear16)

Audio encoding of the PCM frames streamed to Floe. One of `"linear16"`,
`"mulaw"`, `"alaw"`. Pipecat transports deliver `linear16` PCM by default.

**sample\_rate** `int` (default: 16000)

Audio sample rate in Hz (8000–48000).

**language** `str` (default: en)

BCP-47 language hint.

**base\_url** `str` (default: wss\://credit-api.floelabs.xyz/v1/audio/transcriptions/stream)

Floe streaming-STT WebSocket URL.

**kwargs**

Additional keyword arguments passed through to the underlying
`WebsocketSTTService`.

## Usage

```python theme={null}
from pipecat_floe import FloeLLMService, FloeSTTService, FloeTTSService
from pipecat.pipeline.pipeline import Pipeline

# One Floe key powers all three legs, on a single budget.
stt = FloeSTTService(model="deepgram/nova-3")       # streaming STT (WebSocket)
llm = FloeLLMService(model="openai/gpt-4o-mini")
tts = FloeTTSService(model="openai/tts-1", voice="alloy")

# Build pipeline
pipeline = Pipeline([stt, llm, tts])
```

See the [source repository](https://github.com/Floe-Labs/pipecat-floe) for a
complete runnable example wiring a WebSocket transport → STT → LLM → TTS.

## Compatibility

Built and verified against Pipecat v1.7.0+. Check the [source
repository](https://github.com/Floe-Labs/pipecat-floe) for the latest tested
version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
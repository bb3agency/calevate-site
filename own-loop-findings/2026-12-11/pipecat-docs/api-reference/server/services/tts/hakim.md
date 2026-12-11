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

# Hakim Text-to-Speech

> HakimTTSService synthesizes Arabic-first realtime TTS, subclassing InterruptibleTTSService for interruption handling.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [tryHakimAI](https://github.com/tryHakimAI)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/tryHakimAI/hakim-pipecat)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`HakimTTSService` synthesizes speech from text using [Hakim](https://tryhakim.ai)'s
Arabic-first realtime text-to-speech API. It subclasses `InterruptibleTTSService`
(Hakim's realtime TTS has no mid-utterance cancel message and no word-level
timestamps, so interruption is handled by reconnecting rather than sending a cancel
frame) and opens one persistent connection to `WSS /v1/audio/speech/stream` -- each
sentence Pipecat sends to `run_tts` becomes one `speech.create` request on the same
socket, with no new TCP/TLS handshake per utterance.

> [card] [Source Repository](https://github.com/tryHakimAI/hakim-pipecat)
>
> Source code, examples, and issues for the Hakim integration

> [card] [Hakim Docs](https://tryhakim.ai/docs)
>
> Learn more about Hakim's speech services

> [card] [API Keys](https://tryhakim.ai)
>
> Create and manage your Hakim API keys from the dashboard (Settings -> API keys)

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`,
built and maintained by the Hakim team. It is not yet published to PyPI, so install
it directly from GitHub:

```bash theme={null}
uv pip install git+https://github.com/tryHakimAI/hakim-pipecat.git
```

## Prerequisites

### Hakim Account Setup

Before using the Hakim TTS service, you need:

1. **Hakim Account**: Sign up at [tryhakim.ai](https://tryhakim.ai)
2. **API Key**: Generate a key (format: `hk_live_...`) from the dashboard
   (Settings -> API keys), with the `tts:write` scope
3. **A voice**: pick a voice id or slug from the dashboard's Voices page

### Required Environment Variables

* `HAKIM_API_KEY`: Your Hakim API key. Falls back to this environment variable if
  `api_key` is not passed to the constructor.

## Configuration

**voice** `str` *required*

Hakim voice id or slug. Required -- there is no bundled default voice.

**api\_key** `str` (default: None)

Hakim API key. Falls back to the `HAKIM_API_KEY` environment variable if not
provided.

**model** `str` (default: hakim-fast-v1)

One of `"hakim-fast-v1"` (sub-120ms TTFB), `"hakim-v2"` (higher quality +
non-verbal tags), or `"hakim-v3"` (adds free-form `voice_prompt` control).

**cfg** `float` (default: 3.0)

Classifier-free-guidance weight, `0.0`-`10.0`.

**voice\_prompt** `str` (default: None)

Free-form voice-character description. Only honoured on `model="hakim-v3"` --
dropped elsewhere.

**region** `str` (default: auto)

Pins the session to a specific regional endpoint. One of `"auto"`, `"de"`,
`"uae"`, or `"ksa"`.

**base\_url** `str` (default: None)

Overrides the region table entirely (staging / self-hosted). Takes precedence
over `region`.

**settings** `HakimTTSService.Settings` (default: None)

Runtime-updatable settings. See [Settings](#settings) below.

### Settings

Runtime-updatable configuration passed via the `settings` constructor argument
using `HakimTTSService.Settings(...)`.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `cfg` | `float` | `3.0` | Classifier-free-guidance weight, `0.0`-`10.0`. |
| `voice_prompt` | `str` | `None` | Free-form voice-character description. Only honoured on `model="hakim-v3"`. |

> [!NOTE]
>
> See the [source repository](https://github.com/tryHakimAI/hakim-pipecat) for
> the authoritative, up-to-date configuration options.

## Usage

```python theme={null}
import os
from pipecat.pipeline.pipeline import Pipeline
from hakim_pipecat import HakimTTSService

tts = HakimTTSService(
    api_key=os.getenv("HAKIM_API_KEY"),
    voice="your-voice-id",
)

pipeline = Pipeline([
    transport.input(),               # audio/user input
    stt,                              # speech to text
    context_aggregator.user(),        # add user text to context
    llm,                              # LLM generates response
    tts,                               # Hakim TTS synthesis
    transport.output(),               # stream audio back to user
    context_aggregator.assistant(),   # store assistant response
])
```

## Compatibility

Tested with Pipecat v1.5.0. Check the [source
repository](https://github.com/tryHakimAI/hakim-pipecat) for the latest tested
version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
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

# Simplismart Text-to-Speech

> SimplismartHttpTTSService streams raw PCM TTS audio from Simplismart's /tts API endpoint for low-latency synthesis.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [simpli-smart](https://github.com/simpli-smart)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/simpli-smart/pipecat-simplismart)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`SimplismartHttpTTSService` generates speech from text using the
[Simplismart](https://simplismart.ai) streaming `/tts` API. Audio is returned as
raw PCM (s16le, mono) at 24 kHz, suitable for real-time voice pipelines.

> [card] [Source Repository](https://github.com/simpli-smart/pipecat-simplismart)
>
> Source code, examples, and issues for the Simplismart integration

> [card] [Simplismart](https://simplismart.ai)
>
> Learn more about Simplismart and its AI services

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`.

```bash theme={null}
uv add pipecat-simplismart
```

## Prerequisites

### Simplismart Account Setup

Before using the Simplismart text-to-speech service, you need a Simplismart
account and API key. See [Simplismart](https://simplismart.ai) to get started.

### Required Environment Variables

* `SIMPLISMART_API_KEY`: Bearer token used to authenticate TTS requests. Can be
  passed directly via the `api_key` constructor argument instead.
* `SIMPLISMART_TTS_URL`: TTS endpoint URL. Defaults to
  `https://api.simplismart.live/tts` if not set.

## Configuration

**api\_key** `str` (default: None)

Simplismart bearer token. Falls back to the `SIMPLISMART_API_KEY` environment
variable if not provided.

**base\_url** `str` (default: None)

TTS endpoint URL (e.g. `https://api.simplismart.live/tts`). Falls back to the
`SIMPLISMART_TTS_URL` environment variable, then to
`https://api.simplismart.live/tts`.

**aiohttp\_session** `aiohttp.ClientSession` (default: None)

Optional shared HTTP client session. If not provided, the service creates and
manages its own session.

**sample\_rate** `int` (default: None)

Output sample rate. Should match `SimplismartHttpTTSService.SAMPLE_RATE`
(24000) for correct playback.

**settings** `SimplismartHttpTTSService.Settings` (default: None)

Voice, model, and generation settings. See [Settings](#settings) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument
using `SimplismartHttpTTSService.Settings(...)`.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"canopylabs/orpheus-3b-0.1-ft"` | Simplismart TTS model identifier. |
| `voice` | `str` | `"tara"` | Voice used for speech generation. |
| `temperature` | `float` | `0.7` | Sampling temperature for speech generation. |
| `top_p` | `float` | `0.9` | Top-p nucleus sampling. |
| `repetition_penalty` | `float` | `1.5` | Repetition penalty. |
| `max_tokens` | `int` | `1000` | Max new tokens for the TTS model. |

> [!NOTE]
>
> Available parameters and defaults are defined by the integration. See the
> [source repository](https://github.com/simpli-smart/pipecat-simplismart) for
> the authoritative, up-to-date list.

## Usage

```python theme={null}
from pipecat_simplismart import SimplismartHttpTTSService

tts = SimplismartHttpTTSService(
    api_key="YOUR_KEY",
    base_url="https://api.simplismart.live/tts",
    sample_rate=SimplismartHttpTTSService.SAMPLE_RATE,
    settings=SimplismartHttpTTSService.Settings(
        model="canopylabs/orpheus-3b-0.1-ft",
        voice="tara",
    ),
)

# ... add tts to your pipeline.
```

## Compatibility

Tested with Pipecat v1.1.0 (`pipecat-ai>=0.0.86`). Check the [source
repository](https://github.com/simpli-smart/pipecat-simplismart) for the latest
tested version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
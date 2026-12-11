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

# Simplismart Speech-to-Text

> SimplismartSTTService POSTs WAV audio segments to Simplismart's HTTP /predict endpoint for segmented STT transcription.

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

`SimplismartSTTService` is a segmented speech-to-text service that POSTs WAV
audio segments to the [Simplismart](https://simplismart.ai) HTTP `/predict`
endpoint and emits `TranscriptionFrame`s. It requires upstream VAD (a
`VADProcessor` or transport/user-aggregator VAD) so speech segments are
delimited before transcription.

> [card] [Source Repository](https://github.com/simpli-smart/pipecat-simplismart)
>
> Source code, examples, and issues for the Simplismart integration

> [card] [Simplismart](https://simplismart.ai)
>
> Learn more about Simplismart's AI platform

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`.

```bash theme={null}
uv add pipecat-simplismart
```

## Prerequisites

### Simplismart Account Setup

Before using the Simplismart STT service, you need a Simplismart account and an
API key. See [Simplismart](https://simplismart.ai) to get started.

### Required Environment Variables

* `SIMPLISMART_API_KEY`: Bearer token used to authenticate requests. May be
  passed directly via the `api_key` constructor argument instead.
* `SIMPLISMART_STT_URL` *(optional)*: Full URL for the STT endpoint. Defaults to
  `https://api.simplismart.live/predict`.

## Configuration

**api\_key** `str` (default: None)

Bearer token. Falls back to the `SIMPLISMART_API_KEY` environment variable if
not provided.

**base\_url** `str` (default: None)

Full URL to the predict endpoint. Falls back to the `SIMPLISMART_STT_URL`
environment variable, then to `https://api.simplismart.live/predict`.

**aiohttp\_session** `aiohttp.ClientSession` (default: None)

Optional shared aiohttp session. If not provided, the service creates and owns
its own session.

**sample\_rate** `int` (default: None)

Input audio sample rate. Usually supplied by the pipeline configuration.

**settings** `SimplismartSTTService.Settings` (default: None)

Runtime-configurable STT settings. See [Settings](#settings) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument
using `SimplismartSTTService.Settings(...)`. The settings dataclass extends
Pipecat's common `STTSettings` (which includes `model` and `language`).

| Parameter | Type | Default | Description |
| - | - | - | - |
| `vad_filter` | `bool` | `True` | Enable server-side VAD filtering when supported. |
| `vad_onset` | `float` | `0.5` | VAD onset threshold. |
| `beam_size` | `int` | `4` | Beam search size for decoding. |
| `temperature` | `float` | `0.0` | Decoding temperature. |
| `strict_hallucination_reduction` | `bool` | `True` | Ask the server to apply extra anti-hallucination logic (Whisper). |

The default model is `openai/whisper-large-v3-turbo` and the default language is
`Language.EN`.

> [!NOTE]
>
> See the [source
> repository](https://github.com/simpli-smart/pipecat-simplismart) for the
> authoritative, up-to-date list of settings and defaults.

## Usage

Place a `VADProcessor` **before** `SimplismartSTTService` so VAD events reach the
segmented STT layer.

```python theme={null}
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.processors.audio.vad_processor import VADProcessor
from pipecat_simplismart import SimplismartSTTService

vad_processor = VADProcessor(vad_analyzer=SileroVADAnalyzer())
stt = SimplismartSTTService(
    api_key="YOUR_KEY",
    base_url="https://api.simplismart.live/predict",
)

# pipeline: ... transport.input(), vad_processor, stt, ...
```

The service outputs `TranscriptionFrame`s.

## Compatibility

Tested with Pipecat v1.1.0 (`pipecat-ai>=0.0.86`). Check the [source
repository](https://github.com/simpli-smart/pipecat-simplismart) for the latest
tested version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
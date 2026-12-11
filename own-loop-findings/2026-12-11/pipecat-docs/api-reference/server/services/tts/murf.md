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

# Murf AI Text-to-Speech

> MurfTTSService streams real-time TTS from Murf AI's WebSocket API with voice customization and styling options.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [murf-ai](https://github.com/murf-ai)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/murf-ai/pipecat-murf-tts)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`MurfTTSService` provides real-time text-to-speech synthesis using
[Murf AI](https://murf.ai/)'s WebSocket streaming API. It supports voice
customization options including style, rate, pitch, variation, and custom
pronunciation dictionaries.

> [card] [Source Repository](https://github.com/murf-ai/pipecat-murf-tts)
>
> Source code, examples, and issues for the Murf AI integration

> [card] [PyPI Package](https://pypi.org/project/pipecat-murf-tts/)
>
> The `pipecat-murf-tts` package on PyPI

> [card] [Murf API](https://murf.ai/api)
>
> Learn more about the Murf AI API and available voices

> [card] [API Keys](https://murf.ai/api/dashboard)
>
> Sign up and obtain your Murf API key from the dashboard

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-murf-tts
```

## Prerequisites

### Murf Account Setup

Before using the Murf TTS service, you need:

1. **Murf Account**: Sign up at [Murf AI](https://murf.ai/api/dashboard)
2. **API Key**: Obtain your API key from the dashboard

### Required Environment Variables

* `MURF_API_KEY`: Your Murf API key for authentication

## Configuration

**api\_key** `str` *required*

Murf API key for authentication.

**url** `str` (default: wss\://global.api.murf.ai/v1/speech/stream-input)

WebSocket URL for the Murf TTS API.

**params** `MurfTTSService.InputParams` (default: None)

Voice customization parameters. See [Input Parameters](#input-parameters)
below.

**text\_aggregation\_mode** `TextAggregationMode` (default: None)

How to aggregate incoming text before synthesis.

### Input Parameters

Voice settings passed via the `params` constructor argument using
`MurfTTSService.InputParams(...)`.

| Parameter | Type | Default | Range/Options | Description |
| - | - | - | - | - |
| `voice_id` | `str` | `"Matthew"` | Any valid Murf voice ID | Voice identifier for TTS synthesis. |
| `style` | `str` | `"Conversational"` | Voice-specific styles | Voice style (e.g., `"Conversational"`, `"Narration"`). |
| `rate` | `int` | `0` | `-50` to `50` | Speech rate adjustment. |
| `pitch` | `int` | `0` | `-50` to `50` | Pitch adjustment. |
| `pronunciation_dictionary` | `dict` | `None` | Custom pronunciation mappings | Dictionary for custom word pronunciations. |
| `variation` | `int` | `1` | `0` to `5` | Variation in pause, pitch, and speed (Gen2 only). |
| `multi_native_locale` | `str` | `None` | Language codes (e.g., `"en-US"`) | Language for Gen2 model audio. |
| `model` | `str` | `"FALCON"` | `"FALCON"`, `"GEN2"` | The model to use for audio output. |
| `sample_rate` | `int` | `44100` | `8000`, `16000`, `24000`, `44100`, `48000` | Audio sample rate in Hz. |
| `channel_type` | `str` | `"MONO"` | `"MONO"`, `"STEREO"` | Audio channel configuration. |
| `format` | `str` | `"PCM"` | `"MP3"`, `"WAV"`, `"FLAC"`, `"ALAW"`, `"ULAW"`, `"PCM"`, `"OGG"` | Audio output format. |

> [!NOTE]
>
> Available parameters and defaults are defined by the integration. See the
> [source repository](https://github.com/murf-ai/pipecat-murf-tts) for the
> authoritative, up-to-date list.

## Usage

```python theme={null}
import os

from pipecat.pipeline.pipeline import Pipeline
from pipecat_murf_tts import MurfTTSService

tts = MurfTTSService(
    api_key=os.getenv("MURF_API_KEY"),
    params=MurfTTSService.InputParams(
        voice_id="Matthew",
        style="Conversational",
        rate=0,
        pitch=0,
        sample_rate=44100,
        format="PCM",
    ),
)

# ... add tts to your pipeline:
pipeline = Pipeline([
    context_aggregator.user(),
    llm,
    tts,
    context_aggregator.assistant(),
])
```

## Compatibility

Tested with Pipecat v0.0.108. Check the [source
repository](https://github.com/murf-ai/pipecat-murf-tts) for the latest tested
version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
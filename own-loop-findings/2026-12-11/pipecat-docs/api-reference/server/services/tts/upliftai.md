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

# Uplift AI Text-to-Speech

> UpliftHttpTTSService converts text to speech with Uplift AI's HTTP TTS API for high-quality, low-latency synthesis.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [havkerboi123](https://github.com/havkerboi123)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/havkerboi123/pipecat-upliftai-tts)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`UpliftHttpTTSService` converts text into speech using
[Uplift AI's](https://upliftai.org) HTTP text-to-speech API. It provides
high-quality, low-latency synthesis optimized for conversational AI in local
languages such as Urdu, with multiple voice options and audio formats.

> [card] [Source Repository](https://github.com/havkerboi123/pipecat-upliftai-tts)
>
> Source code, examples, and issues for the Uplift AI integration

> [card] [Uplift AI](https://upliftai.org)
>
> Learn more about Uplift AI's text-to-speech service

> [card] [API Keys](https://platform.upliftai.org/studio/api-keys)
>
> Create and manage your Uplift AI API keys

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`.
It is not yet published to PyPI, so install it directly from GitHub:

```bash theme={null}
uv pip install git+https://github.com/havkerboi123/pipecat-upliftai-tts.git
```

## Prerequisites

### Uplift AI Account Setup

Before using the Uplift AI text-to-speech service, you need:

1. **Uplift AI Account**: Sign up at [Uplift AI](https://upliftai.org)
2. **API Key**: Generate an API key from the
   [API Keys page](https://platform.upliftai.org/studio/api-keys) (format:
   `sk_api_...`)

### Required Environment Variables

* `UPLIFT_API_KEY`: Your Uplift AI API key for authentication

## Configuration

**api\_key** `str` *required*

Uplift AI API key for authentication (format: `sk_api_...`).

**base\_url** `str` (default: [https://api.upliftai.org/v1/synthesis/text-to-speech](https://api.upliftai.org/v1/synthesis/text-to-speech))

Base URL for the Uplift TTS API endpoint.

**voice\_id** `str` (default: v\_8eelc901)

Uplift voice identifier. Available voices: `v_8eelc901` (Info/Edu),
`v_kwmp7zxt` (Gen Z), `v_yypgzenx` (Dada Jee), `v_30s70t3a` (Nostalgic News).

**output\_format** `str` (default: WAV\_22050\_16)

Audio output format. Available formats: `WAV_22050_16`, `WAV_22050_32`,
`MP3_22050_32`, `MP3_22050_64`, `MP3_22050_128`, `OGG_22050_16`,
`ULAW_8000_8`.

**sample\_rate** `int` (default: 22050)

Audio sample rate in Hz.

**aiohttp\_session** `aiohttp.ClientSession` (default: None)

Optional shared aiohttp session used for API requests. If not provided, the
service creates and manages its own session.

**params** `UpliftHttpTTSService.InputParams` (default: None)

Optional input parameters for voice and output-format overrides. See
[InputParams](#inputparams) below.

### InputParams

Optional configuration passed via the `params` constructor argument using
`UpliftHttpTTSService.InputParams(...)`.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `voice_id` | `Optional[str]` | `None` | Optional default voice ID override. |
| `output_format` | `Optional[str]` | `"WAV_22050_16"` | Audio output format. |

> [!NOTE]
>
> Available voices, formats, and defaults are defined by the integration. See
> the [source repository](https://github.com/havkerboi123/pipecat-upliftai-tts)
> for the authoritative, up-to-date list.

## Usage

```python theme={null}
import os
import aiohttp
from pipecat.pipeline.pipeline import Pipeline
from pipecat_upliftai import UpliftHttpTTSService

async with aiohttp.ClientSession() as session:
    llm = ...  # Your LLM service
    stt = ...  # Your STT service

    tts = UpliftHttpTTSService(
        aiohttp_session=session,
        api_key=os.getenv("UPLIFT_API_KEY"),
        voice_id="v_8eelc901",  # Info/Edu voice
        output_format="WAV_22050_16",
    )

    pipeline = Pipeline([
        transport.input(),               # audio/user input
        stt,                             # speech to text
        context_aggregator.user(),       # add user text to context
        llm,                             # LLM generates response
        tts,                             # Uplift TTS synthesis
        transport.output(),              # stream audio back to user
        context_aggregator.assistant(),  # store assistant response
    ])
```

You can also switch voice or output format at runtime:

```python theme={null}
await tts.set_voice_id("v_kwmp7zxt")        # Switch to Gen Z voice
await tts.set_output_format("MP3_22050_128")
```

## Compatibility

Tested with Pipecat v0.0.86 and later. Check the [source
repository](https://github.com/havkerboi123/pipecat-upliftai-tts) for the latest
tested version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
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

# PyAI Speak Text-to-Speech

> PyAITTSService streams PCM audio from PyAI Speak for TTS, using a server-side key and a voice selected from the PyAI catalog.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [atomsai (PyAI)](https://github.com/atomsai)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/atomsai/pyai-speech-integrations)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`PyAITTSService` provides streamed PCM speech synthesis through PyAI Speak in a Pipecat pipeline.

> [card] [Source and examples](https://github.com/atomsai/pyai-speech-integrations/tree/main/pipecat-pyai)
>
> PyAI-maintained source, Apache-2.0 license, and examples.

> [card] [PyAI integration guide](https://docs.pyai.com/guides/pipecat)
>
> Framework setup and provider configuration.

## Installation

```bash theme={null}
uv add pipecat-pyai==0.1.5
```

Python 3.11 to 3.14 is required. The package declares Pipecat `>=1.3.0,<2.0`.
A two-turn audio flow was exercised with Pipecat 1.8.1; this is not qualification
of every version in that range. Version 0.1.4's STT startup-settings correction
was checked separately from that earlier audio run. Version 0.1.5 adds the
standalone WebRTC example, public source/documentation links, and TTS session
cleanup. Its package and framework compatibility checks generate no audio.

## Prerequisites

Create a PyAI account and a server-side key with the `speak:synthesize` scope.
Before running audio, verify the selected project, billing environment, and
limits with `GET https://api.pyai.com/v1/me`. Usage is charged or limited according
to that key; Pipecat hosting, transport, and LLM costs are separate.

### Required Environment Variables

* `PYAI_API_KEY`: the server-side PyAI key. Keep it out of browser code and source control.

## Configuration

```python theme={null}
from pipecat_pyai import PyAITTSService
```

### PyAITTSService

**voice** `str` *required*

Required streaming-capable voice ID from `GET https://api.pyai.com/v1/voices`.

**api\_key** `str | None`

Default: `None`. Server-side PyAI key. When omitted, reads `PYAI_API_KEY`.
Raises `ValueError` if neither is supplied.

**base\_url** `str` (default: [https://api.pyai.com](https://api.pyai.com))

PyAI API base URL.

**model** `str` (default: pyai-speak)

PyAI model identifier.

**sample\_rate** `int | None`

Default: `None`. Audio sample rate in Hz. When omitted, uses the pipeline
audio rate.

**aiohttp\_session** `aiohttp.ClientSession | None`

Default: `None`. Optional HTTP session owned by the caller. When omitted, the
service creates and closes its own session.

Additional keyword arguments are forwarded to Pipecat's base service.

### Settings

Configure provider options in the constructor. The adapter initializes Pipecat
settings metadata, but does not implement runtime provider-setting updates.
Create a new service to change model or voice; do not pass a second `settings=` argument.

## Usage

The following function builds the output part of a pipeline from existing components.
See the [complete WebRTC demo](https://github.com/atomsai/pyai-speech-integrations/blob/main/demos/pipecat_bot.py)
for transport, VAD, LLM, worker, and disconnect handling.

```python theme={null}
from pipecat.pipeline.pipeline import Pipeline
from pipecat_pyai import PyAITTSService


def speech_output(llm, transport, assistant_aggregator):
    tts = PyAITTSService(voice="stock_emma_en_gb")
    return Pipeline([llm, tts, transport.output(), assistant_aggregator])
```

## Frames

Generated PCM is delivered in `TTSAudioRawFrame` objects. The Pipecat base TTS service handles text and utterance framing.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
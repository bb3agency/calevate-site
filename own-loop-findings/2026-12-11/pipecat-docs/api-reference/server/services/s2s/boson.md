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

# Boson Higgs Realtime

> Real-time speech-to-speech service powered by Boson AI's Higgs Realtime API

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [Boson AI](https://github.com/boson-ai)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/boson-ai/pipecat-boson)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`BosonRealtimeLLMService` connects a Pipecat pipeline to Boson AI's Higgs
Realtime API. It accepts live audio or text and streams audio or text responses
without requiring separate STT, LLM, and TTS services.

The community integration supports voice activity detection, interruption
handling, user transcriptions, function calling, and text-only responses.

## Installation

Install the community-maintained package from PyPI:

```bash theme={null}
uv add pipecat-boson
```

## Configuration

Set your Boson API key and the Higgs Realtime endpoint in the server
environment:

```bash theme={null}
export BOSON_API_KEY=bai-xxxx
export BOSON_REALTIME_URL=wss://api.boson.ai/v1/realtime/
export BOSON_REALTIME_MODEL=higgs-realtime
```

Create the service and add it to your Pipecat pipeline in place of separate
STT, LLM, and TTS services:

```python theme={null}
import os

from pipecat_boson.realtime import BosonRealtimeLLMService


llm = BosonRealtimeLLMService(
    url=os.environ["BOSON_REALTIME_URL"],
    api_key=os.environ["BOSON_API_KEY"],
    model=os.getenv("BOSON_REALTIME_MODEL", "higgs-realtime"),
    voice="default",
    instructions="You are a concise and helpful voice assistant.",
)
```

### Common parameters

**url** `str` *required*

Higgs Realtime WebSocket endpoint.

**api\_key** `str` *required*

Boson API key. It is required when using the hosted API.

**model** `str` (default: higgs-realtime)

Higgs Realtime model ID.

**voice** `str` (default: default)

Voice preset or voice ID used for audio responses.

**instructions** `str`

System instructions used to initialize the realtime session.

**output\_modalities** `List[Literal['audio', 'text']]` (default: \['audio'])

Response modality. Choose exactly one of audio or text.

**turn\_detection** `Dict` (default: server\_vad)

OpenAI-compatible server or semantic VAD configuration.

**input\_audio\_transcription** `Dict`

Optional input transcription configuration. A non-empty model enables user
transcript frames.

**tools** `Any`

Python functions or Pipecat-compatible tool definitions available to the
model.

See the integration README for the complete constructor and session
configuration reference.

### Minimal pipeline

The following example assumes `transport` is an existing Pipecat audio
transport:

```python theme={null}
from pipecat.pipeline.pipeline import Pipeline
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
)


context = LLMContext()
user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
    context,
    realtime_service_mode=True,
)

pipeline = Pipeline(
    [
        transport.input(),
        user_aggregator,
        llm,
        transport.output(),
        assistant_aggregator,
    ]
)
```

## Compatibility

The current package supports `pipecat-ai>=1.4.0,<2` and is tested with Pipecat
v1.6.0. Refer to the integration repository for the latest compatibility
information.

## Resources

> [card] [Integration guide](https://github.com/boson-ai/pipecat-boson#readme)
>
> Setup instructions, complete examples, configuration options, and
> troubleshooting

> [card] [PyPI package](https://pypi.org/project/pipecat-boson/)
>
> Package releases and installation metadata

> [card] [Boson documentation](https://docs.boson.ai/)
>
> Higgs Realtime API documentation

> [card] [Boson API keys](https://docs.boson.ai/authentication)
>
> Create and configure a Boson API key


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
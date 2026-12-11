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

# Protoface Video Avatar

> ProtofaceVideoService renders Pipecat TTS output through a real-time Protoface video avatar for conversational AI.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [protoface-ai](https://github.com/protoface-ai)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/protoface-ai/protoface-plugin-pipecat)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`ProtofaceVideoService` renders Pipecat TTS output through a real-time Protoface
video avatar. It consumes TTS audio and emits synchronized avatar video
(`OutputImageRawFrame`) and audio (`SpeechOutputAudioRawFrame`) downstream.

Use it with any Pipecat transport that supports audio and video output.

> [card] [Source Repository](https://github.com/protoface-ai/protoface-plugin-pipecat)
>
> Source code, examples, and issues for the Protoface integration

> [card] [PyPI Package](https://pypi.org/project/pipecat-protoface/)
>
> The `pipecat-protoface` package on PyPI

> [card] [Protoface Documentation](https://docs.protoface.com)
>
> Official Protoface documentation and guides

> [card] [Protoface Platform](https://protoface.com)
>
> Create avatars and manage API access

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-protoface
```

Install any Pipecat extras required by your chosen transport and AI services
separately.

## Prerequisites

### Protoface Account Setup

Before using the Protoface video service, you need:

1. **Protoface API key**: Get access through the [Protoface Platform](https://protoface.com)
2. **Protoface avatar ID**: Create or select an avatar in the Protoface Platform
   and copy its ID

You'll also need API keys for the Pipecat services used in your pipeline.

### Required Environment Variables

* `PROTOFACE_API_KEY`: Your Protoface API key
* `PROTOFACE_AVATAR_ID`: Your Protoface avatar ID

## Configuration

Constructor parameters for `ProtofaceVideoService`:

**api\_key** `str` *required*

Protoface API key for authentication.

**avatar\_id** `str` *required*

Protoface avatar ID for the hosted avatar session.

**api\_url** `str` (default: [https://api.protoface.com](https://api.protoface.com))

Protoface API URL. Most users can omit this.

**max\_duration\_seconds** `int` (default: None)

Maximum session duration in seconds.

**metadata** `Mapping` (default: None)

Metadata to attach when creating the Protoface session.

**settings** `ProtofaceVideoSettings` (default: None)

Advanced settings for buffering and client readiness. Most users can omit
this.

> [!NOTE]
>
> For the latest examples and configuration options, see the [source
> repository](https://github.com/protoface-ai/protoface-plugin-pipecat).

## Usage

### Basic Setup

```python theme={null}
import os

from pipecat_protoface import ProtofaceVideoService
from pipecat.pipeline.pipeline import Pipeline

protoface = ProtofaceVideoService(
    api_key=os.environ["PROTOFACE_API_KEY"],
    avatar_id=os.environ["PROTOFACE_AVATAR_ID"],
)

pipeline = Pipeline([
    transport.input(),
    stt,
    context_aggregator.user(),
    llm,
    tts,
    protoface,  # Video avatar (emits synchronized audio/video)
    transport.output(),
    context_aggregator.assistant(),
])
```

### Realtime Speech-to-Speech

For realtime speech-to-speech services, place `ProtofaceVideoService` after your
realtime LLM service and before the output transport:

```python theme={null}
pipeline = Pipeline([
    transport.input(),
    context_aggregator.user(),
    gemini_live,
    context_aggregator.assistant(),
    protoface,
    transport.output(),
])
```

See the
[example](https://github.com/protoface-ai/protoface-plugin-pipecat/blob/master/examples/video_service.py)
in the source repository for a complete WebRTC pipeline using Gemini Live.

## Compatibility

Tested with Pipecat v1.4.0+ (Python 3.11 to 3.14). Check the [source
repository](https://github.com/protoface-ai/protoface-plugin-pipecat) for the
latest compatibility notes and examples.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
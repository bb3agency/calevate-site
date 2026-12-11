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

# SonexLabs Text-to-Speech

> SonexTTSService converts text to speech with SonexLabs' streaming TTS API.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [ayushi-agarwall](https://github.com/ayushi-agarwall)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/sonexlabs/pipecat-sonex)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`SonexTTSService` converts text into speech using [SonexLabs'](https://sonexlabs.com)
streaming text-to-speech API. It streams audio over HTTP with connection
keep-alive for low time-to-first-audio, and supports multiple voices and
languages, with automatic language detection when none is specified.

> [card] [Source Repository](https://github.com/sonexlabs/pipecat-sonex)
>
> Source code, examples, and issues for the SonexLabs integration

> [card] [SonexLabs](https://sonexlabs.com)
>
> Learn more about SonexLabs' text-to-speech service

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-sonex
```

## Prerequisites

### SonexLabs Account Setup

Before using the SonexLabs text-to-speech service, you need:

1. **SonexLabs Account**: Sign up at [SonexLabs](https://sonexlabs.com)
2. **API Key**: Generate an API key from your account dashboard
3. **Voice Selection**: Pick a voice ID from your account's available voices

### Required Environment Variables

* `SONEX_API_KEY`: Your SonexLabs API key for authentication

## Configuration

**api\_key** `str` *required*

SonexLabs API key.

**voice** `str` *required*

Voice ID to use for synthesis.

**language** `str` (default: None)

Optional language override. Leave unset to auto-detect from the input text.

**settings** `SonexTTSService.Settings` (default: None)

Runtime-configurable settings, such as `speed`.

## Usage

```python theme={null}
import os

from pipecat.pipeline.pipeline import Pipeline
from pipecat_sonex import SonexTTSService

tts = SonexTTSService(
    api_key=os.getenv("SONEX_API_KEY"),
    voice=os.getenv("SONEX_VOICE_ID"),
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

## Compatibility

Tested with Pipecat v1.7.0.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
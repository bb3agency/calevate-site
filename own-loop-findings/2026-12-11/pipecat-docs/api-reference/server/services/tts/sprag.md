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

# Sprag Text-to-Speech

> SpragTTSService provides real-time text-to-speech using Sprag's WebSocket API.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [sprag-ai](https://github.com/sprag-ai)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/sprag-ai/pipecat-sprag)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`SpragTTSService` provides real-time text-to-speech synthesis using [Sprag](https://sprag.ai)'s WebSocket API.

> [card] [Source Repository](https://github.com/sprag-ai/pipecat-sprag)
>
> Source code, examples, and issues for the Sprag integration

> [card] [Sprag Docs](https://sprag.ai/docs/integrations/pipecat)
>
> Official Sprag documentation for Pipecat

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`.

```bash theme={null}
uv add pipecat-sprag
```

## Prerequisites

### Sprag Account Setup

Before using Sprag TTS, you need:

1. **Sprag Account**: Sign up at [sprag.ai](https://sprag.ai/auth/signup)
2. **API Key**: Generate an API key in the [Sprag app](https://sprag.ai/app/api-keys)

### Required Environment Variables

* `SPRAG_API_KEY`: Your Sprag API key. May be passed directly via the `api_key` constructor argument instead.

## Configuration

**api\_key** `str` (default: None)

Sprag API key. Falls back to the `SPRAG_API_KEY` environment variable.

**url** `str` (default: wss\://api.sprag.ai/v1/audio/speech)

Sprag streaming speech WebSocket URL.

**connect\_timeout** `float` (default: 10.0)

Session setup timeout in seconds.

**settings** `SpragTTSService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

### Settings

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"chorus"` | Sprag speech model. |
| `voice` | `str` | `"wade"` | Voice ID: a [preset voice](https://sprag.ai/docs/tts/voices/presets) or a voice created in your organization. |

Changing `model` or `voice` at runtime reconnects the session.

## Usage

```python theme={null}
from pipecat_sprag.tts import SpragTTSService

tts = SpragTTSService(settings=SpragTTSService.Settings(voice="marin"))
```

```python theme={null}
pipeline = Pipeline([
    transport.input(),
    stt,
    user_aggregator,
    llm,
    tts,
    transport.output(),
    assistant_aggregator,
])
```

## Compatibility

Tested with Pipecat v1.12.0 (`pipecat-ai>=1.8,<2`). Check the [source repository](https://github.com/sprag-ai/pipecat-sprag) for the latest tested version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
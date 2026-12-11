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

# Respeecher Text-to-Speech

> RespeecherTTSService streams real-time TTS audio over a WebSocket connection to Respeecher's voice synthesis API.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [respeecher](https://github.com/respeecher)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/respeecher/pipecat-respeecher)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`RespeecherTTSService` generates speech from text using
[Respeecher's](https://www.respeecher.com/real-time-tts-api) real-time TTS API.
It streams audio over a WebSocket connection and supports voice customization
via sampling parameters, with both English and Ukrainian language models
available.

> [card] [Source Repository](https://github.com/respeecher/pipecat-respeecher)
>
> Source code, examples, and issues for the Respeecher integration

> [card] [PyPI Package](https://pypi.org/project/pipecat-respeecher/)
>
> The `pipecat-respeecher` package on PyPI

> [card] [Respeecher TTS API](https://www.respeecher.com/real-time-tts-api)
>
> Learn more about Respeecher's real-time TTS API

> [card] [API Keys](https://space.respeecher.com/api-keys)
>
> Create and manage your Respeecher Space API keys

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-respeecher
```

## Prerequisites

### Respeecher Account Setup

Before using the Respeecher TTS service, you need:

1. **Respeecher Account**: Sign up at [Respeecher Space](https://space.respeecher.com/)
2. **API Key**: Create a key from your [API keys page](https://space.respeecher.com/api-keys)

### Required Environment Variables

* `RESPEECHER_API_KEY`: Your Respeecher Space API key for authentication

## Configuration

**api\_key** `str` *required*

Respeecher API key for authentication.

**settings** `RespeecherTTSService.Settings` *required*

Respeecher TTS settings (model, voice, sampling params). See
[Settings](#settings) below.

**url** `str` (default: wss\://api.respeecher.com/v1)

WebSocket base URL for the Respeecher TTS API.

**sample\_rate** `int` (default: None)

Audio sample rate. If `None`, uses the default sample rate.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument
using `RespeecherTTSService.Settings(...)`. The service requires a `model` and a
`voice` to be set.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `voice` | `str` | (required) | Voice ID used for synthesis. |
| `model` | `str` | `"public/tts/en-rt"` | Model path. Use `"public/tts/ua-rt"` for the Ukrainian model. |
| `sampling_params` | `dict` | `{}` | Sampling parameters used for speech synthesis. |

> [!NOTE]
>
> See the [source repository](https://github.com/respeecher/pipecat-respeecher)
> and Respeecher's [Sampling Parameters
> Guide](https://space.respeecher.com/docs/api/tts/sampling-params-guide) for
> the authoritative, up-to-date list of options.

## Usage

```python theme={null}
import os
from pipecat_respeecher import RespeecherTTSService

tts = RespeecherTTSService(
    api_key=os.getenv("RESPEECHER_API_KEY"),
    settings=RespeecherTTSService.Settings(
        voice="samantha",
    ),
)
```

To use the Ukrainian language model, set the corresponding `model` and `voice`:

```python theme={null}
import os
from pipecat_respeecher import RespeecherTTSService

tts = RespeecherTTSService(
    api_key=os.getenv("RESPEECHER_API_KEY"),
    settings=RespeecherTTSService.Settings(
        voice="olesia-conversation",
        model="public/tts/ua-rt",
    ),
)
```

## Compatibility

Requires Pipecat v1.1.0 or newer and has been tested with v1.1.0. Check the
[source repository](https://github.com/respeecher/pipecat-respeecher) for the
latest tested version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
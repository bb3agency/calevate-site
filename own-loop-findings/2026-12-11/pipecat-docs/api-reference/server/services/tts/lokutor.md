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

# Lokutor Text-to-Speech

> LokutorTTSService generates TTS over a persistent WebSocket connection to Lokutor's speech synthesis API.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [lokutor-ai](https://github.com/lokutor-ai)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/lokutor-ai/pipecat-lokutor)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`LokutorTTSService` generates speech from text using [Lokutor](https://lokutor.com)'s
text-to-speech API over a persistent WebSocket connection. Lokutor speaks 13
languages (see the [Lokutor docs](https://docs.lokutor.com) for the current
list). The text can carry expression tags such as `[laugh]`, `[sigh]` and
`[breath]`, which the service passes through unchanged. The service outputs `TTSAudioRawFrame`s.
For speech-to-text, see [Lokutor STT](https://docs.pipecat.ai/api-reference/server/services/stt/lokutor.md)
in the same package.

> [card] [Source Repository](https://github.com/lokutor-ai/pipecat-lokutor)
>
> Source code, examples, and issues for the Lokutor integration

> [card] [PyPI Package](https://pypi.org/project/pipecat-lokutor/)
>
> The `pipecat-lokutor` package on PyPI

> [card] [Lokutor App](https://app.lokutor.com)
>
> Get an API key and test available voices

> [card] [Documentation](https://docs.lokutor.com)
>
> Lokutor API and service documentation

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-lokutor
```

## Prerequisites

### Lokutor Account Setup

Before using the Lokutor TTS service, you need:

1. **Lokutor Account**: Sign up and get an API key at [app.lokutor.com](https://app.lokutor.com)
2. **API Key**: Used to authenticate the WebSocket connection

### Required Environment Variables

* `LOKUTOR_API_KEY`: Your Lokutor API key (used by the example to populate `api_key`)

## Configuration

**api\_key** `str` *required*

Lokutor API key, sent in the `X-API-Key` header of the WebSocket connection.

**sample\_rate** `int` (default: None)

Output audio sample rate in Hz. `None` uses the pipeline's; Lokutor's 44.1 kHz
audio is resampled to it.

**settings** `LokutorTTSService.Settings` (default: None)

Runtime settings. See [Settings](#settings) below.

**base\_url** `str` (default: wss\://api.lokutor.com/ws/tts)

WebSocket URL of the TTS endpoint.

### Settings

Every request carries the voice and the language. Change them during a call
with `TTSUpdateSettingsFrame`.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `voice` | `str` | `"F1"` | Voice slot `F1` to `F5` or `M1` to `M5` (each language has its own speaker in each slot), or a cloned voice ID (`clone_...`). |
| `language` | `Language` | `EN` | Language of the text. Spanish regions with their own speakers (`ES_MX`, `ES_AR` and others) keep their region; other regional variants use the base language. |
| `temperature` | `float` | `None` | How varied the delivery is, from 0.1 to 1.0. `None` uses the server's default. |

> [!NOTE]
>
> Available parameters and defaults are defined by the integration. See the
> [source repository](https://github.com/lokutor-ai/pipecat-lokutor) for the
> authoritative, up-to-date list.

## Usage

```python theme={null}
import os

from pipecat.transcriptions.language import Language
from pipecat_lokutor import LokutorTTSService

tts = LokutorTTSService(
    api_key=os.getenv("LOKUTOR_API_KEY"),
    settings=LokutorTTSService.Settings(
        voice="F1",
        language=Language.EN,
    ),
)

# ... add tts to your pipeline:
from pipecat.pipeline.pipeline import Pipeline

pipeline = Pipeline([
    transport.input(),
    stt,
    llm,
    tts,
    transport.output(),
])
```

## Compatibility

Tested with Pipecat 1.17.0 and 1.18.0 (`pipecat-lokutor` 0.4.0, which requires
`pipecat-ai>=1.17.0`). Check the [source
repository](https://github.com/lokutor-ai/pipecat-lokutor) for the latest tested
version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
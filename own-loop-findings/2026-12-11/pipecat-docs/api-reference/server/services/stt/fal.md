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

# Fal Wizper Speech-to-Text

> FalSTTService transcribes speech segments with Fal's Wizper API, using VAD-segmented audio to cut STT cost and latency.

## Overview

`FalSTTService` provides speech-to-text capabilities using Fal's Wizper API with Voice Activity Detection (VAD) to process only speech segments, optimizing API usage and improving response time for efficient transcription.

> [card] [Fal STT API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.fal.stt.html)
>
> Pipecat's API methods for Fal Wizper integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-fal.py)
>
> Complete example with VAD integration

> [card] [Fal Documentation](https://fal.ai/models/fal-ai/wizper)
>
> Official Fal Wizper documentation and features

> [card] [Fal Platform](https://fal.ai/)
>
> Access API keys and Wizper models

## Installation

To use Fal services, install the required dependency:

```bash theme={null}
uv add "pipecat-ai[fal]"
```

## Prerequisites

### Fal Account Setup

Before using Fal STT services, you need:

1. **Fal Account**: Sign up at [Fal Platform](https://fal.ai/)
2. **API Key**: Generate an API key from your account dashboard
3. **Model Access**: Ensure access to the Wizper transcription model

### Required Environment Variables

* `FAL_KEY`: Your Fal API key for authentication

## Configuration

### FalSTTService

**api\_key** `str` (default: None)

Fal API key. If not provided, uses `FAL_KEY` environment variable. Raises
`ValueError` when neither is set.

**aiohttp\_session** `aiohttp.ClientSession` (default: None)

Optional aiohttp ClientSession for HTTP requests. If not provided, a session
will be created and managed internally.

**task** `str` (default: transcribe)

Task to perform (`"transcribe"` or `"translate"`).

**chunk\_level** `str` (default: segment)

Level of chunking (`"segment"`).

**version** `str` (default: "3")

Version of the Wizper model to use.

**sample\_rate** `int` (default: None)

Audio sample rate in Hz. When `None`, uses the pipeline's configured sample
rate.

**params** `FalSTTService.InputParams` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=FalSTTService.Settings(...)` instead.

**settings** `FalSTTService.Settings` (default: None)

Runtime-configurable settings for the STT service. See [Settings](#settings)
below.

**ttfs\_p99\_latency** `float` (default: FAL\_TTFS\_P99)

P99 latency from speech end to final transcript in seconds. Override for your
deployment.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `FalSTTService.Settings(...)`. These can be updated mid-conversation with `STTUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `None` | Not sent by this service; reported only as the model name in metrics and traces. *(Inherited from base STT settings.)* |
| `language` | `Language \| str` | `Language.EN` | Language of the audio input. `None` isn't supported: every segment then fails with an `ErrorFrame`. *(Inherited from base STT settings.)* |

## Usage

### Basic Setup

```python theme={null}
import os

from pipecat.services.fal.stt import FalSTTService

stt = FalSTTService(
    api_key=os.getenv("FAL_KEY"),
)
```

### With Custom Parameters

```python theme={null}
from pipecat.services.fal.stt import FalSTTService
from pipecat.transcriptions.language import Language

stt = FalSTTService(
    api_key=os.getenv("FAL_KEY"),
    task="transcribe",
    version="3",
    settings=FalSTTService.Settings(
        language=Language.ES,
    ),
)
```

### Translation Mode

```python theme={null}
stt = FalSTTService(
    api_key=os.getenv("FAL_KEY"),
    task="translate",
    settings=FalSTTService.Settings(
        language=Language.FR,
    ),
)
```

## Notes

* **Segmented processing**: `FalSTTService` inherits from `SegmentedSTTService`, which buffers audio during speech (detected by VAD) and sends complete segments for transcription. This means it does not provide interim results -- only final transcriptions after each speech segment.
* **Translation support**: Set `task="translate"` to translate audio into English, regardless of the input language.
* **Wizper versions**: The `version` parameter selects the underlying Whisper model version. Version `"3"` is the default and recommended for best accuracy.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
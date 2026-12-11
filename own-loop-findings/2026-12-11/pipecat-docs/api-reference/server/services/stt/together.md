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

# Together AI Speech-to-Text

> TogetherSTTService streams real-time STT via Together AI's OpenAI-compatible WebSocket transcription endpoints.

## Overview

`TogetherSTTService` provides real-time speech recognition using Together AI's WebSocket API with OpenAI-compatible speech-to-text endpoints. It supports streaming transcription with interim results and automatic reconnection.

> [card] [Together AI STT API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.together.stt.html)
>
> Pipecat's API methods for Together AI STT

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/transcription/transcription-together.py)
>
> Complete transcription example

> [card] [Together AI Documentation](https://docs.together.ai/reference/audio-transcriptions-realtime)
>
> Official Together AI Realtime API documentation

> [card] [Together AI Platform](https://together.ai/)
>
> Access models and manage API keys

## Installation

To use Together AI STT services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[together]"
```

## Prerequisites

### Together AI Account Setup

Before using Together AI STT services, you need:

1. **Together AI Account**: Sign up at [Together AI](https://together.ai/)
2. **API Key**: Generate an API key from your account dashboard
3. **Model Selection**: Choose from available transcription models

### Required Environment Variables

* `TOGETHER_API_KEY`: Your Together AI API key for authentication

## Configuration

**api\_key** `str` *required*

Together AI API key for authentication.

**sample\_rate** `int | None` (default: None)

Audio sample rate in Hz. When `None`, uses the pipeline's configured sample
rate. Audio is resampled to 16 kHz, the only rate Together AI accepts, before
it is sent.

**base\_url** `str` (default: wss\://api.together.ai/v1)

WebSocket base URL for Together AI API.

**settings** `TogetherSTTService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

**ttfs\_p99\_latency** `float` (default: 1.00)

P99 latency from speech end to final transcript in seconds. Override for your
deployment. See
[https://github.com/pipecat-ai/stt-benchmark](https://github.com/pipecat-ai/stt-benchmark).

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `TogetherSTTService.Settings(...)`. These can be updated mid-conversation with `STTUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"openai/whisper-large-v3"` | Model identifier. *(Inherited.)* |
| `language` | `Language \| str` | `Language.EN` | Language for transcription. Not sent by this service, so it has no effect. *(Inherited)* |

## Usage

### Basic Setup

```python theme={null}
import os
from pipecat.services.together.stt import TogetherSTTService

stt = TogetherSTTService(
    api_key=os.getenv("TOGETHER_API_KEY"),
)
```

### With Custom Settings

```python theme={null}
from pipecat.services.together.stt import TogetherSTTService
from pipecat.transcriptions.language import Language

stt = TogetherSTTService(
    api_key=os.getenv("TOGETHER_API_KEY"),
    settings=TogetherSTTService.Settings(
        model="openai/whisper-large-v3",
        language=Language.EN,
    ),
)
```

### In a Voice Pipeline

```python theme={null}
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.pipeline.pipeline import Pipeline
from pipecat.processors.audio.vad_processor import VADProcessor
from pipecat.services.together.stt import TogetherSTTService

stt = TogetherSTTService(api_key=os.getenv("TOGETHER_API_KEY"))
vad_processor = VADProcessor(vad_analyzer=SileroVADAnalyzer())

pipeline = Pipeline([
    transport.input(),
    vad_processor,
    stt,
    # ... rest of pipeline
])
```

## Notes

* Together AI's STT service uses an OpenAI-compatible WebSocket protocol for real-time transcription.
* The service automatically handles reconnection on connection errors.
* Transcription is committed when `VADUserStoppedSpeakingFrame` is received.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
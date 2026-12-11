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

# Groq Text-to-Speech

> GroqTTSService delivers fast TTS from Groq's API with multiple voice options and WAV output decoded to PCM for voice agents.

## Overview

`GroqTTSService` provides fast text-to-speech synthesis using Groq's TTS API with multiple voice options.

> [card] [Groq TTS API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.groq.tts.html)
>
> Pipecat's API methods for Groq TTS integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-groq.py)
>
> Complete example with Groq STT and LLM

> [card] [Groq Documentation](https://console.groq.com/docs/api-reference#models)
>
> Official Groq API documentation and models

> [card] [Voice Options](https://console.groq.com/)
>
> Explore available voice models and features

## Installation

To use Groq services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[groq]"
```

## Prerequisites

### Groq Account Setup

Before using Groq TTS services, you need:

1. **Groq Account**: Sign up at [Groq Console](https://console.groq.com/login)
2. **API Key**: Generate an API key from your account dashboard
3. **Voice Selection**: Choose from available voice models

### Required Environment Variables

* `GROQ_API_KEY`: Your Groq API key for authentication

## Configuration

### GroqTTSService

**api\_key** `str` *required*

Groq API key for authentication.

**model\_name** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=GroqTTSService.Settings(model=...)` instead.

**voice\_id** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=GroqTTSService.Settings(voice=...)` instead.

**output\_format** `str` (default: wav)

Audio output format. Must be `"wav"`: the service decodes each response as
WAV, so any other format produces an `ErrorFrame` instead of audio.

**sample\_rate** `int | None` (default: None)

Audio sample rate in Hz. Not sent to Groq: audio frames carry the sample rate
of the WAV that Groq returns, so this value doesn't change the output audio.

**params** `InputParams` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=GroqTTSService.Settings(...)` instead.

**settings** `GroqTTSService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `GroqTTSService.Settings(...)`. These can be updated mid-conversation with `TTSUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"canopylabs/orpheus-v1-english"` | Model identifier. *(Inherited.)* |
| `voice` | `str` | `"autumn"` | Voice identifier. *(Inherited.)* |
| `language` | `Language \| str` | `"en"` | Language used to split text into sentences; not sent to Groq. *(Inherited.)* |
| `speed` | `float` | `1.0` | Speech rate control. |

## Usage

### Basic Setup

```python theme={null}
import os
from pipecat.services.groq.tts import GroqTTSService

tts = GroqTTSService(
    api_key=os.getenv("GROQ_API_KEY"),
    settings=GroqTTSService.Settings(
        voice="autumn",
    ),
)
```

### With Custom Settings

```python theme={null}
from pipecat.transcriptions.language import Language

tts = GroqTTSService(
    api_key=os.getenv("GROQ_API_KEY"),
    settings=GroqTTSService.Settings(
        model="canopylabs/orpheus-v1-english",
        voice="autumn",
        language=Language.EN,
    ),
)
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
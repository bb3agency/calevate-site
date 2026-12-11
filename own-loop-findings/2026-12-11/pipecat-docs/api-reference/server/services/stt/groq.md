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

# Groq Whisper Speech-to-Text

> GroqSTTService runs VAD-segmented STT on Groq's hosted Whisper API, pairing Whisper accuracy with ultra-fast inference.

## Overview

`GroqSTTService` provides high-accuracy speech recognition using Groq's hosted Whisper API with ultra-fast inference speeds. It uses Voice Activity Detection (VAD) to process speech segments efficiently for optimal performance and accuracy.

> [card] [Groq STT API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.groq.stt.html)
>
> Pipecat's API methods for Groq STT integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-groq.py)
>
> Complete example with Groq ecosystem integration

> [card] [Groq Documentation](https://console.groq.com/docs/api-reference#audio-transcription)
>
> Official Groq STT documentation and features

> [card] [Groq Console](https://console.groq.com/keys)
>
> Access API keys and Whisper models

## Installation

To use Groq services, install the required dependency:

```bash theme={null}
uv add "pipecat-ai[groq]"
```

## Prerequisites

### Groq Account Setup

Before using Groq STT services, you need:

1. **Groq Account**: Sign up at [Groq Console](https://console.groq.com/)
2. **API Key**: Generate an API key from your console dashboard
3. **Model Access**: Ensure access to Whisper transcription models

### Required Environment Variables

* `GROQ_API_KEY`: Your Groq API key for authentication

## Configuration

**model** `str` *deprecated* (default: whisper-large-v3-turbo)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=GroqSTTService.Settings(...)` instead.

**api\_key** `str` *required*

Groq API key. Raises `ValueError` when empty.

**base\_url** `str` (default: [https://api.groq.com/openai/v1](https://api.groq.com/openai/v1))

API base URL. Override for custom or proxied deployments.

**http\_client** `AsyncHTTPClient` (default: None)

Custom async HTTP client for API requests, e.g. one with a longer request
timeout. Prefer `openai.DefaultAsyncHttpxClient`, which keeps the SDK's
connection limits and redirect handling; a bare client uses its own defaults
instead. The SDK's HTTP client family follows the installed `openai` version,
so build any `Timeout` you pass it from that same family. Defaults to `None`,
which lets the SDK build its own client.

**language** `Language` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=GroqSTTService.Settings(...)` instead.

**prompt** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=GroqSTTService.Settings(...)` instead.

**temperature** `float` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=GroqSTTService.Settings(...)` instead.

**settings** `GroqSTTService.Settings` (default: None)

Runtime-configurable settings for the STT service. See [Settings](#settings)
below.

**ttfs\_p99\_latency** `float` (default: GROQ\_TTFS\_P99)

P99 latency from speech end to final transcript in seconds. Override for your
deployment.

**include\_prob\_metrics** `bool` (default: False)

When `True`, requests the `verbose_json` response format instead of `json`.
The response is returned in the `TranscriptionFrame`'s `result`.

**push\_empty\_transcripts** `bool` (default: False)

If true, allow empty `TranscriptionFrame` frames to be pushed downstream
instead of discarding them. This is intended for situations where VAD fires
even though the user did not speak. In these cases, it is useful to know that
nothing was transcribed so that the agent can resume speaking, instead of
waiting longer for a transcription.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `GroqSTTService.Settings(...)`. These can be updated mid-conversation with `STTUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"whisper-large-v3-turbo"` | Whisper model to use. *(Inherited from base STT settings.)* |
| `language` | `Language \| str` | `Language.EN` | Language of the audio input. *(Inherited from base STT settings.)* |
| `prompt` | `str` | `None` | Optional text to guide the model's style or continue a previous segment. |
| `temperature` | `float` | `None` | Sampling temperature between 0 and 1. |

## Usage

### Basic Setup

```python theme={null}
import os
from pipecat.services.groq.stt import GroqSTTService

stt = GroqSTTService(
    api_key=os.getenv("GROQ_API_KEY"),
)
```

### With Custom Model and Language

```python theme={null}
from pipecat.services.groq.stt import GroqSTTService
from pipecat.transcriptions.language import Language

stt = GroqSTTService(
    api_key=os.getenv("GROQ_API_KEY"),
    settings=GroqSTTService.Settings(
        model="whisper-large-v3-turbo",
        language=Language.ES,
    ),
)
```

### With Prompt and Temperature

```python theme={null}
from pipecat.services.groq.stt import GroqSTTService

stt = GroqSTTService(
    api_key=os.getenv("GROQ_API_KEY"),
    settings=GroqSTTService.Settings(
        prompt="This is a conversation about artificial intelligence and machine learning.",
        temperature=0.0,
    ),
)
```

## Notes

* **Segmented processing**: `GroqSTTService` inherits from `SegmentedSTTService` (via `BaseWhisperSTTService`), which buffers audio during speech (detected by VAD) and sends complete segments for transcription. This means it does not provide interim results -- only final transcriptions after each speech segment.
* **Whisper API compatible**: Groq uses the OpenAI-compatible Whisper API format. The service sends audio in WAV format and receives JSON transcription responses.
* **Ultra-fast inference**: Groq's LPU (Language Processing Unit) infrastructure provides significantly faster inference than CPU/GPU-based Whisper deployments, making it suitable for real-time applications despite the segmented processing approach.
* **Prompt guidance**: Use the `prompt` parameter to provide context that helps the model with domain-specific terminology or to maintain consistency across segments.
* **Multilingual support**: Whisper supports 99+ languages. The default is `Language.EN` (English). This service requires a language: with `language=None` in settings, every transcription fails with an `ErrorFrame`.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
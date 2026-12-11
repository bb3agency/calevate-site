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

# Mistral Speech-to-Text

> MistralSTTService streams real-time STT through Mistral's Voxtral Realtime API via the Mistral SDK's RealtimeConnection.

## Overview

`MistralSTTService` provides real-time speech recognition using Mistral's Voxtral Realtime API. It uses the Mistral SDK's `RealtimeConnection` to stream audio and receive transcription events over WebSocket.

Key features include:

* Streaming transcription with interim results
* Automatic language detection, with an optional language hint
* VAD-driven utterance lifecycle management
* Built-in metrics support

> [card] [Mistral STT API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.mistral.stt.html)
>
> Pipecat's API methods for Mistral STT

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-mistral.py)
>
> Complete example with Mistral STT and TTS

> [card] [Transcription Example](https://github.com/pipecat-ai/pipecat/blob/main/examples/transcription/transcription-mistral.py)
>
> Transcription-only example

> [card] [Mistral Documentation](https://docs.mistral.ai/)
>
> Official Mistral API documentation

## Installation

To use Mistral STT service, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[mistral]"
```

## Prerequisites

Before using `MistralSTTService`, you need:

1. **Mistral Account**: Sign up at [Mistral AI](https://mistral.ai/)
2. **API Key**: Generate an API key from your account dashboard
3. **Model Access**: Ensure you have access to the Voxtral Realtime API

### Required Environment Variables

* `MISTRAL_API_KEY`: Your Mistral API key for authentication

## Configuration

**api\_key** `str | None` (default: None)

Mistral API key for authentication. When `None`, the Mistral SDK reads
`MISTRAL_API_KEY` from the environment.

**base\_url** `str` (default: None)

Custom API endpoint URL. Leave empty for the default Mistral endpoint.

**sample\_rate** `int` (default: None)

Audio sample rate in Hz. When `None`, uses the pipeline's configured sample
rate.

**target\_streaming\_delay\_ms** `int` (default: None)

Streaming delay for accuracy/latency tradeoff. Higher values may improve
accuracy at the cost of latency.

**ttfs\_p99\_latency** `float | None` (default: MISTRAL\_TTFS\_P99)

P99 latency from speech end to final transcript in seconds. Override for your
deployment.

**settings** `MistralSTTService.Settings` (default: None)

Runtime-configurable settings for the STT service. See [Settings](#settings)
below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `MistralSTTService.Settings(...)`. These can be updated mid-conversation with `STTUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"voxtral-mini-transcribe-realtime-2602"` | Mistral STT model to use. *(Inherited from base STT settings.)* |
| `language` | `Language \| str` | `None` | Language hint for transcription, sent as the base ISO-639-1 code (e.g. `fr-FR` becomes `fr`). Requires a model that supports language hints (e.g. `voxtral-mini-transcribe-realtime-3`) and `mistralai>=3.7.0`. Ignored with a logged warning on `voxtral-mini-transcribe-realtime-2602` or on older SDK versions. *(Inherited from base STT settings.)* |

## Usage

### Basic Setup

```python theme={null}
import os
from pipecat.services.mistral.stt import MistralSTTService

stt = MistralSTTService(
    api_key=os.getenv("MISTRAL_API_KEY"),
)
```

### With Custom Settings

```python theme={null}
import os
from pipecat.services.mistral.stt import MistralSTTService

stt = MistralSTTService(
    api_key=os.getenv("MISTRAL_API_KEY"),
    target_streaming_delay_ms=1000,
    settings=MistralSTTService.Settings(
        model="voxtral-mini-transcribe-realtime-2602",
    ),
)
```

## Notes

* **SDK-managed WebSocket**: The service extends `STTService` directly (rather than `WebsocketSTTService`) because the Mistral SDK manages the WebSocket connection internally.
* **Language detection**: Each final `TranscriptionFrame` carries the language Mistral detects. Interim frames carry no language.
* **VAD integration**: The service works with VAD (Voice Activity Detection) to manage utterance lifecycle. When the user starts speaking, it begins accumulating interim transcripts. When the user stops, it flushes remaining audio for final transcription.

## Event Handlers

Supports the standard [service connection events](https://docs.pipecat.ai/api-reference/server/events/service-events.md):

| Event | Description |
| - | - |
| `on_connected` | Transcription session created |
| `on_disconnected` | Connection closed |
| `on_connection_error` | Transcription error occurred |

```python theme={null}
@stt.event_handler("on_connected")
async def on_connected(stt):
    print("Mistral STT connected")

@stt.event_handler("on_connection_error")
async def on_connection_error(stt, error_msg):
    print(f"Connection error: {error_msg}")
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
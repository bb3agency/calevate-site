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

# OpenAI Text-to-Speech

> OpenAIRealtimeTTSService and OpenAITTSService provide TTS through OpenAI's Realtime API and Speech API, with delivery instructions and speed.

## Overview

`OpenAIRealtimeTTSService` provides text-to-speech through OpenAI's Realtime API over a WebSocket connection. It reads each sentence aloud word for word and outputs 24kHz PCM audio, resampled to the pipeline's output rate.

`OpenAITTSService` provides text-to-speech through OpenAI's Speech API over HTTP streaming.

> [!WARNING]
>
> `OpenAITTSService` is deprecated. OpenAI shuts down the Speech API models
> (`gpt-4o-mini-tts`, `tts-1` and `tts-1-hd`) on January 6, 2027, after which it
> can no longer synthesize speech. Use `OpenAIRealtimeTTSService` instead.

> [card] [OpenAI TTS API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.openai.tts.html)
>
> Pipecat's API methods for OpenAI TTS integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-openai.py)
>
> Complete example with voice customization

> [card] [OpenAI Documentation](https://platform.openai.com/docs/api-reference/audio/createSpeech)
>
> Official OpenAI TTS API documentation

> [card] [Voice Samples](https://developers.openai.com/api/docs/guides/text-to-speech)
>
> Listen to available voice options

## Installation

To use OpenAI services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[openai]"
```

## Prerequisites

### OpenAI Account Setup

Before using OpenAI TTS services, you need:

1. **OpenAI Account**: Sign up at [OpenAI Platform](https://platform.openai.com/)
2. **API Key**: Generate an API key from your [API keys page](https://platform.openai.com/api-keys)
3. **Voice Selection**: Choose from available voice options (alloy, ash, ballad, cedar, coral, echo, fable, marin, nova, onyx, sage, shimmer, verse)

### Required Environment Variables

* `OPENAI_API_KEY`: Your OpenAI API key for authentication

## Configuration

### OpenAIRealtimeTTSService

**api\_key** `str` *required*

OpenAI API key for authentication.

**base\_url** `str` (default: wss\://api.openai.com/v1/realtime)

WebSocket base URL for the Realtime API.

**sample\_rate** `int` (default: None)

Output audio sample rate in Hz. If `None`, uses the pipeline's output sample
rate.

**settings** `OpenAIRealtimeTTSService.Settings` (default: None)

Runtime-configurable settings. See [Realtime Settings](#realtime-settings)
below.

### Realtime Settings

Runtime-configurable settings passed via the `settings` constructor argument using `OpenAIRealtimeTTSService.Settings(...)`. These can be updated mid-conversation with `TTSUpdateSettingsFrame`. Changing `model` reconnects. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"gpt-realtime-2.1-mini"` | Realtime model identifier. *(Inherited from base settings.)* |
| `voice` | `str` | `"marin"` | Voice identifier. *(Inherited from base settings.)* |
| `language` | `Language \| str` | `None` | Language used to split text into sentences; not sent to OpenAI. *(Inherited from base settings.)* |
| `instructions` | `str` | `None` | How to deliver the speech (tone, pace, accent, emotion). The service keeps the model reading the text word for word. |
| `speed` | `float` | `None` | Speech speed as a multiple of the voice's normal speed (0.25 to 1.5). `None` uses the normal speed. |
| `reasoning_effort` | `str` | `"minimal"` | Reasoning effort for reasoning-capable models (`gpt-realtime-2` and later). Not sent for other models. `None` uses the server's default. |

### OpenAITTSService

**api\_key** `str` (default: None)

OpenAI API key for authentication. If `None`, uses the `OPENAI_API_KEY`
environment variable.

**base\_url** `str` (default: None)

Custom base URL for OpenAI API. If `None`, uses the default OpenAI endpoint.

**http\_client** `AsyncHTTPClient` (default: None)

Custom async HTTP client for API requests, e.g. one with a longer request
timeout. Prefer `openai.DefaultAsyncHttpxClient`, which keeps the SDK's
connection limits and redirect handling; a bare client uses its own defaults
instead. The SDK's HTTP client family follows the installed `openai` version,
so build any `Timeout` you pass it from that same family. Defaults to `None`,
which lets the SDK build its own client.

**voice** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=OpenAITTSService.Settings(...)` instead.

**model** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=OpenAITTSService.Settings(...)` instead.

**sample\_rate** `int` (default: None)

Output audio sample rate in Hz. If `None`, uses the pipeline's output sample
rate. OpenAI TTS only produces 24kHz audio and the service doesn't resample
it, so any other rate logs a warning and the audio plays at the wrong speed.

**instructions** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=OpenAITTSService.Settings(instructions=...)` instead.

**speed** `float` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=OpenAITTSService.Settings(speed=...)` instead.

**params** `InputParams` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=OpenAITTSService.Settings(...)` instead.

**settings** `OpenAITTSService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `OpenAITTSService.Settings(...)`. These can be updated mid-conversation with `TTSUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"gpt-4o-mini-tts"` | TTS model identifier. *(Inherited from base settings.)* |
| `voice` | `str` | `"alloy"` | Voice identifier: one of the voices listed under Prerequisites. Any other value yields an `ErrorFrame` and no audio. *(Inherited from base settings.)* |
| `language` | `Language \| str` | `None` | Language used to split text into sentences; not sent to OpenAI. *(Inherited from base settings.)* |
| `instructions` | `str` | `None` | Instructions to guide voice synthesis behavior (e.g. affect, tone, pacing). |
| `speed` | `float` | `None` | Voice speed control (0.25 to 4.0). |

## Usage

### Basic Setup

```python theme={null}
import os

from pipecat.services.openai.tts import OpenAIRealtimeTTSService

tts = OpenAIRealtimeTTSService(
    api_key=os.getenv("OPENAI_API_KEY"),
    settings=OpenAIRealtimeTTSService.Settings(
        voice="nova",
    ),
)
```

### With Voice Customization

```python theme={null}
from pipecat.services.openai.tts import OpenAIRealtimeTTSService

tts = OpenAIRealtimeTTSService(
    api_key=os.getenv("OPENAI_API_KEY"),
    settings=OpenAIRealtimeTTSService.Settings(
        voice="coral",
        instructions="Speak in a warm, friendly tone with moderate pacing.",
        speed=1.1,
    ),
)
```

### Updating Settings at Runtime

Voice settings can be changed mid-conversation using `TTSUpdateSettingsFrame`:

```python theme={null}
from pipecat.frames.frames import TTSUpdateSettingsFrame
from pipecat.services.openai.tts import OpenAIRealtimeTTSSettings

await worker.queue_frame(
    TTSUpdateSettingsFrame(
        delta=OpenAIRealtimeTTSSettings(
            instructions="Now speak more formally.",
            speed=0.9,
        )
    )
)
```

## Notes

* **Sentence aggregation**: `OpenAIRealtimeTTSService` speaks each piece of text as its own response, so use `TextAggregationMode.SENTENCE`. Streaming tokens makes every token a separate utterance.
* **Model selection**: The `gpt-4o-mini-tts` model supports the `instructions` parameter for controlling voice affect and tone, which traditional TTS models do not support.
* **HTTP-based service**: `OpenAITTSService` uses HTTP streaming, so it does not have WebSocket connection events.

## Event Handlers

`OpenAIRealtimeTTSService` supports the standard TTS connection events:

| Event | Description |
| - | - |
| `on_connected` | Connected to the Realtime API |
| `on_disconnected` | Disconnected from the Realtime API |
| `on_connection_error` | Connection to the Realtime API failed |

```python theme={null}
@tts.event_handler("on_connected")
async def on_connected(tts):
    print("Connected to OpenAI Realtime")
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
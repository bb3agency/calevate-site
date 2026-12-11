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

# Neuphonic Text-to-Speech

> TTS with NeuphonicTTSService (real-time WebSocket streaming with interruptions) and NeuphonicHttpTTSService for HTTP synthesis.

## Overview

Neuphonic provides high-quality text-to-speech synthesis with two service implementations: `NeuphonicTTSService` (WebSocket-based) with real-time streaming and interruption support, and `NeuphonicHttpTTSService` (HTTP-based) with server-sent events. `NeuphonicTTSService` is recommended for interactive applications requiring low latency.

> [card] [Neuphonic TTS API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.neuphonic.tts.html)
>
> Pipecat's API methods for Neuphonic TTS integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-neuphonic.py)
>
> Complete example with WebSocket streaming

> [card] [Neuphonic Documentation](https://docs.neuphonic.com/how-to-use-agents/)
>
> Official Neuphonic TTS API documentation

> [card] [Voice Library](https://docs.neuphonic.com/)
>
> Browse available voices and features

## Installation

To use Neuphonic services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[neuphonic]"
```

## Prerequisites

### Neuphonic Account Setup

Before using Neuphonic TTS services, you need:

1. **Neuphonic Account**: Sign up at [Neuphonic](https://docs.neuphonic.com/)
2. **API Key**: Generate an API key from your account dashboard
3. **Voice Selection**: Choose from available voice models

### Required Environment Variables

* `NEUPHONIC_API_KEY`: Your Neuphonic API key for authentication

## Configuration

### NeuphonicTTSService

**api\_key** `str` *required*

Neuphonic API key for authentication.

**voice\_id** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=NeuphonicTTSService.Settings(...)` instead.

**url** `str` (default: wss\://api.neuphonic.com)

WebSocket URL for the Neuphonic API.

**sample\_rate** `int` (default: 22050)

Output audio sample rate in Hz.

**encoding** `str` (default: pcm\_linear)

Audio encoding format.

**text\_aggregation\_mode** `TextAggregationMode` (default: None)

Controls how incoming text is aggregated before synthesis. `SENTENCE` (used
when `None`) buffers text until sentence boundaries, producing more natural
speech. `TOKEN` streams tokens directly for lower latency. Import from
`pipecat.services.tts_service`.

**aggregate\_sentences** `bool` *deprecated* (default: None)

*Deprecated since 0.0.104, removed in 2.0.0.* Use `text_aggregation_mode`
instead.

**params** `InputParams` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=NeuphonicTTSService.Settings(...)` instead.

**settings** `NeuphonicTTSService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

### NeuphonicHttpTTSService

The HTTP service uses SSE (server-sent events) for streaming audio.

**api\_key** `str` *required*

Neuphonic API key for authentication.

**voice\_id** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=NeuphonicHttpTTSService.Settings(...)` instead.

**aiohttp\_session** `aiohttp.ClientSession` *required*

An aiohttp session for HTTP requests.

**url** `str` (default: [https://api.neuphonic.com](https://api.neuphonic.com))

Base URL for the Neuphonic HTTP API.

**sample\_rate** `int` (default: 22050)

Output audio sample rate in Hz.

**encoding** `str | None` (default: pcm\_linear)

Audio encoding format.

**params** `InputParams` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=NeuphonicHttpTTSService.Settings(...)` instead.

**settings** `NeuphonicHttpTTSService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `NeuphonicTTSService.Settings(...)`. These can be updated mid-conversation with `TTSUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `None` | Not sent by this service; reported only as the model name in metrics and traces. *(Inherited.)* |
| `voice` | `str` | `None` | Voice identifier. *(Inherited.)* |
| `language` | `Language \| str` | `Language.EN` | Language for synthesis. *(Inherited.)* |
| `speed` | `float` | `1.0` | Speech rate control. |
| `temperature` | `float \| None` | `None` | Randomness in synthesis (0.0–1.0). Left to Neuphonic's default when unset. |
| `ipa_key` | `str \| None` | `None` | Regional variant (`es-castilian` or `pt-br`) whose sounds `<phoneme:...>` tags in the text are read with. Left to Neuphonic's default when unset. |

## Usage

### Basic Setup (WebSocket)

```python theme={null}
import os

from pipecat.services.neuphonic.tts import NeuphonicTTSService

tts = NeuphonicTTSService(
    api_key=os.getenv("NEUPHONIC_API_KEY"),
    settings=NeuphonicTTSService.Settings(
        voice="your-voice-id",
    ),
)
```

### With Customization (WebSocket)

```python theme={null}
from pipecat.services.neuphonic.tts import NeuphonicTTSService
from pipecat.transcriptions.language import Language

tts = NeuphonicTTSService(
    api_key=os.getenv("NEUPHONIC_API_KEY"),
    sample_rate=22050,
    settings=NeuphonicTTSService.Settings(
        voice="your-voice-id",
        language=Language.FR,
        speed=1.2,
    ),
)
```

### HTTP Service

```python theme={null}
import aiohttp
from pipecat.services.neuphonic.tts import NeuphonicHttpTTSService

async with aiohttp.ClientSession() as session:
    tts = NeuphonicHttpTTSService(
        api_key=os.getenv("NEUPHONIC_API_KEY"),
        settings=NeuphonicHttpTTSService.Settings(
            voice="your-voice-id",
        ),
        aiohttp_session=session,
    )
```

## Notes

* **WebSocket vs HTTP**: The WebSocket service (`NeuphonicTTSService`) supports interruption handling and keepalive connections, making it better for interactive conversations. The HTTP service (`NeuphonicHttpTTSService`) uses server-sent events and is simpler to integrate.
* **Keepalive**: The WebSocket service automatically sends keepalive messages every 10 seconds to maintain the connection.
* **Settings updates reconnect**: `NeuphonicTTSService` disconnects and reconnects its WebSocket whenever a setting changes.
* **Default sample rate**: Both services default to 22050 Hz, which differs from most other TTS services.

## Event Handlers

Neuphonic WebSocket TTS supports the standard [service connection events](https://docs.pipecat.ai/api-reference/server/events/service-events.md):

| Event | Description |
| - | - |
| `on_connected` | Connected to Neuphonic WebSocket |
| `on_disconnected` | Disconnected from Neuphonic WebSocket |
| `on_connection_error` | WebSocket connection error occurred |

```python theme={null}
@tts.event_handler("on_connected")
async def on_connected(service):
    print("Connected to Neuphonic")
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
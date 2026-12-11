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

# AsyncAI Text-to-Speech

> TTS with AsyncAITTSService for real-time WebSocket streaming with interruption support, and AsyncAIHttpTTSService for HTTP synthesis.

## Overview

Async provides high-quality text-to-speech synthesis with two service implementations: `AsyncAITTSService` (WebSocket-based) for real-time streaming with interruption support, and `AsyncAIHttpTTSService` (HTTP-based) for simpler synthesis. `AsyncAITTSService` is recommended for interactive applications requiring low latency.

> [card] [AsyncAI TTS API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.asyncai.tts.html)
>
> Pipecat's API methods for AsyncAI TTS integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-asyncai.py)
>
> Complete example with WebSocket streaming

> [card] [Async Documentation](https://docs.async.ai/)
>
> Official Async API documentation

> [card] [Voice Models](https://async.ai/)
>
> Explore available voice models and features

## Installation

To use Async services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[asyncai]"
```

## Prerequisites

### Async Account Setup

Before using Async TTS services, you need:

1. **Async Account**: Sign up at [Async](https://async.ai)
2. **API Key**: Generate an API key from your account dashboard
3. **Voice Selection**: Choose from available voice models

### Required Environment Variables

* `ASYNCAI_API_KEY`: Your Async API key for authentication

## Configuration

### AsyncAITTSService

**api\_key** `str` *required*

Async API key.

**voice\_id** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=AsyncAITTSService.Settings(voice=...)` instead.

**model** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=AsyncAITTSService.Settings(model=...)` instead.

**version** `str` (default: v1)

Async API version.

**url** `str` (default: wss\://api.async.com/text\_to\_speech/websocket/ws)

WebSocket endpoint URL.

**sample\_rate** `int` (default: None)

Output audio sample rate in Hz. When `None`, uses the pipeline's configured
sample rate.

**encoding** `str` (default: pcm\_s16le)

Audio encoding requested from Async. The service pushes the returned bytes as
16-bit mono PCM, so keep the default.

**container** `str` (default: raw)

Audio container format. The service doesn't strip container headers, so keep
the default.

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
`settings=AsyncAITTSService.Settings(...)` instead.

**settings** `AsyncAITTSService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

### AsyncAIHttpTTSService

The HTTP service waits for each request's complete audio before pushing it, so the first audio arrives later than with `AsyncAITTSService`. It accepts similar parameters to the WebSocket service, with these differences:

**aiohttp\_session** `aiohttp.ClientSession` *required*

An aiohttp session for HTTP requests. You must create and manage this
yourself.

**url** `str` (default: [https://api.async.com](https://api.async.com))

HTTP API base URL (instead of WebSocket URL).

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `AsyncAITTSService.Settings(...)`. These can be updated mid-conversation with `TTSUpdateSettingsFrame`. On `AsyncAITTSService`, a change reconnects the WebSocket, so audio not yet received for the current response is dropped. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"async_flash_v1.5"` | Model identifier. *(Inherited.)* |
| `voice` | `str` | `None` | Voice UUID. There is no default, so set one. *(Inherited.)* |
| `language` | `Language \| str` | `None` | Language for synthesis. *(Inherited.)* |

## Usage

### Basic Setup

```python theme={null}
import os

from pipecat.services.asyncai.tts import AsyncAITTSService

tts = AsyncAITTSService(
    api_key=os.getenv("ASYNCAI_API_KEY"),
    settings=AsyncAITTSService.Settings(
        voice="your-voice-uuid",
    ),
)
```

### With Language Customization

```python theme={null}
from pipecat.transcriptions.language import Language

tts = AsyncAITTSService(
    api_key=os.getenv("ASYNCAI_API_KEY"),
    settings=AsyncAITTSService.Settings(
        voice="your-voice-uuid",
        model="async_flash_v1.5",
        language=Language.ES,
    ),
)
```

### HTTP Service

```python theme={null}
import aiohttp
from pipecat.services.asyncai.tts import AsyncAIHttpTTSService

async with aiohttp.ClientSession() as session:
    tts = AsyncAIHttpTTSService(
        api_key=os.getenv("ASYNCAI_API_KEY"),
        settings=AsyncAIHttpTTSService.Settings(
            voice="your-voice-uuid",
        ),
        aiohttp_session=session,
    )
```

## Event Handlers

`AsyncAITTSService` supports the standard [service connection events](https://docs.pipecat.ai/api-reference/server/events/service-events.md):

| Event | Description |
| - | - |
| `on_connected` | Connected to Async WebSocket |
| `on_disconnected` | Disconnected from Async WebSocket |
| `on_connection_error` | WebSocket connection error occurred |

```python theme={null}
@tts.event_handler("on_connected")
async def on_connected(service):
    print("Connected to Async")
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
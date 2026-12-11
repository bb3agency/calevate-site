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

# Bland Text-to-Speech

> Realtime TTS with BlandTTSService (WebSocket streaming) and BlandHttpTTSService for complete-text synthesis.

## Overview

Bland provides two TTS service implementations:

* `BlandTTSService` for real-time synthesis using Bland's WebSocket API at `/v2/tts/ws`. Streams LLM tokens as they arrive and keeps its connection open across turns, with support for interruptions via Bland's `cancel` message.
* `BlandHttpTTSService` for complete-text synthesis using Bland's HTTP API at `/v2/tts`. Takes the complete text in one request. Voice agents should prefer `BlandTTSService` for streaming.

> [card] [Bland TTS API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.bland.tts.html)
>
> Pipecat's API methods for Bland TTS integration

> [card] [WebSocket Example](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-bland.py)
>
> Complete streaming example with token-level streaming

> [card] [HTTP Example](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-bland-http.py)
>
> Complete HTTP example with batch synthesis

> [card] [Bland Documentation](https://docs.bland.ai/api-v2/post/tts-ws)
>
> Official Bland TTS API documentation

## Installation

To use Bland TTS services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[bland]"
```

## Prerequisites

### Bland Account Setup

Before using Bland TTS services, you need:

1. **Bland Account**: Sign up at [Bland AI](https://www.bland.ai/)
2. **API Key**: Generate an API key from your account dashboard
3. **Voice Selection**: Choose voice IDs from available Bland voices

### Required Environment Variables

* `BLAND_API_KEY`: Your Bland API key for authentication

## Configuration

### BlandTTSService

**api\_key** `str` *required*

Bland API key for authentication. Raises `ValueError` when empty.

**url** `str` (default: wss\://api.bland.ai/v2/tts/ws)

WebSocket URL for the Bland realtime TTS API.

**sample\_rate** `int` (default: None)

Output sample rate in Hz. When `None`, uses the pipeline default. A rate Bland
does not render (8000, 16000, 24000, 44100, 48000) is replaced with 48000 and
the audio is resampled to this rate.

**text\_aggregation\_mode** `TextAggregationMode` (default: TextAggregationMode.TOKEN)

How to aggregate incoming text before sending. Defaults to `TOKEN`, streaming
LLM tokens straight to Bland for the lowest latency. Pass
`TextAggregationMode.SENTENCE` to aggregate text into sentences before
synthesis.

**settings** `BlandTTSService.Settings` (default: None)

Runtime-configurable settings. See [BlandTTSService
Settings](#blandttsservice-settings) below.

#### BlandTTSService Settings

Runtime-configurable settings passed via the `settings` constructor argument using `BlandTTSService.Settings(...)`. These can be updated mid-conversation with `TTSUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `voice` | `str` | `29158307-9893-4149-8a75-bc9ce313d64e` | Voice identifier. |
| `expressiveness` | `float \| None` | `None` | 0.0-1.0. Higher values produce more varied intonation. `None` leaves Bland at its default. |
| `stability` | `float \| None` | `None` | 0.0-1.0. Higher values produce more consistent delivery. `None` leaves Bland at its default. |
| `auto_formatting` | `bool \| None` | `None` | Rewrite phone numbers and SSNs (spelled out, bare digits, or dashed) into digit groups the voice reads digit by digit. |
| `model` | `str` | `None` | Not sent by this service; reported only as the model name in metrics and traces. *(Inherited.)* |
| `language` | `Language \| str` | `None` | Language used to split text into sentences in `SENTENCE` mode; not sent to Bland. *(Inherited.)* |

> [!NOTE]
>
> The voice sets the model; `expressiveness` and `stability` are calibrated for
> `BTTS_V3`.

### BlandHttpTTSService

**api\_key** `str` *required*

Bland API key for authentication. Raises `ValueError` when empty.

**base\_url** `str` (default: [https://api.bland.ai/v2](https://api.bland.ai/v2))

Base URL for the Bland API.

**sample\_rate** `int` (default: None)

Output sample rate in Hz. When `None`, uses the pipeline default.

**aiohttp\_session** `aiohttp.ClientSession` (default: None)

Optional shared aiohttp session. When omitted, the service creates and owns
one.

**settings** `BlandHttpTTSService.Settings` (default: None)

Runtime-configurable settings. See [BlandHttpTTSService
Settings](#blandhttpttsservice-settings) below.

#### BlandHttpTTSService Settings

Runtime-configurable settings passed via the `settings` constructor argument using `BlandHttpTTSService.Settings(...)`. These can be updated mid-conversation with `TTSUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `voice` | `str` | `29158307-9893-4149-8a75-bc9ce313d64e` | Voice identifier. |
| `expressiveness` | `float \| None` | `None` | 0.0-1.0. Higher values produce more varied intonation. |
| `stability` | `float \| None` | `None` | 0.0-1.0. Higher values produce more consistent delivery. |
| `auto_formatting` | `bool \| None` | `None` | Rewrite phone numbers and SSNs (spelled out, bare digits, or dashed) into digit groups the voice reads digit by digit. |
| `model` | `str` | `None` | Not sent by this service; reported only as the model name in metrics and traces. *(Inherited.)* |
| `language` | `Language \| str` | `None` | Language used to split text into sentences; not sent to Bland. *(Inherited.)* |

## Usage

### WebSocket Service

```python theme={null}
import os

from pipecat.services.bland.tts import BlandTTSService

tts = BlandTTSService(
    api_key=os.getenv("BLAND_API_KEY"),
    settings=BlandTTSService.Settings(
        voice="29158307-9893-4149-8a75-bc9ce313d64e"
    ),
)
```

To aggregate text into sentences before synthesis instead of streaming tokens:

```python theme={null}
from pipecat.services.tts_service import TextAggregationMode

tts = BlandTTSService(
    api_key=os.getenv("BLAND_API_KEY"),
    text_aggregation_mode=TextAggregationMode.SENTENCE,
    settings=BlandTTSService.Settings(
        voice="29158307-9893-4149-8a75-bc9ce313d64e"
    ),
)
```

To have phone numbers and SSNs read back digit by digit:

```python theme={null}
tts = BlandTTSService(
    api_key=os.getenv("BLAND_API_KEY"),
    settings=BlandTTSService.Settings(
        voice="29158307-9893-4149-8a75-bc9ce313d64e",
        auto_formatting=True,
    ),
)
```

With `auto_formatting` on, Bland rewrites `7327412065`, `732-741-2065` or "seven three two seven four one two zero six five" to `7 3 2... 7 4 1... 2 0 6 5` before synthesis, and only bills the digits.

### HTTP Service

```python theme={null}
import aiohttp
from pipecat.services.bland.tts import BlandHttpTTSService

async with aiohttp.ClientSession() as session:
    tts = BlandHttpTTSService(
        api_key=os.getenv("BLAND_API_KEY"),
        settings=BlandHttpTTSService.Settings(
            voice="29158307-9893-4149-8a75-bc9ce313d64e"
        ),
        aiohttp_session=session,
    )
```

## Notes

* **Choosing a service**: `BlandTTSService` keeps one WebSocket connection open across turns and streams LLM tokens as they arrive, making it suitable for interactive voice agents. Bland closes a session after 60 seconds without a message, and the service reconnects on the next turn. `BlandHttpTTSService` processes each request as a complete batch.
* **Token Streaming**: By default (`TextAggregationMode.TOKEN`), LLM tokens are sent to Bland immediately. Bland buffers them server-side and chooses its own synthesis boundaries, so no sentence tokenizer or character threshold is needed.
* **Interruption Handling**: Interruptions send Bland's `cancel` message without closing the connection, so barge-in preserves the session.
* **Sample Rate**: Bland renders 8000, 16000, 24000, 44100, and 48000 Hz directly. A pipeline running at any other rate is served at 48000 Hz, and both `BlandTTSService` and `BlandHttpTTSService` resample the audio to the pipeline rate.
* **Settings updates reconnect**: On `BlandTTSService`, changing `voice`, `expressiveness`, `stability`, or `auto_formatting` closes the session and opens a new one.

## Event Handlers

`BlandTTSService` supports the standard [service connection events](https://docs.pipecat.ai/api-reference/server/events/service-events.md):

| Event | Description |
| - | - |
| `on_connected` | Connected to Bland WebSocket |
| `on_disconnected` | Disconnected from Bland |
| `on_connection_error` | Connection error occurred |

```python theme={null}
@tts.event_handler("on_connected")
async def on_connected(service):
    print("Connected to Bland")
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
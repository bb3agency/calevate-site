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

# Smallest AI Text-to-Speech

> SmallestTTSService streams real-time TTS through Smallest AI's Waves WebSocket API with configurable voice parameters.

## Overview

Smallest AI provides real-time text-to-speech synthesis through a WebSocket-based integration with their Waves API. The service supports configurable voice parameters, multiple languages, and handles interruptions by reconnecting the WebSocket.

> [card] [Smallest AI TTS API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.smallest.tts.html)
>
> Complete API reference for all parameters and methods

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-smallest.py)
>
> Complete example with WebSocket streaming

## Installation

```bash theme={null}
uv add "pipecat-ai[smallest]"
```

## Prerequisites

1. **Smallest AI Account**: Sign up at [Smallest AI](https://www.smallest.ai/)
2. **API Key**: Generate an API key from your account dashboard

Set the following environment variable:

```bash theme={null}
export SMALLEST_API_KEY=your_api_key
```

## Configuration

**api\_key** `str` *required*

Smallest AI API key for authentication.

**base\_url** `str` (default: wss\://api.smallest.ai)

Base WebSocket URL for the Smallest API. Override for custom or proxied
deployments.

**sample\_rate** `int` (default: None)

Output audio sample rate in Hz. When `None`, uses the pipeline's configured
sample rate.

**output\_format** `str` (default: pcm)

Audio format returned by the API. One of `pcm`, `mp3`, `wav`, `ulaw`, `alaw`.
The service pushes the received audio downstream as raw PCM without decoding
it, so formats other than `pcm` don't play correctly. Fixed at init time.

**word\_timestamps** `bool` (default: True)

Whether to request per-word timing events. When `True`, the server interleaves
word timestamp messages and the service emits aligned per-word `TTSTextFrame`s
for downstream consumers (captions, lip-sync, RTVI). Supported on base-queue
English and Hindi voices (`meher`, `devansh`, `kartik`, `maithili`, `liam`,
`avery`); other voices silently emit no word events, so leaving this on is
safe regardless of voice. Fixed at init time.

**max\_buffer\_delay\_ms** `int` (default: None)

Upper bound, in milliseconds (0-5000), on how long the server buffers a
continuation fragment before speaking it. If `None`, the server's default
(3000ms) applies.

**settings** `SmallestTTSService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `SmallestTTSService.Settings(...)`. These can be updated mid-conversation with `TTSUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `lightning_v3.1_pro` | Model identifier: `lightning_v3.1` or `lightning_v3.1_pro`. |
| `voice` | `str` | `meher` | Voice identifier. The default depends on the `model` given at construction: `meher` for `lightning_v3.1_pro`, `sophia` for `lightning_v3.1`. |
| `language` | `Language \| str` | `Language.EN` | Language code for synthesis. |
| `speed` | `float` | `None` | Speech speed multiplier (0.5–2.0). When `None`, uses API defaults. |
| `math_notation` | `bool` | `None` | Read digit-flanked math operators as words (`2 + 2` as "two plus two") instead of leaving them to the default number reader. When `None`, the API default (off) applies. |
| `content_filter` | `str` | `None` | Check text against Smallest's profanity word list before synthesis. `"reject"` fails the request with a `CONTENT_FILTER_BLOCKED` error and synthesizes nothing; `"flag"` synthesizes normally and records the match; `"redact"` drops the matched term and speaks the rest, failing like `"reject"` when nothing is left to speak. When `None`, the API default (off) applies. |
| `date_format` | `str` | `None` | Order to read all-numeric dates in, independent of the voice: `"EU"` reads `05/03/2024` day-first, `"US"` month-first. When `None`, the API default (`"US"`) applies. |
| `number_pronunciation_language` | `Language \| str` | `None` | Language used to read numerals, currency, times, and dates, independent of the synthesis `language`. When `None`, they are read in the synthesis language. |
| `complete_backoff_ms` | `float` | `None` | How long, in milliseconds (0–10000), the server waits after the last audio chunk before sending the `complete` status that ends the generation and the service's TTS metrics. When `None`, the API default (4000 ms) applies. |

## Usage

### Basic Setup

```python theme={null}
import os

from pipecat.services.smallest.tts import SmallestTTSService

tts = SmallestTTSService(
    api_key=os.getenv("SMALLEST_API_KEY"),
    settings=SmallestTTSService.Settings(
        voice="meher",
    ),
)
```

### With Voice Customization

```python theme={null}
from pipecat.transcriptions.language import Language

tts = SmallestTTSService(
    api_key=os.getenv("SMALLEST_API_KEY"),
    settings=SmallestTTSService.Settings(
        model="lightning_v3.1",
        voice="sophia",
        language=Language.ES,
        speed=1.2,
    ),
)
```

### Updating Settings at Runtime

Voice settings can be changed mid-conversation using `TTSUpdateSettingsFrame`:

```python theme={null}
from pipecat.frames.frames import TTSUpdateSettingsFrame
from pipecat.services.smallest.tts import SmallestTTSSettings

await worker.queue_frame(
    TTSUpdateSettingsFrame(
        delta=SmallestTTSSettings(
            voice="new_voice",
            speed=1.1,
        )
    )
)
```

## Notes

* **Continuation contexts**: Text fragments within the same LLM turn share a continuation context: they're sent with the turn's `context_id` and `continue: true` so the server joins them into one continuous generation instead of resetting prosody on each fragment. The context is automatically closed with `continue: false` once the turn ends.
* **WebSocket streaming**: The service uses WebSocket connections for real-time streaming. The connection is automatically managed and will reconnect if interrupted.
* **Keepalive**: The service sends periodic keepalive messages (every 30 seconds) to prevent idle timeouts on the WebSocket connection.
* **Word timestamps**: When enabled (the default), word-level timing events are emitted as per-word `TTSTextFrame`s aligned to audio playback. Multiple TTS requests within a turn are automatically offset onto a continuous timeline. Supported on specific voices (`meher`, `devansh`, `kartik`, `maithili`, `liam`, `avery`); other voices produce no word events but function normally.
* **Language support**: See Smallest AI's [voices and supported languages](https://docs.smallest.ai/models/documentation/text-to-speech-lightning/voices-languages).

## Event Handlers

Smallest AI TTS supports the standard [service connection events](https://docs.pipecat.ai/api-reference/server/events/service-events.md):

| Event | Description |
| - | - |
| `on_connected` | Connected to Smallest AI WebSocket |
| `on_disconnected` | Disconnected from Smallest WebSocket |
| `on_connection_error` | WebSocket connection error occurred |

```python theme={null}
@tts.event_handler("on_connected")
async def on_connected(service):
    print("Connected to Smallest AI")
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
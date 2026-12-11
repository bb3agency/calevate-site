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

# Cartesia Text-to-Speech

> Low-latency TTS with CartesiaTTSService (WebSocket streaming, word timestamps) and CartesiaHttpTTSService for batch synthesis.

## Overview

Cartesia provides high-quality text-to-speech synthesis with two service implementations: `CartesiaTTSService` (WebSocket-based) for real-time streaming with word timestamps, and `CartesiaHttpTTSService` (HTTP-based) for simpler batch synthesis. `CartesiaTTSService` is recommended for interactive applications requiring low latency and interruption handling.

> [card] [Cartesia TTS API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.cartesia.tts.html)
>
> Pipecat's API methods for Cartesia TTS integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-cartesia.py)
>
> Complete example with interruption handling

> [card] [Cartesia Documentation](https://docs.cartesia.ai/get-started/overview)
>
> Official Cartesia API documentation and features

> [card] [Voice Library](https://play.cartesia.ai/)
>
> Browse and test available voices

## Installation

To use Cartesia services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[cartesia]"
```

## Prerequisites

### Cartesia Account Setup

Before using Cartesia TTS services, you need:

1. **Cartesia Account**: Sign up at [Cartesia](https://play.cartesia.ai/sign-up)
2. **API Key**: Generate an API key from your account dashboard
3. **Voice Selection**: Choose voice IDs from the [voice library](https://play.cartesia.ai/)

### Required Environment Variables

* `CARTESIA_API_KEY`: Your Cartesia API key for authentication

## Configuration

### CartesiaTTSService

**api\_key** `str` *required*

Cartesia API key for authentication.

**voice\_id** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=CartesiaTTSService.Settings(voice=...)` instead.

**model** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=CartesiaTTSService.Settings(model=...)` instead.

**cartesia\_version** `str` *deprecated* (default: None)

*Deprecated since 1.8.0, removed in 2.0.0.* No replacement: the service sends
the API version it is written against, and a value passed here overrides it,
which can break request and response handling.

**url** `str` (default: wss\://api.cartesia.ai/tts/websocket)

WebSocket endpoint URL.

**sample\_rate** `int` (default: None)

Output audio sample rate in Hz. When `None`, uses the pipeline's configured
sample rate.

**encoding** `str` (default: pcm\_s16le)

Audio encoding format. Keep `pcm_s16le`: the service passes the audio through
unconverted, and the pipeline expects 16-bit PCM.

**container** `str` (default: raw)

Audio container format. Keep `raw`, for the same reason.

**max\_buffer\_delay\_ms** `int` (default: None)

Server-side buffering window (in milliseconds) before generation starts. `0`
disables server buffering (custom buffering); values in (0, 5000] enable
managed buffering. When `None`, automatically derived from
`text_aggregation_mode`: `0` for `SENTENCE` mode (avoids stacking client and
server buffering), unset for `TOKEN` mode (uses Cartesia's 3000ms default).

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
`settings=CartesiaTTSService.Settings(...)` instead.

**extra\_headers** `dict[str, str] | None` (default: None)

Additional headers to send on the WebSocket handshake, for a deployment that
supplies its own authentication or routing headers.

**settings** `CartesiaTTSService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

### CartesiaHttpTTSService

The HTTP service accepts the WebSocket service's parameters except `url` and `max_buffer_delay_ms`, with these differences:

**base\_url** `str` (default: [https://api.cartesia.ai](https://api.cartesia.ai))

HTTP API base URL (instead of `url` for WebSocket).

**cartesia\_version** `str` *deprecated* (default: None)

*Deprecated since 1.8.0, removed in 2.0.0.* No replacement: the service sends
the API version it is written against, and a value passed here overrides it,
which can break request and response handling.

**aiohttp\_session** `aiohttp.ClientSession` (default: None)

Optional aiohttp ClientSession for HTTP requests. If not provided, a session
will be created and managed internally.

**extra\_headers** `dict[str, str] | None` (default: None)

Additional headers to send with each synthesis request.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `CartesiaTTSService.Settings(...)`. These can be updated mid-conversation with `TTSUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"sonic-3.6"` | TTS model identifier. *(Inherited from base settings.)* |
| `voice` | `str` | `None` | Voice identifier. There is no default voice, so set one. *(Inherited from base settings.)* |
| `language` | `Language \| str` | `Language.EN` | Language for synthesis. *(Inherited from base settings.)* |
| `accent` | `str` | `None` | Accent a multilingual voice speaks the language with (e.g., `"british"`). Must be one the voice supports; when `None`, Cartesia picks the closest supported accent. |
| `generation_config` | `GenerationConfig` | `None` | Generation configuration for Cartesia models. See below. |
| `normalization` | `str` | `None` | How Cartesia reads numbers, dates, and phone numbers: `"auto"` follows the request's language, a language or locale code such as `"en-GB"` reads them in that convention, and `"off"` skips normalization, for text already spelled out. When `None`, Cartesia's default (`"auto"`) applies. |
| `pronunciation_dict_id` | `str` | `None` | ID of the pronunciation dictionary for custom pronunciations. If this doesn't give the results you want, try `replace_text` rules through the `text_transforms` parameter, which Pipecat applies before the text reaches the provider. |

#### GenerationConfig

Configuration for Cartesia generation parameters. Applicable to sonic-3 series models:

| Parameter | Type | Default | Description |
| - | - | - | - |
| `volume` | `float` | `None` | Volume multiplier. Valid range: \[0.5, 2.0]. |
| `speed` | `float` | `None` | Speed multiplier. Valid range: \[0.6, 1.5]. |
| `emotion` | `str` | `None` | Emotion string to guide tone (e.g., `"neutral"`, `"angry"`, `"excited"`). Over 60 emotions supported. |

## Usage

### Basic Setup

```python theme={null}
import os

from pipecat.services.cartesia.tts import CartesiaTTSService

tts = CartesiaTTSService(
    api_key=os.getenv("CARTESIA_API_KEY"),
    settings=CartesiaTTSService.Settings(
        voice="your-voice-id",
    ),
)
```

### With Generation Config

```python theme={null}
from pipecat.services.cartesia.tts import GenerationConfig

tts = CartesiaTTSService(
    api_key=os.getenv("CARTESIA_API_KEY"),
    settings=CartesiaTTSService.Settings(
        voice="your-voice-id",
        model="sonic-3",
        generation_config=GenerationConfig(
            speed=1.1,
            emotion="excited",
        ),
    ),
)
```

### HTTP Service

```python theme={null}
from pipecat.services.cartesia.tts import CartesiaHttpTTSService

tts = CartesiaHttpTTSService(
    api_key=os.getenv("CARTESIA_API_KEY"),
    settings=CartesiaHttpTTSService.Settings(
        voice="your-voice-id",
    ),
)
```

## Customizing Speech

> [!NOTE]
>
> These helper methods use SSML tags and generation config parameters introduced
> for `sonic-3`. `sonic-3.5` has significantly improved natural expressiveness,
> so most users will get better results by relying on the model and the context
> of their input text rather than manually tuning emotion, speed, or volume.
> These controls remain available on the API, but effectiveness may vary on
> `sonic-3.5`.

`CartesiaTTSService` provides a set of helper methods for implementing Cartesia-specific customizations, meant to be used as part of text transformers. These include methods for spelling out text, adding emotion and pauses, and adjusting speech rate and volume. See the [Text Transformers for TTS](https://docs.pipecat.ai/pipecat/learn/text-to-speech.md#text-transforms) section in the Text-to-Speech guide for usage examples.

### SPELL(text: str) -> str:

A convenience method to wrap text in [Cartesia's spell tag](https://docs.cartesia.ai/build-with-cartesia/sonic-3/ssml-tags#spelling-out-numbers-and-letters) for spelling out text character by character.

```python theme={null}
# Text transformers for TTS
# This will insert Cartesia's spell tags around the provided text.
async def spell_out_text(text: str, type: str) -> str:
    return CartesiaTTSService.SPELL(text)

tts = CartesiaTTSService(
    api_key=os.getenv("CARTESIA_API_KEY"),
    text_transforms=[
        ("phone_number", spell_out_text),
    ],
)
```

### EMOTION\_TAG(emotion: CartesiaEmotion) -> str:

A convenience method to create an [emotion tag](https://docs.cartesia.ai/build-with-cartesia/sonic-3/volume-speed-emotion#emotion-controls-beta) for expressing emotions in speech.

```python theme={null}
from pipecat.services.cartesia.tts import CartesiaEmotion

# Text transformers for TTS
# This will insert Cartesia's sarcastic emotion tag in front of any sentence that is just "whatever".
async def maybe_insert_sarcasm(text: str, type: str) -> str:
    if text.strip(".!").lower() == "whatever":
        return CartesiaTTSService.EMOTION_TAG(CartesiaEmotion.SARCASTIC) + text + CartesiaTTSService.EMOTION_TAG(CartesiaEmotion.NEUTRAL)
    return text

tts = CartesiaTTSService(
    api_key=os.getenv("CARTESIA_API_KEY"),
    text_transforms=[
        ("sentence", maybe_insert_sarcasm),
    ],
)
```

### PAUSE\_TAG(seconds: float) -> str:

A convenience method to create Cartesia's [SSML tag for inserting pauses](https://docs.cartesia.ai/build-with-cartesia/sonic-3/ssml-tags#pauses-and-breaks) in speech.

```python theme={null}
# Text transformers for TTS
# This will insert a one second pause after questions.
async def pause_after_questions(text: str, type: str) -> str:
    if text.endswith("?"):
        return f"{text}{CartesiaTTSService.PAUSE_TAG(1.0)}"
    return text

tts = CartesiaTTSService(
    api_key=os.getenv("CARTESIA_API_KEY"),
    text_transforms=[
        ("sentence", pause_after_questions), # Only apply to sentence aggregations
    ],
)
```

### VOLUME\_TAG(volume: float) -> str:

A convenience method to create Cartesia's [SSML volume tag](https://docs.cartesia.ai/build-with-cartesia/sonic-3/ssml-tags#volume) for dynamically adjusting speech volume in situ.

```python theme={null}
# Text transformers for TTS
# This will increase the volume for any full text aggregation that is in all caps.
async def maybe_say_it_loud(text: str, type: str) -> str:
    if text.upper() == text:
        return f"{CartesiaTTSService.VOLUME_TAG(2.0)}{text}{CartesiaTTSService.VOLUME_TAG(1.0)}"
    return text

tts = CartesiaTTSService(
    api_key=os.getenv("CARTESIA_API_KEY"),
    text_transforms=[
        ("*", maybe_say_it_loud), # Apply to all text
    ],
)
```

### SPEED\_TAG(speed: float) -> str:

A convenience method to create Cartesia's [SSML speed tag](https://docs.cartesia.ai/build-with-cartesia/sonic-3/ssml-tags#speed) for dynamically adjusting the speech rate in situ.

```python theme={null}
# Text transformers for TTS
# This will make the word slow always be spoken more slowly.
async def slow_down_slow_words(text: str, type: str) -> str:
    return text.replace(
        "slow",
        f"{CartesiaTTSService.SPEED_TAG(0.6)}slow{CartesiaTTSService.SPEED_TAG(1.0)}"
    )

tts = CartesiaTTSService(
    api_key=os.getenv("CARTESIA_API_KEY"),
    text_transforms=[
        ("*", slow_down_slow_words), # Apply to all text
    ],
)
```

### format\_pronunciation(word: str, ipa: str) -> str | None

Renders a pronunciation as Cartesia inline phoneme blocks. Cartesia reads `<<…>>` blocks of `|`-separated IPA phones, with stress marks directly before the vowel they stress.

```python theme={null}
# Format a single word's pronunciation
formatted = CartesiaTTSService.format_pronunciation("Metformin", "mɛtˈfɔɹmɪn")
# Returns: "<<m|ɛ|t|f|ˈ|ɔ|ɹ|m|ɪ|n>>"
```

Most applications should use `pronunciation_transform_ipa()` instead, which creates a text transform that automatically replaces words with their pronunciations:

```python theme={null}
pronounce = CartesiaTTSService.pronunciation_transform_ipa({
    "Metformin": "mɛtˈfɔɹmɪn",
    "Adalimumab": "ˌædəˈlɪmumæb"
})

tts = CartesiaTTSService(
    api_key=os.getenv("CARTESIA_API_KEY"),
    text_transforms=[
        ("*", pronounce),  # Register last
    ],
)
```

## Notes

* **WebSocket vs HTTP**: The WebSocket service streams audio as it's generated and reports word-level timestamps, making it better for interactive conversations. The HTTP service returns each request's audio in one piece, with no word timestamps.
* **Text aggregation**: Sentence aggregation is enabled by default (`text_aggregation_mode=TextAggregationMode.SENTENCE`). Buffering until sentence boundaries produces more natural speech. Set `text_aggregation_mode=TextAggregationMode.TOKEN` to stream tokens directly for lower latency. Cartesia handles token streaming well.
* **Connection timeout**: Cartesia WebSocket connections time out after 5 minutes of inactivity (no keepalive mechanism is available). The service automatically reconnects when needed.

## Event Handlers

Cartesia TTS supports the standard [service connection events](https://docs.pipecat.ai/api-reference/server/events/service-events.md):

| Event | Description |
| - | - |
| `on_connected` | Connected to Cartesia WebSocket |
| `on_disconnected` | Disconnected from Cartesia WebSocket |
| `on_connection_error` | WebSocket connection error occurred |

```python theme={null}
@tts.event_handler("on_connected")
async def on_connected(service):
    print("Connected to Cartesia")
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
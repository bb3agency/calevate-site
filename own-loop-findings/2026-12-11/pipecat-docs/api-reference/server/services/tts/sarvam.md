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

# Sarvam AI Text-to-Speech

> TTS for Indian languages with SarvamTTSService and SarvamHttpTTSService, with extensive voice customization on Sarvam AI's API.

## Overview

`SarvamTTSService` provides text-to-speech synthesis specialized for Indian languages and voices. The service uses the `bulbul:v3` model by default, which offers temperature control for output randomness and pace adjustment. The previous `bulbul:v2` model is deprecated as Sarvam's API no longer serves it.

> [card] [Sarvam TTS API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.sarvam.tts.html)
>
> Pipecat's API methods for Sarvam AI TTS integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-sarvam.py)
>
> Complete example with Indian language support

> [card] [Sarvam Documentation](https://docs.sarvam.ai/api-reference-docs/text-to-speech/convert)
>
> Official Sarvam AI text-to-speech API documentation

> [card] [Sarvam Console](https://www.sarvam.ai/)
>
> Access Indian language voices and API keys

## Installation

To use Sarvam AI services, no additional dependencies are required beyond the base installation:

```bash theme={null}
uv add "pipecat-ai"
```

## Prerequisites

### Sarvam AI Account Setup

Before using Sarvam AI TTS services, you need:

1. **Sarvam AI Account**: Sign up at [Sarvam AI Console](https://www.sarvam.ai/)
2. **API Key**: Generate an API key from your account dashboard
3. **Language Selection**: Choose from available Indian language voices

### Required Environment Variables

* `SARVAM_API_KEY`: Your Sarvam AI API key for authentication

## Configuration

Sarvam offers two service implementations: `SarvamTTSService` (WebSocket) for real-time streaming and `SarvamHttpTTSService` (HTTP) for simpler batch synthesis.

### SarvamTTSService

**api\_key** `str` *required*

Sarvam AI API subscription key.

**model** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=SarvamTTSService.Settings(model=...)` instead.

**voice\_id** `str` *deprecated* (default: None)

Speaker voice ID. If `None`, uses `shubh` (the default for v3). *Deprecated in
v0.0.105. Use `settings=SarvamTTSService.Settings(voice=...)` instead.*

**url** `str` (default: wss\://api.sarvam.ai/text-to-speech/ws)

WebSocket URL for the TTS backend.

**text\_aggregation\_mode** `TextAggregationMode` (default: None)

Controls how incoming text is aggregated before synthesis. `SENTENCE` (used
when `None`) buffers text until sentence boundaries, producing more natural
speech. `TOKEN` streams tokens directly for lower latency. Import from
`pipecat.services.tts_service`.

**aggregate\_sentences** `bool` *deprecated* (default: None)

*Deprecated since 0.0.104, removed in 2.0.0.* Use `text_aggregation_mode`
instead.

**sample\_rate** `int` (default: None)

Audio sample rate in Hz (8000, 16000, 22050, 24000, and for v3: 32000, 44100,
48000\). If `None`, uses model-specific default (24000 for v3 and v4-flash,
22050 for deprecated v2).

**params** `InputParams` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=SarvamTTSService.Settings(...)` instead.

**settings** `SarvamTTSService.Settings` (default: None)

Runtime-configurable settings. See [SarvamTTSService
Settings](#sarvamttsservice-settings) below.

### SarvamHttpTTSService

**api\_key** `str` *required*

Sarvam AI API subscription key.

**aiohttp\_session** `aiohttp.ClientSession` *required*

An aiohttp session for HTTP requests.

**model** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=SarvamHttpTTSService.Settings(model=...)` instead.

**voice\_id** `str` *deprecated* (default: None)

Speaker voice ID. If `None`, uses `shubh` (the default for v3). *Deprecated in
v0.0.105. Use `settings=SarvamHttpTTSService.Settings(voice=...)` instead.*

**base\_url** `str` (default: [https://api.sarvam.ai](https://api.sarvam.ai))

Sarvam AI API base URL.

**sample\_rate** `int` (default: None)

Audio sample rate in Hz (8000, 16000, 22050, 24000, and for v3: 32000, 44100,
48000\). If `None`, uses model-specific default (24000 for v3 and v4-flash,
22050 for deprecated v2).

**params** `InputParams` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=SarvamHttpTTSService.Settings(...)` instead.

**settings** `SarvamHttpTTSService.Settings` (default: None)

Runtime-configurable settings. See [SarvamHttpTTSService
Settings](#sarvamhttpttsservice-settings) below.

#### SarvamTTSService Settings

Runtime-configurable settings passed via the `settings` constructor argument using `SarvamTTSService.Settings(...)`. These can be updated mid-conversation with `TTSUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"bulbul:v3"` | Model: `bulbul:v3`, `bulbul:v4-flash`, `bulbul:v3-beta`, or the deprecated `bulbul:v2`. Other values raise `ValueError` at construction and are ignored with a warning in a runtime update. *(Inherited.)* |
| `voice` | `str` | `"shubh"` | Voice identifier. *(Inherited.)* |
| `language` | `Language \| str` | `"en-IN"` | Language for synthesis. *(Inherited.)* |
| `enable_preprocessing` | `bool` | `False` | Enable text preprocessing. Set to `True` at construction for every model except `bulbul:v2`. |
| `pace` | `float` | `1.0` | Pace of speech. |
| `pitch` | `float` | `None` | Pitch of speech. |
| `loudness` | `float` | `None` | Loudness of speech. |
| `temperature` | `float` | `None` | Temperature for speech synthesis. |
| `dict_id` | `str` | `None` | ID of a Sarvam pronunciation dictionary to apply during synthesis. Supported by `bulbul:v3` and `bulbul:v4-flash`. |
| `min_buffer_size` | `int` | `50` | Minimum buffer size for WebSocket. |
| `max_chunk_length` | `int` | `150` | Maximum chunk length for WebSocket. |

#### SarvamHttpTTSService Settings

Runtime-configurable settings passed via the `settings` constructor argument using `SarvamHttpTTSService.Settings(...)`. These can be updated mid-conversation with `TTSUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"bulbul:v3"` | Model: `bulbul:v3`, `bulbul:v4-flash`, `bulbul:v3-beta`, or the deprecated `bulbul:v2`. Other values raise `ValueError` at construction and are ignored with a warning in a runtime update. *(Inherited.)* |
| `voice` | `str` | `"shubh"` | Voice identifier. *(Inherited.)* |
| `language` | `Language \| str` | `"en-IN"` | Language for synthesis. *(Inherited.)* |
| `enable_preprocessing` | `bool` | `False` | Enable text preprocessing. Set to `True` at construction for every model except `bulbul:v2`. |
| `pace` | `float` | `1.0` | Pace of speech. |
| `pitch` | `float` | `None` | Pitch of speech. |
| `loudness` | `float` | `None` | Loudness of speech. |
| `temperature` | `float` | `None` | Temperature for speech synthesis. |
| `dict_id` | `str` | `None` | ID of a Sarvam pronunciation dictionary to apply during synthesis. Supported by `bulbul:v3` and `bulbul:v4-flash`. |

## Usage

### Basic Setup (WebSocket)

```python theme={null}
import os

from pipecat.services.sarvam.tts import SarvamTTSService
from pipecat.transcriptions.language import Language

tts = SarvamTTSService(
    api_key=os.getenv("SARVAM_API_KEY"),
    settings=SarvamTTSService.Settings(
        voice="shubh",
        model="bulbul:v3",
        language=Language.HI,
    ),
)
```

### With Temperature Control

```python theme={null}
from pipecat.services.sarvam.tts import SarvamTTSService
from pipecat.transcriptions.language import Language

tts = SarvamTTSService(
    api_key=os.getenv("SARVAM_API_KEY"),
    settings=SarvamTTSService.Settings(
        voice="shubh",
        model="bulbul:v3",
        language=Language.HI,
        pace=1.2,
        temperature=0.8,
    ),
)
```

### HTTP Service

```python theme={null}
import aiohttp
from pipecat.services.sarvam.tts import SarvamHttpTTSService
from pipecat.transcriptions.language import Language

async with aiohttp.ClientSession() as session:
    tts = SarvamHttpTTSService(
        api_key=os.getenv("SARVAM_API_KEY"),
        aiohttp_session=session,
        settings=SarvamHttpTTSService.Settings(
            voice="shubh",
            model="bulbul:v3",
            language=Language.HI,
            pace=1.2,
            temperature=0.8,
        ),
    )
```

## Notes

* **Model default**: `bulbul:v3` is the default model. The previous `bulbul:v2` is deprecated since 1.9.0: Sarvam's API rejects it.
* **Model differences**: `bulbul:v3` and `bulbul:v4-flash`, a low-latency model, both support pace, pitch, loudness, and temperature. Deprecated `bulbul:v2` supported pitch and loudness but not temperature. Unsupported parameters are not sent; setting one at construction logs a warning.
* **bulbul:v4-flash speakers**: `bulbul:v4-flash` has its own speaker catalogue, listed in Sarvam's documentation; the `bulbul:v3` speaker names are not accepted. The default is `shubh_en_narration_gentle`.
* **Changing models at runtime**: Updating `model` through `TTSUpdateSettingsFrame` switches to the new model's capabilities and resets the voice to the new model's default unless you also set `voice`. `SarvamTTSService` reconnects its WebSocket, since the model is part of the connection URL.
* **Default voice**: v3 defaults to `shubh`; deprecated v2 defaulted to `anushka`.
* **Default sample rate**: v3 and v4-flash default to 24000 Hz; deprecated v2 defaulted to 22050 Hz.
* **Indian language focus**: Sarvam AI specializes in Indian languages, supporting Bengali, English (India), Gujarati, Hindi, Kannada, Malayalam, Marathi, Odia, Punjabi, Tamil, and Telugu.
* **Pronunciation dictionaries**: Create dictionaries with Sarvam's `/text-to-speech/pronunciation-dictionary` endpoints and pass the ID as `dict_id`. An unknown ID fails the utterance with `SarvamHttpTTSService`; with `SarvamTTSService` it is reported as an error and synthesis continues without the dictionary.
* **Pace ranges differ**: `bulbul:v3` and `bulbul:v4-flash` support pace from 0.5 to 2.0; deprecated v2 supported 0.3 to 3.0. Values outside the range are clamped at construction; runtime updates are sent as given.

## Event Handlers

Sarvam WebSocket TTS supports the standard [service connection events](https://docs.pipecat.ai/api-reference/server/events/service-events.md):

| Event | Description |
| - | - |
| `on_connected` | Connected to Sarvam WebSocket |
| `on_disconnected` | Disconnected from Sarvam WebSocket |
| `on_connection_error` | WebSocket connection error occurred |

```python theme={null}
@tts.event_handler("on_connected")
async def on_connected(service):
    print("Connected to Sarvam")
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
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

# Fish Audio Text-to-Speech

> FishAudioTTSService streams real-time TTS through Fish Audio's WebSocket API with custom voice models and prosody control.

## Overview

`FishAudioTTSService` provides real-time text-to-speech synthesis through Fish Audio's WebSocket-based streaming API. The service offers custom voice models, prosody controls, and multiple audio formats optimized for conversational AI applications with low latency.

> [card] [Fish TTS API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.fish.tts.html)
>
> Pipecat's API methods for Fish Audio TTS integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-fish.py)
>
> Complete example with custom voice model

> [card] [Fish Audio Documentation](https://docs.fish.audio/developer-platform/getting-started/introduction)
>
> Official Fish Audio documentation

> [card] [Voice Models](https://fish.audio/app/my-voices/)
>
> Create and manage custom voice models

## Installation

To use Fish Audio services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[fish]"
```

## Prerequisites

### Fish Audio Account Setup

Before using Fish Audio TTS services, you need:

1. **Fish Audio Account**: Sign up at [Fish Audio Console](https://fish.audio/auth/)
2. **API Key**: Generate an API key from your account dashboard
3. **Voice Models**: Create or select custom voice models for synthesis

### Required Environment Variables

* `FISH_API_KEY`: Your Fish Audio API key for authentication

## Configuration

### FishAudioTTSService

**api\_key** `str` *required*

Fish Audio API key for authentication.

**reference\_id** `str` *deprecated* (default: None)

Reference ID of the voice model to use for synthesis. Deprecated in v0.0.105.
Use `settings=FishAudioTTSService.Settings(voice=...)` instead.

**model\_id** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=FishAudioTTSService.Settings(...)` instead.

**output\_format** `str` (default: pcm)

Audio output format. Options: `"pcm"`, `"opus"`, `"mp3"`, `"wav"`. Audio is
pushed unchanged in `TTSAudioRawFrame`s, which transports play as raw PCM, so
use `"pcm"` unless you decode the audio yourself.

**sample\_rate** `int` (default: None)

Output audio sample rate in Hz. When `None`, uses the pipeline's configured
sample rate.

**params** `InputParams` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=FishAudioTTSService.Settings(...)` instead.

**settings** `FishAudioTTSService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `FishAudioTTSService.Settings(...)`. These can be updated mid-conversation with `TTSUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"s2.1-pro"` | Model identifier. *(Inherited.)* |
| `voice` | `str` | `None` | Voice identifier. *(Inherited.)* |
| `language` | `Language \| str` | `None` | BCP-47 tag of the text, such as `en` or `es-MX`. Sent to Fish Audio to spell out numbers, dates, units and symbols; it does not change the voice. When unset, Fish Audio detects the language of each chunk. *(Inherited.)* |
| `latency` | `str` | `"balanced"` | Latency mode setting. |
| `normalize` | `bool` | `True` | Whether to normalize audio. |
| `temperature` | `float` | `None` | Temperature for sampling. |
| `top_p` | `float` | `None` | Top-p sampling parameter. |
| `prosody_speed` | `float` | `1.0` | Prosody speed control. |
| `prosody_volume` | `int` | `0` | Prosody volume control. |
| `prosody_normalize_loudness` | `bool` | `None` | Normalize output loudness for consistent perceived volume. Applies to the S2 family and drama-3. |
| `chunk_length` | `int` | `None` | Text segment size for processing (100-300). |
| `min_chunk_length` | `int` | `None` | Minimum characters before splitting into a new chunk (0-100). |
| `condition_on_previous_chunks` | `bool` | `None` | Use previously generated audio as context for voice consistency across chunks. |

## Usage

### Basic Setup

```python theme={null}
import os

from pipecat.services.fish.tts import FishAudioTTSService

tts = FishAudioTTSService(
    api_key=os.getenv("FISH_API_KEY"),
    settings=FishAudioTTSService.Settings(
        voice="your-voice-reference-id",
    ),
)
```

### With Prosody Controls

```python theme={null}
tts = FishAudioTTSService(
    api_key=os.getenv("FISH_API_KEY"),
    settings=FishAudioTTSService.Settings(
        voice="your-voice-reference-id",
        model="s2.1-pro",
        prosody_speed=1.2,
        prosody_volume=3,
        latency="balanced",
    ),
)
```

## Notes

* **`voice` required**: You must specify either `voice` (preferred) or the deprecated `reference_id` parameter.
* **Settings updates reconnect**: Changing any setting via `TTSUpdateSettingsFrame` disconnects and reconnects the WebSocket with the new configuration.

## Event Handlers

Fish Audio TTS supports the standard [service connection events](https://docs.pipecat.ai/api-reference/server/events/service-events.md):

| Event | Description |
| - | - |
| `on_connected` | Connected to Fish Audio WebSocket |
| `on_disconnected` | Disconnected from Fish Audio WebSocket |
| `on_connection_error` | WebSocket connection error occurred |

```python theme={null}
@tts.event_handler("on_connected")
async def on_connected(service):
    print("Connected to Fish Audio")
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
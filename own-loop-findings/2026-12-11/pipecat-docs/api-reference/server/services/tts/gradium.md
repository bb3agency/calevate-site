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

# Gradium Text-to-Speech

> GradiumTTSService streams expressive TTS over Gradium's WebSocket API with instant voice cloning and low-latency inference.

## Overview

`GradiumTTSService` provides high-quality text-to-speech synthesis using Gradium's WebSocket API with expressive voices, instant voice cloning, streaming inference for real-time applications, and multilingual support.

> [card] [Gradium TTS API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.gradium.tts.html)
>
> Pipecat's API methods for Gradium TTS integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-gradium.py)
>
> Complete example with streaming synthesis

> [card] [Gradium Documentation](https://gradium.ai/api_docs.html#tag/TTS)
>
> Official Gradium TTS API documentation

> [card] [Gradium Platform](https://gradium.ai/)
>
> Access API keys and voice library

## Installation

To use Gradium services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[gradium]"
```

## Prerequisites

### Gradium Account Setup

Before using Gradium TTS services, you need:

1. **Gradium Account**: Sign up at [Gradium](https://gradium.ai/)
2. **API Key**: Generate an API key from your account dashboard
3. **Voice Selection**: Choose voice IDs from the Gradium platform or create custom voices

### Required Environment Variables

* `GRADIUM_API_KEY`: Your Gradium API key for authentication

## Configuration

### GradiumTTSService

**api\_key** `str` *required*

Gradium API key for authentication.

**voice\_id** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=GradiumTTSService.Settings(voice=...)` instead.

**url** `str` (default: wss\://api.gradium.ai/api/speech/tts)

Gradium WebSocket API endpoint. Gradium automatically routes traffic to the
nearest endpoint. Override to pin to a specific region or custom deployment.

**model** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=GradiumTTSService.Settings(model=...)` instead.

**json\_config** `str` (default: None)

Optional JSON configuration string for additional model settings.

**params** `InputParams` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=GradiumTTSService.Settings(...)` instead. `InputParams.temp` is
ignored.

**log\_level** `GradiumLogLevel | None` (default: None)

Lowest level of Gradium server log messages to receive (`"debug"`, `"info"`,
`"warning"` or `"error"`), such as a warning about an unknown or deprecated
setting. Each is logged at its own level. If `None`, the server sends none.

**settings** `GradiumTTSService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `GradiumTTSService.Settings(...)`. These can be updated mid-conversation with `TTSUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"default"` | Not sent by this service; reported only as the model name in metrics and traces. *(Inherited.)* |
| `voice` | `str` | `"_6Aslh2DxfmnRLmP"` | Voice identifier. *(Inherited.)* |
| `language` | `Language \| str` | `None` | Language used to split text into sentences; not sent to Gradium. *(Inherited.)* |

## Usage

### Basic Setup

```python theme={null}
import os

from pipecat.services.gradium.tts import GradiumTTSService

tts = GradiumTTSService(
    api_key=os.getenv("GRADIUM_API_KEY"),
    settings=GradiumTTSService.Settings(
        voice="_6Aslh2DxfmnRLmP",
    ),
)
```

### With Custom Configuration

```python theme={null}
tts = GradiumTTSService(
    api_key=os.getenv("GRADIUM_API_KEY"),
    settings=GradiumTTSService.Settings(
        model="default",
        voice="your-voice-id",
    ),
)
```

## Notes

* **Word timestamps**: Gradium provides word-level timestamps for synchronized text display.
* **Voice switching**: Changing the voice at runtime via `TTSUpdateSettingsFrame` automatically disconnects and reconnects the WebSocket with the new voice configuration.
* **Fixed sample rate**: Gradium always outputs at 48kHz. The sample rate is not configurable.

## Event Handlers

Gradium TTS supports the standard [service connection events](https://docs.pipecat.ai/api-reference/server/events/service-events.md):

| Event | Description |
| - | - |
| `on_connected` | Connected to Gradium WebSocket |
| `on_disconnected` | Disconnected from Gradium WebSocket |
| `on_connection_error` | WebSocket connection error occurred |

```python theme={null}
@tts.event_handler("on_connected")
async def on_connected(service):
    print("Connected to Gradium")
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
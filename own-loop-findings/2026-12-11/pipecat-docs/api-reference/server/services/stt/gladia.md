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

# Gladia Speech-to-Text

> GladiaSTTService streams real-time STT over Gladia's WebSocket API: 99+ languages, custom vocabulary, translation, and sentiment.

## Overview

`GladiaSTTService` provides real-time speech recognition using Gladia's WebSocket API with support for 99+ languages, custom vocabulary, translation, sentiment analysis, and advanced audio processing features for comprehensive transcription.

> [card] [Gladia STT API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.gladia.html)
>
> Pipecat's API methods for Gladia STT integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-gladia.py)
>
> Complete example with interruption handling

> [card] [Gladia Documentation](https://docs.gladia.io/api-reference/live-flow)
>
> Official Gladia documentation and features

> [card] [Gladia Platform](https://www.gladia.io/)
>
> Access multilingual transcription and API keys

## Installation

To use Gladia services, install the required dependency:

```bash theme={null}
uv add "pipecat-ai[gladia]"
```

## Prerequisites

### Gladia Account Setup

Before using Gladia STT services, you need:

1. **Gladia Account**: Sign up at [Gladia](https://www.gladia.io/)
2. **API Key**: Generate an API key from your account dashboard
3. **Region Selection**: Choose your preferred region (EU-West or US-West)

### Required Environment Variables

* `GLADIA_API_KEY`: Your Gladia API key for authentication

## Configuration

### GladiaSTTService

**api\_key** `str` *required*

Gladia API key for authentication.

**region** `Literal['us-west', 'eu-west']` (default: None)

Region used to process audio. Defaults to `"eu-west"` when `None`.

**url** `str` (default: [https://api.gladia.io/v2/live](https://api.gladia.io/v2/live))

Gladia API URL for session initialization.

**encoding** `str` (default: wav/pcm)

Audio encoding format.

**bit\_depth** `int` (default: 16)

Audio bit depth.

**channels** `int` (default: 1)

Number of audio channels.

**sample\_rate** `int` (default: None)

Audio sample rate in Hz. When `None`, uses the pipeline's configured sample
rate.

**model** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=GladiaSTTService.Settings(...)` instead.

**params** `GladiaInputParams` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=GladiaSTTService.Settings(...)` instead.

**settings** `GladiaSTTService.Settings` (default: None)

Settings for the STT service. See [Settings](#settings) below.

**max\_buffer\_size** `int` (default: 20971520)

Maximum size of audio buffer in bytes (default 20MB).

**should\_interrupt** `bool` (default: True)

Whether the bot should be interrupted when Gladia VAD detects user speech. See
[User Turn
Strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md#externaluserturnstrategies)
if you pass your own `user_turn_strategies`.

**ttfs\_p99\_latency** `float` (default: 1.49)

P99 latency from speech end to final transcript in seconds. Override for your
deployment. See [stt-benchmark](https://github.com/pipecat-ai/stt-benchmark).

### Settings

Settings passed via the `settings` constructor argument using `GladiaSTTService.Settings(...)`. Changes sent with `STTUpdateSettingsFrame` aren't applied at runtime: the session keeps the settings it was opened with. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"solaria-1"` | STT model identifier. *(Inherited from base STT settings.)* |
| `language` | `Language \| str` | `None` | Language for speech recognition. Not sent by this service, so it has no effect. Use `language_config` instead. *(Inherited from base STT settings.)* |
| `language_config` | `LanguageConfig` | `None` | Detailed language configuration with code switching support. |
| `custom_metadata` | `dict[str, Any]` | `None` | Additional metadata to include with requests. |
| `endpointing` | `float` | `None` | Silence duration in seconds to mark end of speech. |
| `maximum_duration_without_endpointing` | `int` | `5` | Maximum utterance duration (seconds) without silence. |
| `pre_processing` | `PreProcessingConfig` | `None` | Audio pre-processing options (audio enhancer, speech threshold). |
| `realtime_processing` | `RealtimeProcessingConfig` | `None` | Real-time processing features (custom vocabulary, translation, NER, sentiment). |
| `messages_config` | `MessagesConfig` | `None` | WebSocket message filtering options. |
| `enable_vad` | `bool` | `False` | Enable Gladia VAD for end-of-utterance detection. Use without other VAD in the agent. |

## Usage

### Basic Setup

```python theme={null}
import os

from pipecat.services.gladia.stt import GladiaSTTService

stt = GladiaSTTService(
    api_key=os.getenv("GLADIA_API_KEY"),
)
```

### With Language Configuration

```python theme={null}
from pipecat.services.gladia.stt import GladiaSTTService
from pipecat.services.gladia.config import LanguageConfig

stt = GladiaSTTService(
    api_key=os.getenv("GLADIA_API_KEY"),
    region="us-west",
    settings=GladiaSTTService.Settings(
        model="solaria-1",
        language_config=LanguageConfig(
            languages=["en", "es"],
            code_switching=True,
        ),
    ),
)
```

### With Real-time Processing

```python theme={null}
from pipecat.services.gladia.stt import GladiaSTTService
from pipecat.services.gladia.config import (
    RealtimeProcessingConfig,
    CustomVocabularyConfig,
    CustomVocabularyItem,
    TranslationConfig,
)

stt = GladiaSTTService(
    api_key=os.getenv("GLADIA_API_KEY"),
    settings=GladiaSTTService.Settings(
        realtime_processing=RealtimeProcessingConfig(
            custom_vocabulary=True,
            custom_vocabulary_config=CustomVocabularyConfig(
                vocabulary=[
                    CustomVocabularyItem(value="Pipecat", intensity=0.8),
                    "Gladia",
                ],
            ),
            translation=True,
            translation_config=TranslationConfig(
                target_languages=["fr", "de"],
                model="enhanced",
            ),
        ),
    ),
)
```

## Notes

* **Session-based connection**: Gladia uses a two-step connection process: first an HTTP POST to initialize a session, then a WebSocket connection to the returned session URL. The session URL and ID are managed automatically.
* **Audio buffering**: The service buffers audio data locally and sends it when connected. If the connection drops and reconnects, buffered audio is automatically re-sent to minimize transcript gaps.
* **Keepalive**: Empty audio chunks are sent periodically to keep the Gladia connection alive (keepalive interval: 5s, timeout: 20s).
* **Built-in VAD**: Set `enable_vad=True` in Settings to use Gladia's server-side VAD. The service proposes each turn boundary and automatically requests `ExternalUserTurnStrategies`, which resolve those proposals into `UserStartedSpeakingFrame` and `UserStoppedSpeakingFrame`, so you don't need to configure turn strategies manually. Pass your own `user_turn_strategies` only to override this. When using Gladia's VAD, do not enable another VAD in your pipeline.
* **Translation**: Gladia supports real-time translation to multiple target languages. Translation results are pushed as `TranslationFrame`s.

## Event Handlers

Gladia STT supports the standard [service connection events](https://docs.pipecat.ai/api-reference/server/events/service-events.md):

| Event | Description |
| - | - |
| `on_connected` | Connected to Gladia WebSocket |
| `on_disconnected` | Disconnected from Gladia WebSocket |

```python theme={null}
@stt.event_handler("on_connected")
async def on_connected(service):
    print("Connected to Gladia")
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
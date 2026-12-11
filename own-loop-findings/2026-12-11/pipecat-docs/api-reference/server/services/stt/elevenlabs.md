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

# ElevenLabs Speech-to-Text

> Speech recognition with ElevenLabsRealtimeSTTService (live WebSocket streaming) and ElevenLabsSTTService for file-based STT.

## Overview

ElevenLabs provides two STT service implementations:

* **`ElevenLabsSTTService`** (HTTP) -- File-based transcription using ElevenLabs' Speech-to-Text API with segmented audio processing. Uploads audio files and receives transcription results directly.
* **`ElevenLabsRealtimeSTTService`** (WebSocket) -- Real-time streaming transcription with ultra-low latency, supporting both partial (interim) and committed (final) transcripts with manual or VAD-based commit strategies.

> [card] [ElevenLabs STT API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.elevenlabs.stt.html)
>
> Pipecat's API methods for ElevenLabs STT integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-elevenlabs-http.py)
>
> Complete example with ElevenLabs STT and TTS

> [card] [ElevenLabs Documentation](https://elevenlabs.io/docs/api-reference/speech-to-text/get)
>
> Official ElevenLabs STT API documentation

> [card] [ElevenLabs Platform](https://elevenlabs.io/)
>
> Access API keys and speech-to-text models

## Installation

To use ElevenLabs STT services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[elevenlabs]"
```

## Prerequisites

### ElevenLabs Account Setup

Before using ElevenLabs STT services, you need:

1. **ElevenLabs Account**: Sign up at [ElevenLabs Platform](https://elevenlabs.io/)
2. **API Key**: Generate an API key from your account dashboard
3. **Model Access**: Ensure access to the Scribe v2 transcription model (default: `scribe_v2`)

### Required Environment Variables

* `ELEVENLABS_API_KEY`: Your ElevenLabs API key for authentication

## ElevenLabsSTTService

**api\_key** `str` *required*

ElevenLabs API key for authentication.

**aiohttp\_session** `aiohttp.ClientSession` *required*

An aiohttp session for HTTP requests. You must create and manage this
yourself.

**base\_url** `str` (default: [https://api.elevenlabs.io](https://api.elevenlabs.io))

Base URL for the ElevenLabs API.

**model** `str | None` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=ElevenLabsSTTService.Settings(model=...)` instead.

**sample\_rate** `int | None` (default: None)

Audio sample rate in Hz. When `None`, uses the pipeline's configured sample
rate.

**settings** `ElevenLabsSTTService.Settings` (default: None)

Runtime-configurable settings for the STT service. See [Settings](#settings)
below.

**params** `ElevenLabsSTTService.InputParams | None` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=ElevenLabsSTTService.Settings(...)` instead.

**ttfs\_p99\_latency** `float | None` (default: ELEVENLABS\_TTFS\_P99)

P99 latency from speech end to final transcript in seconds. Override for your
deployment.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `ElevenLabsSTTService.Settings(...)`. These can be updated mid-conversation with `STTUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"scribe_v2"` | Model ID for transcription. *(Inherited from base STT settings.)* |
| `language` | `Language \| str` | `Language.EN` | Target language for transcription. *(Inherited from base STT settings.)* |
| `tag_audio_events` | `bool \| None` | `None` | Include audio events like (laughter), (coughing) in transcription. `None` is not sent, so ElevenLabs' default applies. |
| `keyterms` | `list[str] \| None` | `None` | List of key terms or phrases to bias transcription towards. |
| `no_verbatim` | `bool \| None` | `None` | Whether to drop filler words, false starts and non-speech sounds from the transcript. Supported by `scribe_v2`, `scribe_v2_medical`, and `scribe_v3`. |
| `diarize` | `bool \| None` | `None` | Whether to annotate which speaker is talking. Each contiguous speaker run of a segment is pushed as its own frame, with ElevenLabs' speaker id (e.g. `"speaker_0"`) in `speaker.label`. `None` is not sent. |
| `speaker_format` | `str \| None` | `None` | Format string for diarized speaker runs. Use `{speaker}` for the speaker label, `{speaker_number}` for the speaker's order of first appearance (`1`, `2`, ...), and `{text}` for the transcript text, e.g. `"{speaker}: {text}"`. If `None`, the text is not modified. |

### Usage

```python theme={null}
import os

import aiohttp
from pipecat.services.elevenlabs.stt import ElevenLabsSTTService

async with aiohttp.ClientSession() as session:
    stt = ElevenLabsSTTService(
        api_key=os.getenv("ELEVENLABS_API_KEY"),
        aiohttp_session=session,
    )
```

#### With Language and Audio Events

```python theme={null}
import aiohttp
from pipecat.services.elevenlabs.stt import ElevenLabsSTTService
from pipecat.transcriptions.language import Language

async with aiohttp.ClientSession() as session:
    stt = ElevenLabsSTTService(
        api_key=os.getenv("ELEVENLABS_API_KEY"),
        aiohttp_session=session,
        settings=ElevenLabsSTTService.Settings(
            language=Language.ES,
            tag_audio_events=False,
        ),
    )
```

### Notes

* The HTTP service uploads complete audio segments and is best for VAD-segmented transcription.
* Does not have connection events since it uses per-request HTTP calls.
* **Multilingual support**: ElevenLabs Scribe supports 99+ languages. The default is `Language.EN` (English). Set `language=None` in settings to enable automatic language detection, which will transcribe whatever language the user speaks.

## ElevenLabsRealtimeSTTService

**api\_key** `str` *required*

ElevenLabs API key for authentication.

**base\_url** `str` (default: api.elevenlabs.io)

Host of the ElevenLabs WebSocket API, without a scheme: the service always
connects over `wss://`.

**model** `str | None` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=ElevenLabsRealtimeSTTService.Settings(model=...)` instead.

**sample\_rate** `int | None` (default: None)

Audio sample rate in Hz. When `None`, uses the pipeline's configured sample
rate. ElevenLabs takes 8000, 16000, 22050, 24000, 44100 or 48000 Hz; audio at
any other rate is resampled to 16000 Hz.

**settings** `ElevenLabsRealtimeSTTService.Settings` (default: None)

Runtime-configurable settings for the Realtime STT service. See
[Settings](#settings-2) below.

**commit\_strategy** `CommitStrategy` (default: CommitStrategy.MANUAL)

How to segment speech. `CommitStrategy.MANUAL` uses Pipecat's VAD to control
when transcript segments are committed. `CommitStrategy.VAD` uses ElevenLabs'
built-in VAD for segment boundaries.

**include\_timestamps** `bool` (default: False)

Whether to include word-level timestamps in transcripts.

**enable\_logging** `bool` (default: False)

Whether to enable logging on ElevenLabs' side.

**include\_language\_detection** `bool` (default: False)

Whether to include language detection in transcripts.

**params** `ElevenLabsRealtimeSTTService.InputParams | None` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=ElevenLabsRealtimeSTTService.Settings(...)` instead.

**ttfs\_p99\_latency** `float | None` (default: ELEVENLABS\_REALTIME\_TTFS\_P99)

P99 latency from speech end to final transcript in seconds. Override for your
deployment.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `ElevenLabsRealtimeSTTService.Settings(...)`. These can be updated mid-conversation with `STTUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"scribe_v2_realtime"` | Model ID for transcription. *(Inherited from base STT settings.)* |
| `language` | `Language \| str` | `None` | Language for speech recognition. *(Inherited from base STT settings.)* |
| `keyterms` | `list[str] \| None` | `None` | List of key terms or phrases to bias transcription towards. |
| `no_verbatim` | `bool \| None` | `None` | Whether to drop filler words, false starts and non-speech sounds from the transcript. |
| `vad_silence_threshold_secs` | `float \| None` | `None` | Seconds of silence before VAD commits (0.192-3.0). Only used with VAD commit strategy. |
| `vad_threshold` | `float \| None` | `None` | VAD sensitivity (0.1-0.9, lower is more sensitive). Only used with VAD commit strategy. |
| `min_speech_duration_ms` | `int \| None` | `None` | Minimum speech duration for VAD (50-2000ms). Only used with VAD commit strategy. |
| `min_silence_duration_ms` | `int \| None` | `None` | Minimum silence duration for VAD (50-2000ms). Only used with VAD commit strategy. |
| `secondary_languages` | `list[str] \| None` | `None` | ISO-639-1 or ISO-639-3 language codes to consider in addition to `language`. |
| `filter_background_audio` | `bool \| None` | `None` | Whether ElevenLabs filters out background audio before transcription. |

### Usage

```python theme={null}
from pipecat.services.elevenlabs.stt import ElevenLabsRealtimeSTTService

stt = ElevenLabsRealtimeSTTService(
    api_key=os.getenv("ELEVENLABS_API_KEY"),
)
```

#### With Timestamps and Custom Commit Strategy

```python theme={null}
from pipecat.services.elevenlabs.stt import ElevenLabsRealtimeSTTService, CommitStrategy

stt = ElevenLabsRealtimeSTTService(
    api_key=os.getenv("ELEVENLABS_API_KEY"),
    commit_strategy=CommitStrategy.VAD,
    include_timestamps=True,
    settings=ElevenLabsRealtimeSTTService.Settings(
        vad_silence_threshold_secs=1.0,
    ),
)
```

### Notes

* **Commit strategies**: Defaults to `manual` commit strategy, where Pipecat's VAD controls when transcription segments are committed. Set `commit_strategy=CommitStrategy.VAD` to let ElevenLabs handle segment boundaries. When using `MANUAL` commit strategy, transcription frames are marked as finalized (`TranscriptionFrame.finalized=True`).
* **Keepalive**: Sends silent audio chunks as keepalive to prevent idle disconnections (keepalive interval: 5s, timeout: 10s).
* **Auto-reconnect**: If the WebSocket connection drops, the service reconnects automatically, retrying up to three times. Audio that arrives while it is disconnected is dropped.
* **Multilingual support**: ElevenLabs Scribe supports 99+ languages. The Realtime service defaults to automatic language detection (`language=None`). To restrict transcription to a specific language, set `language` in settings.

### Event Handlers

Supports the standard [service connection events](https://docs.pipecat.ai/api-reference/server/events/service-events.md):

| Event | Description |
| - | - |
| `on_connected` | Connected to ElevenLabs Realtime STT WebSocket |
| `on_disconnected` | Disconnected from ElevenLabs Realtime STT WebSocket |
| `on_connection_error` | Connection error occurred |

```python theme={null}
@stt.event_handler("on_connected")
async def on_connected(service):
    print("Connected to ElevenLabs Realtime STT")
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
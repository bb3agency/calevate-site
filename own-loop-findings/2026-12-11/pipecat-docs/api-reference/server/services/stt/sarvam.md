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

# Sarvam AI Speech-to-Text

> SarvamSTTService, SarvamRealtimeSTTService, and SarvamHttpSTTService provide STT for Indian languages over WebSocket or REST.

## Overview

Sarvam AI offers three speech recognition services for Indian languages:

* **`SarvamSTTService`**: Uses Sarvam's transcription WebSocket API with VAD-based segmentation and multiple audio formats (`saaras:v4` model by default)
* **`SarvamRealtimeSTTService`**: Uses Sarvam's realtime WebSocket endpoint (`saaras:v4` by default, or `saaras:v3-realtime`) with server-side endpointing, in-band configuration updates, and lower latency
* **`SarvamHttpSTTService`**: Sends each VAD-detected speech segment to Sarvam's REST API and returns the transcription (`saaras:v4` model by default, or `saaras:v3`)

> [card] [Sarvam STT API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.sarvam.stt.html)
>
> Pipecat's API methods for Sarvam STT integration

> [card] [SarvamSTTService Example](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-sarvam.py)
>
> Complete example with VAD-based turn detection

> [card] [SarvamRealtimeSTTService Example](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-sarvam-realtime.py)
>
> Realtime STT with manual endpointing

> [card] [Sarvam Documentation](https://docs.sarvam.ai/api-reference-docs/api-guides-tutorials/speech-to-text/overview)
>
> Official Sarvam AI STT documentation and features

> [card] [Sarvam AI Platform](https://dashboard.sarvam.ai/)
>
> Access API keys and speech models

## Installation

To use Sarvam services, install the required dependency:

```bash theme={null}
uv add "pipecat-ai[sarvam]"
```

## Prerequisites

### Sarvam AI Account Setup

Before using Sarvam STT services, you need:

1. **Sarvam AI Account**: Sign up at [Sarvam AI](https://dashboard.sarvam.ai/)
2. **API Key**: Generate an API key from your account dashboard
3. **Model Access**:
   * `SarvamSTTService`: Access to `saaras:v3` and `saaras:v4` models with support for multiple modes (transcribe, translate, verbatim, translit, codemix)
   * `SarvamRealtimeSTTService`: Access to `saaras:v3-realtime` and `saaras:v4` models
   * `SarvamHttpSTTService`: Access to `saaras:v3` and `saaras:v4` models

### Required Environment Variables

* `SARVAM_API_KEY`: Your Sarvam AI API key for authentication

## Configuration

### SarvamSTTService

**api\_key** `str` *required*

Sarvam API key for authentication.

**model** `str` *deprecated* (default: None)

Sarvam model to use. Allowed values: `"saaras:v3"`, `"saaras:v4"`. *Deprecated
in v0.0.105. Use `settings=SarvamSTTService.Settings(...)` instead.*

**sample\_rate** `int` (default: None)

Audio sample rate in Hz. When `None`, uses the pipeline's input sample rate.

**mode** `Literal['transcribe', 'translate', 'verbatim', 'translit', 'codemix']` (default: None)

Mode of operation. Only applicable to models that support it (e.g.,
`saaras:v3`, `saaras:v4`). Defaults to the model's default mode.

**input\_audio\_codec** `str` (default: wav)

Audio codec/format of the input file.

**keyterms** `list[str]` (default: None)

Connection-time recognition hints for `saaras:v4`. At most 50 terms of 64
characters each; put each phrase in a separate item. Cannot be updated at
runtime.

**params** `SarvamSTTService.InputParams` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=SarvamSTTService.Settings(...)` instead.

**settings** `SarvamSTTService.Settings` (default: None)

Runtime-configurable settings for the STT service. See [Settings](#settings)
below.

**keepalive\_timeout** `float` (default: None)

Seconds of no audio before sending silence to keep the connection alive.
`None` disables keepalive.

**ttfs\_p99\_latency** `float` (default: SARVAM\_TTFS\_P99)

P99 latency from speech end to final transcript in seconds. Override for your
deployment. See [stt-benchmark](https://github.com/pipecat-ai/stt-benchmark).

**keepalive\_interval** `float` (default: 5.0)

Seconds between idle checks when keepalive is enabled.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `SarvamSTTService.Settings(...)`. These can be updated mid-conversation with `STTUpdateSettingsFrame`, except `model`, `vad_signals`, and `high_vad_sensitivity`, which aren't applied at runtime. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"saaras:v4"` | STT model identifier. *(Inherited from base STT settings.)* |
| `language` | `Language \| str` | `None` | Target language for transcription. *(Inherited from base STT settings.)* Defaults to "unknown" (auto-detect) for `saaras:v3` and `saaras:v4`. |
| `vad_signals` | `bool` | `None` | Enable VAD signals in responses. When enabled, the service proposes turn starts and stops from the server signals, and the user turn strategies resolve them into `UserStartedSpeakingFrame` and `UserStoppedSpeakingFrame`. |
| `high_vad_sensitivity` | `bool` | `None` | Enable high VAD sensitivity for more responsive speech detection. |
| `positive_speech_threshold` | `float` | `None` | VAD probability threshold (0.0-1.0) above which a frame is considered speech. |
| `negative_speech_threshold` | `float` | `None` | VAD probability threshold (0.0-1.0) below which a frame is considered silence. |
| `min_speech_frames` | `int` | `None` | Minimum consecutive speech frames to start a speech segment. |
| `first_turn_min_speech_frames` | `int` | `None` | Minimum speech frames for the first user turn. |
| `negative_frames_count` | `int` | `None` | Number of silence frames within the window to end a speech segment. |
| `negative_frames_window` | `int` | `None` | Sliding window size (in frames) for counting negative frames. |
| `start_speech_volume_threshold` | `float` | `None` | Volume level (dB) below which audio is too quiet to be speech. |
| `interrupt_min_speech_frames` | `int` | `None` | Minimum speech frames to register a barge-in/interruption. |
| `pre_speech_pad_frames` | `int` | `None` | Number of audio frames to prepend before detected speech onset. |
| `num_initial_ignored_frames` | `int` | `None` | Number of leading audio frames to skip at connection start. |

### SarvamRealtimeSTTService

**api\_key** `str` *required*

Sarvam API key for authentication.

**base\_url** `str` (default: wss\://api.sarvam.ai/speech-to-text-realtime/ws)

Realtime STT websocket endpoint.

**endpointing** `Literal['vad', 'manual']` (default: vad)

Which side detects turn boundaries: `vad` for Sarvam's own detection, or
`manual` for the pipeline's. Decides the turn strategies this service asks the
user aggregator to run. Defaults to `vad`.

**sample\_rate** `int` (default: None)

Declared input audio sample rate, 8000 or 16000. `None` adopts the pipeline's
input rate.

**return\_timestamps** `bool` (default: False)

Whether final transcripts should include segment offsets.

**keyterms** `list[str]` (default: None)

Connection-time recognition hints for `saaras:v4`. At most 50 terms of 64
characters each; put each phrase in a separate item. Cannot be updated at
runtime.

**prefix\_padding\_ms** `int` (default: None)

Optional VAD prefix padding, used only under `endpointing="vad"`.

**settings** `SarvamRealtimeSTTService.Settings` (default: None)

Runtime-updatable realtime settings. See [Realtime
Settings](#realtime-settings) below.

**should\_interrupt** `bool` (default: True)

Whether the bot should be interrupted when Sarvam detects user speech. See
[User Turn
Strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md#externaluserturnstrategies)
if you pass your own `user_turn_strategies`.

**ttfs\_p99\_latency** `float` (default: SARVAM\_REALTIME\_TTFS\_P99)

P99 latency from speech end to final transcript in seconds. Override for your
deployment.

**reconnect\_on\_error** `bool` (default: True)

Whether to reopen the websocket with backoff when it drops. When `False`, or
once reconnection gives up, transcription stops and the service is no longer
usable.

### Realtime Settings

Runtime-configurable settings passed via the `settings` constructor argument using `SarvamRealtimeSTTService.Settings(...)`. These can be updated mid-conversation with `STTUpdateSettingsFrame`, except `model`, which isn't applied at runtime.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `saaras:v4` | STT model identifier. Allowed values: `saaras:v4`, `saaras:v3-realtime` (beta-gated). |
| `language` | `Language \| str \| None` | `Language.EN_IN` | Target language for transcription. Use `None` to have Sarvam detect the language of each utterance. A string that isn't a `Language` value is sent to Sarvam as-is. *(Inherited from base STT settings.)* |
| `language_code` | `str \| None` | `None` | *Deprecated since 1.13.0, removed in 2.0.0.* Use `language` instead, with `None` for auto-detection. |
| `stream_type` | `Literal['fast', 'balanced', 'simulated']` | `balanced` | Streaming cadence: `fast` for lowest latency, `balanced` for moderate latency, or `simulated` for testing. |
| `mode` | `Literal['transcribe', 'translate', 'verbatim', 'translit', 'codemix']` | `transcribe` | Realtime STT task mode. |
| `prompt` | `str \| None` | `None` | Optional decoding prompt to guide transcription style. |
| `threshold` | `float \| None` | `None` | Optional VAD sensitivity threshold (only applies under `endpointing="vad"`). |
| `silence_duration_ms` | `int \| None` | `None` | Optional silence duration for end-of-speech detection (only applies under `endpointing="vad"`). |
| `min_speech_duration_ms` | `int \| None` | `None` | Optional minimum speech duration (only applies under `endpointing="vad"`). |

### SarvamHttpSTTService

**api\_key** `str` *required*

Sarvam API key for authentication.

**mode** `Literal['transcribe', 'translate', 'verbatim', 'translit', 'codemix']` (default: None)

Mode of operation. Defaults to the model's default mode (`transcribe`).

**keyterms** `list[str]` (default: None)

Recognition hints for `saaras:v4`, sent with every request. At most 50 terms
of 64 characters each; put each phrase in a separate item.

**sample\_rate** `int` (default: None)

Audio sample rate in Hz. When `None`, uses the pipeline's input sample rate.
Sarvam's REST API performs best with 16 kHz audio.

**settings** `SarvamHttpSTTService.Settings` (default: None)

Runtime-configurable settings for the STT service. See [HTTP
Settings](#http-settings) below.

**ttfs\_p99\_latency** `float` (default: SARVAM\_HTTP\_TTFS\_P99)

P99 latency from speech end to final transcript in seconds. Override for your
deployment. See [stt-benchmark](https://github.com/pipecat-ai/stt-benchmark).

### HTTP Settings

Runtime-configurable settings passed via the `settings` constructor argument using `SarvamHttpSTTService.Settings(...)`. These can be updated mid-conversation with `STTUpdateSettingsFrame`, and take effect on the next request.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"saaras:v4"` | STT model identifier. Allowed values: `saaras:v3`, `saaras:v4`. Any other value raises `ValueError`. |
| `language` | `Language \| str` | `None` | Target language for transcription. `None` lets Sarvam detect the language of each utterance. *(Inherited from base STT settings.)* |

## Usage

### Basic Setup (SarvamSTTService)

```python theme={null}
import os

from pipecat.services.sarvam.stt import SarvamSTTService

stt = SarvamSTTService(
    api_key=os.getenv("SARVAM_API_KEY"),
)
```

### With Language and Model Configuration

```python theme={null}
from pipecat.services.sarvam.stt import SarvamSTTService
from pipecat.transcriptions.language import Language

stt = SarvamSTTService(
    api_key=os.getenv("SARVAM_API_KEY"),
    mode="transcribe",
    settings=SarvamSTTService.Settings(
        model="saaras:v4",
        language=Language.HI_IN,
    ),
)
```

### With Server-Side VAD

```python theme={null}
from pipecat.services.sarvam.stt import SarvamSTTService

stt = SarvamSTTService(
    api_key=os.getenv("SARVAM_API_KEY"),
    settings=SarvamSTTService.Settings(
        vad_signals=True,
        high_vad_sensitivity=True,
    ),
)
```

### Basic HTTP Setup

```python theme={null}
from pipecat.services.sarvam.stt import SarvamHttpSTTService
from pipecat.transcriptions.language import Language

stt = SarvamHttpSTTService(
    api_key=os.getenv("SARVAM_API_KEY"),
    settings=SarvamHttpSTTService.Settings(language=Language.HI_IN),
)
```

### Basic Realtime Setup

```python theme={null}
from pipecat.services.sarvam.stt import SarvamRealtimeSTTService

stt = SarvamRealtimeSTTService(
    api_key=os.getenv("SARVAM_API_KEY"),
)
```

### Realtime with Language and Stream Type

```python theme={null}
from pipecat.services.sarvam.stt import SarvamRealtimeSTTService
from pipecat.transcriptions.language import Language

stt = SarvamRealtimeSTTService(
    api_key=os.getenv("SARVAM_API_KEY"),
    settings=SarvamRealtimeSTTService.Settings(
        language=Language.HI_IN,
        stream_type="fast",
        mode="transcribe",
    ),
)
```

### Realtime with Manual Endpointing

```python theme={null}
from pipecat.services.sarvam.stt import SarvamRealtimeSTTService
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.transcriptions.language import Language

# With manual endpointing, the pipeline drives turn boundaries
stt = SarvamRealtimeSTTService(
    api_key=os.getenv("SARVAM_API_KEY"),
    endpointing="manual",
    settings=SarvamRealtimeSTTService.Settings(
        language=Language.EN_IN,
        stream_type="balanced",
    ),
)

# A VAD analyzer is required to mark turn boundaries
user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
    context,
    user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer()),
)
```

### Updating Realtime Configuration

```python theme={null}
from pipecat.frames.frames import STTUpdateSettingsFrame

# Update settings mid-conversation without reconnecting
await worker.queue_frame(
    STTUpdateSettingsFrame(
        delta=SarvamRealtimeSTTService.Settings(
            language=Language.TA_IN,
            stream_type="fast",
            threshold=0.5,
        )
    )
)
```

## Notes

### SarvamSTTService

* **Supported models**: `saaras:v3` and `saaras:v4`. The default is `saaras:v4`.
* **Supported languages**: Bengali (bn-IN), Gujarati (gu-IN), Hindi (hi-IN), Kannada (kn-IN), Malayalam (ml-IN), Marathi (mr-IN), Tamil (ta-IN), Telugu (te-IN), Punjabi (pa-IN), Odia (od-IN), English (en-IN), Assamese (as-IN), Urdu (ur-IN), Maithili (mai-IN), Sindhi (sd-IN), and Konkani (kok-IN).
* **Fine-grained VAD tuning**: Both models support server-side VAD with 10 tuning parameters for speech detection thresholds, frame-count controls, pre-speech padding, interruption sensitivity, and initial-frame skipping.
* **VAD modes**: When `vad_signals=False` (default), the service relies on Pipecat's local VAD and flushes the server buffer on `VADUserStoppedSpeakingFrame`. When `vad_signals=True`, the service uses Sarvam's server-side VAD and proposes turn starts and stops from the server signals. In that mode it automatically requests `ExternalUserTurnStrategies`, which resolve those proposals into `UserStartedSpeakingFrame` and `UserStoppedSpeakingFrame`, so you don't need to configure turn strategies manually. Pass your own `user_turn_strategies` only to override this. This service has no `should_interrupt` parameter, so the strategies it requests always interrupt the bot when the user starts speaking.

### SarvamRealtimeSTTService

* **Supported sample rates**: Only 8000 Hz and 16000 Hz are supported. The service validates the sample rate at initialization.
* **Supported languages**: Auto-detection (`language=None`), Bengali (bn-IN), Gujarati (gu-IN), Hindi (hi-IN), Kannada (kn-IN), Malayalam (ml-IN), Marathi (mr-IN), Tamil (ta-IN), Telugu (te-IN), Punjabi (pa-IN), Odia (or-IN), English (en-IN), Assamese (as-IN), Urdu (ur-IN), Nepali (ne-IN), Konkani (kok-IN), Kashmiri (ks-IN), Sindhi (sd-IN), Sanskrit (sa-IN), Santali (sat-IN), Manipuri (mni-IN), Bodo (brx-IN), Maithili (mai-IN), and Dogri (doi-IN).
* **Endpointing modes**:
  * `endpointing="vad"` (default): Sarvam's server-side VAD decides turn boundaries. The service proposes turn frames via `ProposedUserStartedSpeakingFrame` and `ProposedUserStoppedSpeakingFrame`.
  * `endpointing="manual"`: The pipeline drives turn boundaries via `VADUserStartedSpeakingFrame` and `VADUserStoppedSpeakingFrame`. Requires a VAD analyzer on the user aggregator.
* **VAD analyzer required**: A VAD analyzer is required in either endpointing mode. Under `vad` it times transcription latency; under `manual` it also marks the turn for Sarvam.
* **In-band configuration updates**: Settings can be updated mid-conversation with `STTUpdateSettingsFrame` without reconnecting. Connection-only values (`sample_rate`, `return_timestamps`, `keyterms`, `prefix_padding_ms`, `endpointing`) cannot be updated at runtime.
* **Stream types**: `fast` provides lowest latency, `balanced` provides moderate latency with better quality, and `simulated` is for testing. The stream type controls server-side flush cadence; the client always sends audio in 50ms chunks.
* **Reconnection**: A dropped connection is reopened in the background unless `reconnect_on_error=False`; audio that arrives meanwhile isn't transcribed. An utterance cut short by the drop ends with its latest partial transcript, and speech after the reconnect starts a new one (under `endpointing="manual"`, an open turn is resent as `speech_start`). A setting Sarvam rejects, such as an unknown model or language, and a fatal `error` event for an invalid API key or a model the account can't use, raise a permanent error instead of a retry; a rate limit or exhausted credits is still retried. After three consecutive connections fail to be confirmed with `session.begin`, the service stops reconnecting, so a [`ServiceSwitcher`](https://docs.pipecat.ai/api-reference/server/utilities/service-switchers/service-switcher) moves to its next service.

### SarvamHttpSTTService

* **Supported models**: `saaras:v3` and `saaras:v4`. The default is `saaras:v4`.
* **VAD required**: The service transcribes each speech segment that Pipecat's VAD detects, so the pipeline needs a VAD analyzer.
* **Segment length**: The REST API accepts at most 30 seconds of audio per request. A longer segment is sent as consecutive 30-second pieces, and their transcripts are joined into one `TranscriptionFrame`. A word spoken across a piece boundary may be transcribed less accurately.

## Event Handlers

`SarvamRealtimeSTTService` supports the standard [service connection events](https://docs.pipecat.ai/api-reference/server/events/service-events.md) (`on_connected`, `on_disconnected`, `on_connection_error`).

`SarvamSTTService` provides these events only when constructed with `settings=SarvamSTTService.Settings(vad_signals=True)`:

| Event | Description |
| - | - |
| `on_speech_started` | Sarvam's VAD detected the start of speech |
| `on_speech_stopped` | Sarvam's VAD detected the end of speech |
| `on_utterance_end` | A transcript message arrived from Sarvam |

```python theme={null}
@stt.event_handler("on_speech_started")
async def on_speech_started(service):
    print("User started speaking")

@stt.event_handler("on_utterance_end")
async def on_utterance_end(service):
    print("Utterance ended")
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
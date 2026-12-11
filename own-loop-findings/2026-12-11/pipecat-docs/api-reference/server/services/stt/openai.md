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

# OpenAI Speech-to-Text

> STT with OpenAIRealtimeSTTService for live streaming and OpenAISTTService for segmented transcription of OpenAI speech models.

## Overview

OpenAI provides two STT service implementations:

* **`OpenAISTTService`** (HTTP) -- VAD-segmented speech recognition using OpenAI's transcription API, supporting GPT transcription and Whisper models.
* **`OpenAIRealtimeSTTService`** (WebSocket) -- Real-time streaming speech-to-text using OpenAI's Realtime API transcription sessions, with support for local VAD and server-side VAD modes.

> [card] [OpenAI STT API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.openai.stt.html)
>
> Pipecat's API methods for OpenAI STT integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-openai.py)
>
> Complete example with OpenAI ecosystem integration

> [card] [OpenAI Documentation](https://platform.openai.com/docs/api-reference/audio/createTranscription)
>
> Official OpenAI transcription documentation and features

> [card] [OpenAI Platform](https://platform.openai.com/api-keys)
>
> Access API keys and transcription models

## Installation

To use OpenAI services, install the required dependency:

```bash theme={null}
uv add "pipecat-ai[openai]"
```

## Prerequisites

### OpenAI Account Setup

Before using OpenAI STT services, you need:

1. **OpenAI Account**: Sign up at [OpenAI Platform](https://platform.openai.com/)
2. **API Key**: Generate an API key from your account dashboard
3. **Model Access**: Ensure access to GPT transcription and Whisper models

### Required Environment Variables

* `OPENAI_API_KEY`: Your OpenAI API key for authentication

## OpenAISTTService

Uses VAD-based audio segmentation with HTTP transcription requests. Records speech segments detected by local VAD and sends them to OpenAI's transcription API.

**model** `str` *deprecated* (default: gpt-transcribe)

Transcription model to use. Defaults to `"gpt-transcribe"`. *Deprecated in
v0.0.105. Use `settings=OpenAISTTService.Settings(...)` instead.*

**api\_key** `str` (default: None)

OpenAI API key. Falls back to the `OPENAI_API_KEY` environment variable.

**base\_url** `str` (default: None)

API base URL. Override for custom or proxied deployments.

**http\_client** `AsyncHTTPClient` (default: None)

Custom async HTTP client for API requests, e.g. one with a longer request
timeout. Prefer `openai.DefaultAsyncHttpxClient`, which keeps the SDK's
connection limits and redirect handling; a bare client uses its own defaults
instead. The SDK's HTTP client family follows the installed `openai` version,
so build any `Timeout` you pass it from that same family. Defaults to `None`,
which lets the SDK build its own client.

**language** `Language` *deprecated* (default: Language.EN)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=OpenAISTTService.Settings(...)` instead.

**prompt** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=OpenAISTTService.Settings(...)` instead.

**temperature** `float` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=OpenAISTTService.Settings(...)` instead.

**settings** `OpenAISTTService.Settings` (default: None)

Runtime-configurable settings for the STT service. See [Settings](#settings)
below.

**ttfs\_p99\_latency** `float` (default: OPENAI\_TTFS\_P99)

P99 latency from speech end to final transcript in seconds. Override for your
deployment.

**include\_prob\_metrics** `bool` (default: False)

Request log probabilities with each transcription, returned in the
`TranscriptionFrame`'s `result`: per-token for GPT transcription models,
per-segment for Whisper models. Diarization models support neither, so the
service logs a warning and requests none.

**push\_empty\_transcripts** `bool` (default: False)

If true, allow empty `TranscriptionFrame` frames to be pushed downstream
instead of discarding them. This is intended for situations where VAD fires
even though the user did not speak. In these cases, it is useful to know that
nothing was transcribed so that the agent can resume speaking, instead of
waiting longer for a transcription.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `OpenAISTTService.Settings(...)`. These can be updated mid-conversation with `STTUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"gpt-transcribe"` | Transcription model to use. *(Inherited from base STT settings.)* |
| `language` | `Language \| str` | `Language.EN` | Language of the audio input. *(Inherited from base STT settings.)* |
| `prompt` | `str` | `None` | Optional text to guide the model's style or continue a previous segment. |
| `temperature` | `float` | `None` | Sampling temperature between 0 and 1. |
| `keywords` | `list[str]` | `None` | Words or phrases that guide transcription of the input audio, such as product names or acronyms. Supported by `"gpt-transcribe"`. |
| `speaker_format` | `str \| None` | `None` | Format string for diarized speaker runs. Use `{speaker}` for the speaker label, `{speaker_number}` for the speaker's order of first appearance (`1`, `2`, ...), and `{text}` for the transcript text, e.g. `"{speaker}: {text}"`. If `None`, the text is not modified. |

### Usage

```python theme={null}
import os

from pipecat.services.openai.stt import OpenAISTTService

stt = OpenAISTTService(
    api_key=os.getenv("OPENAI_API_KEY"),
    settings=OpenAISTTService.Settings(
        model="gpt-transcribe",
    ),
)
```

### Notes

* **Segmented transcription**: Processes complete audio segments (after VAD detects silence) via HTTP. Only produces final transcriptions, not interim results.
* **Speaker diarization**: With a diarization model such as `"gpt-4o-transcribe-diarize"`, each contiguous speaker run of a segment is pushed as its own frame, with OpenAI's speaker label (e.g. `"A"`) in `speaker.label`.
* Does not have WebSocket connection events since it uses per-request HTTP calls.
* **Multilingual support**: Whisper and GPT transcription models support many languages. The default is `Language.EN` (English). This service requires a language: with `language=None` in settings, every transcription fails with an `ErrorFrame`.

## OpenAIRealtimeSTTService

Real-time streaming speech-to-text using OpenAI's Realtime API WebSocket transcription sessions. Audio is streamed continuously over a WebSocket connection for lower latency compared to HTTP-based transcription.

**api\_key** `str` *required*

OpenAI API key for authentication.

**model** `str` *deprecated* (default: gpt-realtime-whisper)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=OpenAIRealtimeSTTService.Settings(...)` instead.

**base\_url** `str` (default: wss\://api.openai.com/v1/realtime)

WebSocket base URL for the Realtime API.

**language** `Language` *deprecated* (default: Language.EN)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=OpenAIRealtimeSTTService.Settings(...)` instead.

**prompt** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=OpenAIRealtimeSTTService.Settings(...)` instead.

**settings** `OpenAIRealtimeSTTService.Settings` (default: None)

Runtime-configurable settings for the Realtime STT service. See
[Settings](#settings-2) below.

**turn\_detection** `dict | Literal[False]` (default: False)

Server-side VAD configuration. Defaults to `False` (disabled), which relies on a local VAD processor in the pipeline. Pass a dict to enable it: at minimum `{"type": "server_vad"}`, optionally with custom settings (e.g. `{"type": "server_vad", "threshold": 0.5}`). Requires a model that supports turn detection: `gpt-transcribe` does, the default `gpt-realtime-whisper` does not. `None` omits the field entirely, leaving the session's own default in place; the service then behaves as in server-side VAD mode and doesn't commit audio on local VAD events.

**noise\_reduction** `str` *deprecated* (default: None)

*Deprecated since 0.0.106, removed in 2.0.0.* Use
`settings=OpenAIRealtimeSTTService.Settings(noise_reduction=...)` instead.

**should\_interrupt** `bool` (default: True)

Whether to interrupt bot output when speech is detected by server-side VAD.
Only applies when turn detection is enabled. See [User Turn
Strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md#externaluserturnstrategies)
if you pass your own `user_turn_strategies`.

**ttfs\_p99\_latency** `float` (default: OPENAI\_REALTIME\_TTFS\_P99)

P99 latency from speech end to final transcript in seconds. Override for your
deployment.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `OpenAIRealtimeSTTService.Settings(...)`. These can be updated mid-conversation with `STTUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"gpt-realtime-whisper"` | Transcription model to use. *(Inherited from base STT settings.)* |
| `language` | `Language \| str` | `Language.EN` | Language of the audio input. *(Inherited from base STT settings.)* |
| `prompt` | `str` | `None` | Optional prompt text to guide transcription style or keyword hints. Not supported by `"gpt-realtime-whisper"`: with that model, the service drops the prompt and logs a warning. |
| `noise_reduction` | `Literal["near_field", "far_field"]` | `None` | Noise reduction mode: `"near_field"` for close microphones, `"far_field"` for distant microphones, or `None` to disable. |
| `delay` | `Literal["minimal", "low", "medium", "high", "xhigh"]` | `None` | How long the model waits before emitting transcription text, trading latency for accuracy. Only supported by `"gpt-realtime-whisper"`. |

### Usage

#### With Local VAD

```python theme={null}
import os

from pipecat.services.openai.stt import OpenAIRealtimeSTTService

# Local VAD mode (default) - use with a VAD processor in the pipeline
stt = OpenAIRealtimeSTTService(
    api_key=os.getenv("OPENAI_API_KEY"),
    settings=OpenAIRealtimeSTTService.Settings(
        model="gpt-realtime-whisper",
        noise_reduction="near_field",
    ),
)
```

#### With Server-Side VAD

```python theme={null}
from pipecat.services.openai.stt import OpenAIRealtimeSTTService

# Server-side VAD mode - do NOT use a separate VAD processor
stt = OpenAIRealtimeSTTService(
    api_key=os.getenv("OPENAI_API_KEY"),
    turn_detection={"type": "server_vad"},
    settings=OpenAIRealtimeSTTService.Settings(
        model="gpt-transcribe",
    ),
)
```

### Notes

* **Local VAD vs Server-side VAD**: Defaults to local VAD mode (`turn_detection=False`), where a local VAD processor in the pipeline controls when audio is committed for transcription. Pass `turn_detection={"type": "server_vad"}` for server-side VAD, but do not use a separate VAD processor in the pipeline in that mode.
* **Turn management**: With server-side VAD enabled, the service proposes each turn boundary and automatically requests `ExternalUserTurnStrategies`, so you don't need to configure turn strategies manually. Those strategies resolve the proposals into `UserStartedSpeakingFrame` and `UserStoppedSpeakingFrame` and own the interruption. See [User Turn Strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md) for the interruption controls.
* **Automatic resampling**: Automatically resamples audio to 24 kHz as required by the Realtime API, regardless of the pipeline's sample rate.
* **Interim transcriptions**: Produces interim transcriptions via delta events for real-time feedback. Each `InterimTranscriptionFrame` carries only the text added since the previous one, not the transcript so far.
* **Model selection**: The default `"gpt-realtime-whisper"` model provides low-latency streaming transcription but supports neither the `prompt` parameter nor server-side turn detection. If you need prompt hints for keywords or style guidance, use `"gpt-transcribe"` or `"gpt-live-transcribe"` instead; for server-side VAD, use `"gpt-transcribe"`.
* **Multilingual support**: GPT transcription models support many languages. The default is `Language.EN` (English). Set `language=None` in settings to enable automatic language detection, which will transcribe whatever language the user speaks.

### Event Handlers

Supports the standard [service connection events](https://docs.pipecat.ai/api-reference/server/events/service-events.md):

| Event | Description |
| - | - |
| `on_connected` | Connected to OpenAI Realtime WebSocket |
| `on_disconnected` | Disconnected from OpenAI Realtime WebSocket |
| `on_connection_error` | OpenAI Realtime WebSocket connection error |

```python theme={null}
@stt.event_handler("on_connected")
async def on_connected(service):
    print("Connected to OpenAI Realtime STT")
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
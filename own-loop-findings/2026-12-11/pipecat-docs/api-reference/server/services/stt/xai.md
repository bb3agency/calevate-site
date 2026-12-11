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

# xAI Speech-to-Text

> XAISTTService streams real-time STT over xAI's WebSocket API with interim results, configurable endpointing, and multichannel audio.

## Overview

`XAISTTService` provides real-time speech-to-text transcription using xAI's WebSocket STT API with support for interim results, configurable endpointing, multichannel audio, and speaker diarization.

The service streams raw audio (PCM, μ-law, or A-law) to xAI's endpoint and emits interim and final transcription frames based on the server's `is_final` and `speech_final` flags. The connection is persistent: audio is streamed continuously and the server automatically detects utterance boundaries.

> [card] [xAI STT API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.xai.stt.html)
>
> Pipecat's API methods for xAI STT integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/transcription/transcription-xai.py)
>
> Complete transcription example with xAI STT

> [card] [Voice Agent Example](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-xai.py)
>
> Full voice agent with xAI STT, LLM, and TTS

> [card] [xAI Documentation](https://docs.x.ai/developers/rest-api-reference/inference/voice)
>
> Official xAI voice API documentation

## Installation

To use xAI STT services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[xai]"
```

## Prerequisites

### xAI Account Setup

Before using xAI STT services, you need:

1. **xAI Account**: Sign up at [xAI](https://x.ai/)
2. **API Key**: Generate an API key from your account dashboard
3. **Language Selection**: Choose from 16 supported languages

### Required Environment Variables

* `XAI_API_KEY`: Your xAI API key for authentication

## Configuration

### XAISTTService

**api\_key** `str` *required*

xAI API key for authentication (used as Bearer token for the WebSocket
handshake).

**ws\_url** `str` (default: wss\://api.x.ai/v1/stt)

WebSocket endpoint URL for xAI STT.

**sample\_rate** `int | None` (default: None)

Audio sample rate in Hz. Supported values: 8000, 16000, 22050, 24000, 44100,
48000\. If None, uses the input sample rate from the start frame.

**encoding** `str` (default: pcm)

Audio encoding format. One of `"pcm"` (signed 16-bit LE), `"mulaw"`, `"alaw"`,
or `"opus"`.

**settings** `XAISTTService.Settings` (default: None)

Runtime-configurable settings for the STT service. See [Settings](#settings)
below.

**ttfs\_p99\_latency** `float` (default: XAI\_TTFS\_P99)

P99 latency from speech end to final transcript in seconds. Override for your
deployment. See [stt-benchmark](https://github.com/pipecat-ai/stt-benchmark).

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `XAISTTService.Settings(...)`. These can be updated mid-conversation with `STTUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"grok-voice-transcribe-2.0"` | xAI model to use for transcription. *(Inherited from base STT settings.)* |
| `language` | `Language \| str` | `Language.EN` | Recognition language. Supports: AR, BN, DE, EN, ES, FR, HI, ID, IT, JA, KO, PT, RU, TR, VI, ZH. *(Inherited from base STT settings.)* |
| `interim_results` | `bool` | `True` | When True, partial transcripts are emitted approximately every 500ms. |
| `endpointing` | `int \| None` | `None` | Silence duration in milliseconds that triggers the speech-final event carrying the utterance's `TranscriptionFrame`. Range 0-5000. Server default is 400ms. |
| `multichannel` | `bool \| None` | `None` | When True, transcribes each interleaved channel independently. Requires `channels` >= 2. |
| `channels` | `int \| None` | `None` | Number of interleaved channels (2-8). Required when `multichannel` is True. |
| `diarize` | `bool \| None` | `None` | When True, the server attaches a `speaker` field to each word identifying the detected speaker. Each contiguous speaker run of a final transcript is pushed as its own frame, with that speaker in `speaker.label`. Interim transcripts have no `speaker`. |
| `speaker_format` | `str \| None` | `None` | Format string for diarized speaker runs. Use `{speaker}` for the speaker label, `{speaker_number}` for the speaker's order of first appearance (`1`, `2`, ...), and `{text}` for the transcript text, e.g. `"{speaker}: {text}"`. If `None`, the text is not modified. Updating it at runtime does not reconnect. |
| `keyterm` | `list[str] \| None` | `None` | Terms to bias recognition towards, such as product or proper names. Up to 100 terms of 50 characters each. |
| `filler_words` | `bool \| None` | `None` | When True, transcripts keep disfluencies such as "uh" and "um" instead of dropping them. |
| `vad_threshold` | `float \| None` | `None` | Speech probability, 0.0-1.0, above which audio is sent for transcription. When None, the server default applies; lower it for quiet or noisy speech. |
| `smart_turn` | `float \| None` | `None` | Confidence threshold, 0.0-1.0, for the server's semantic end-of-turn detection. When set, `speech_final` follows the detected turn rather than the `endpointing` silence timer. |
| `smart_turn_timeout` | `int \| None` | `None` | Milliseconds, 1-5000, after which the server marks the turn final even if end-of-turn detection has not fired. |

## Usage

### Basic Setup

```python theme={null}
import os
from pipecat.services.xai.stt import XAISTTService

stt = XAISTTService(
    api_key=os.getenv("XAI_API_KEY"),
)
```

### With Custom Settings

```python theme={null}
import os
from pipecat.services.xai.stt import XAISTTService
from pipecat.transcriptions.language import Language

stt = XAISTTService(
    api_key=os.getenv("XAI_API_KEY"),
    sample_rate=24000,
    settings=XAISTTService.Settings(
        language=Language.ES,
        interim_results=True,
        endpointing=1000,
        diarize=True,
    ),
)
```

### With Multichannel Audio

```python theme={null}
import os
from pipecat.services.xai.stt import XAISTTService

stt = XAISTTService(
    api_key=os.getenv("XAI_API_KEY"),
    settings=XAISTTService.Settings(
        multichannel=True,
        channels=2,
    ),
)
```

## Notes

* **Connection management**: The WebSocket connection is persistent and automatically reconnects if it drops mid-session. Audio is streamed continuously and the server emits `transcript.partial` events with `is_final` and `speech_final` flags. Interim results (`is_final=false`) and chunk finals (`is_final=true, speech_final=false`) are pushed as `InterimTranscriptionFrame`. Only the utterance final (`speech_final=true`) is pushed as `TranscriptionFrame`, because it restates the entire utterance, including the text of every earlier chunk final.
* **Language support**: xAI STT accepts two-letter language codes. When set, the server applies Inverse Text Normalization for improved accuracy.
* **Audio encoding**: Supports PCM (signed 16-bit LE), μ-law, A-law, and Opus encoding formats. PCM is recommended for best quality.
* **Settings updates**: Changing settings other than `speaker_format` requires reconnecting to the WebSocket. The service automatically handles disconnect and reconnect when settings are updated via `STTUpdateSettingsFrame`.

## Event Handlers

xAI STT supports the standard [service connection events](https://docs.pipecat.ai/api-reference/server/events/service-events.md):

| Event | Description |
| - | - |
| `on_connected` | Connected to xAI WebSocket |
| `on_disconnected` | Disconnected from xAI WebSocket |

```python theme={null}
@stt.event_handler("on_connected")
async def on_connected(service):
    print("Connected to xAI STT")

@stt.event_handler("on_disconnected")
async def on_disconnected(service):
    print("Disconnected from xAI STT")
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
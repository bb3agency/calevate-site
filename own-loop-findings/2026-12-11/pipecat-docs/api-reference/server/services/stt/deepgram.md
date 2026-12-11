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

# Deepgram Speech-to-Text

> STT with DeepgramSTTService, DeepgramSegmentedSTTService, and DeepgramFluxSTTService: Nova streaming and pre-recorded transcription, Flux turn detection, and SageMaker variants.

## Overview

Deepgram provides five STT service implementations:

* `DeepgramSTTService` for real-time speech recognition using Deepgram's standard WebSocket API with support for interim results, language detection, and voice activity detection (VAD)
* `DeepgramSegmentedSTTService` for transcribing each speech segment with one request to Deepgram's pre-recorded API, using VAD to find segment boundaries; transcripts are final only, with no interim results
* `DeepgramFluxSTTService` for advanced conversational AI with Flux capabilities including intelligent turn detection, eager end-of-turn events, multilingual support (with `flux-general-multi` model), and enhanced speech processing for improved response timing
* `DeepgramSageMakerSTTService` for real-time speech recognition using Deepgram Nova models deployed on AWS SageMaker endpoints via HTTP/2 bidirectional streaming
* `DeepgramFluxSageMakerSTTService` for advanced conversational AI using Deepgram Flux models deployed on AWS SageMaker endpoints with native turn detection and low-latency streaming

> [card] [Deepgram STT API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.deepgram.stt.html)
>
> Pipecat's API methods for standard Deepgram STT

> [card] [Deepgram Flux API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.deepgram.flux.stt.html)
>
> Pipecat's API methods for Deepgram Flux STT

> [card] [Standard STT Example](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-deepgram.py)
>
> Complete example with standard Deepgram STT

> [card] [Segmented STT Example](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-deepgram-http.py)
>
> Complete example with Deepgram's pre-recorded API

> [card] [Flux STT Example](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-deepgram-flux.py)
>
> Complete example with Deepgram Flux STT

> [card] [SageMaker Example](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-deepgram-sagemaker.py)
>
> Complete example with Deepgram Nova on SageMaker

> [card] [Flux SageMaker Example](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-deepgram-flux-sagemaker.py)
>
> Complete example with Deepgram Flux on SageMaker

> [card] [Deepgram Documentation](https://developers.deepgram.com/docs/pre-recorded-audio)
>
> Official Deepgram documentation and features

> [card] [Deepgram Console](https://console.deepgram.com/signup?jump=keys)
>
> Access API keys and transcription models

## Installation

To use Deepgram STT services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[deepgram]"
```

For the SageMaker variant, install both the Deepgram and SageMaker dependencies. The `sagemaker` extra requires Python 3.12 or later:

```bash theme={null}
uv add "pipecat-ai[deepgram,sagemaker]"
```

## Prerequisites

### Deepgram Account Setup

Before using `DeepgramSTTService` or `DeepgramFluxSTTService`, you need:

1. **Deepgram Account**: Sign up at [Deepgram Console](https://console.deepgram.com/signup?jump=keys)
2. **API Key**: Generate an API key from your console dashboard
3. **Model Selection**: Choose from available transcription models and features

### Required Environment Variables

* `DEEPGRAM_API_KEY`: Your Deepgram API key for authentication

### AWS SageMaker Setup

Before using `DeepgramSageMakerSTTService` or `DeepgramFluxSageMakerSTTService`, you need:

1. **AWS Account**: With credentials configured (via environment variables, AWS CLI, or instance metadata)
2. **SageMaker Endpoint**: A deployed SageMaker endpoint with a [Deepgram model](https://developers.deepgram.com/docs/deploy-amazon-sagemaker) (Nova for standard service, Flux for advanced turn detection)
3. **Deepgram SDK**: `DeepgramSageMakerSTTService` requires the `deepgram` extra; `DeepgramFluxSageMakerSTTService` does not

## DeepgramSTTService

**api\_key** `str` *required*

Deepgram API key for authentication.

**base\_url** `str` (default: "")

Custom Deepgram API base URL. Leave empty for the default endpoint. Supports
`wss://`, `https://`, `ws://`, `http://`, or bare hostname (defaults to
secure). Preserves the specified scheme, useful for air-gapped or private
deployments that don't use TLS.

**encoding** `str` (default: linear16)

Audio encoding format.

**channels** `int` (default: 1)

Number of audio channels.

**multichannel** `bool` (default: False)

Transcribe each audio channel independently.

**sample\_rate** `int` (default: None)

Audio sample rate in Hz. When `None`, uses the pipeline's configured sample
rate.

**callback** `str` (default: None)

Callback URL for async transcription delivery.

**callback\_method** `str` (default: None)

HTTP method for the callback (`"GET"` or `"POST"`).

**tag** `Any` (default: None)

Custom billing tag.

**mip\_opt\_out** `bool` (default: None)

Opt out of the Deepgram Model Improvement Program.

**live\_options** `LiveOptions` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=DeepgramSTTService.Settings(...)` for runtime-updatable fields and
direct constructor parameters for connection-level config instead.

**settings** `DeepgramSTTService.Settings` (default: None)

Runtime-configurable settings for the STT service. See [Settings](#settings)
below.

**addons** `Dict` (default: None)

Additional Deepgram features to enable.

**ttfs\_p99\_latency** `float` (default: DEEPGRAM\_TTFS\_P99)

P99 latency from speech end to final transcript in seconds. Override for your
deployment.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `DeepgramSTTService.Settings(...)`. These can be updated mid-conversation with `STTUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"nova-3-general"` | Deepgram model to use. *(Inherited from base STT settings.)* |
| `language` | `Language \| str` | `Language.EN` | Recognition language. *(Inherited from base STT settings.)* |
| `detect_entities` | `bool` | `False` | Enable named entity detection. |
| `diarize` | `bool` | `False` | Enable speaker diarization. Each contiguous speaker run of a final result is pushed as its own frame, with Deepgram's speaker number (`"0"`, `"1"`, ...) in `speaker.label`. Interim results have no `speaker`. |
| `dictation` | `bool` | `False` | Enable dictation mode (converts commands to punctuation). |
| `endpointing` | `int \| bool` | `None` | Endpointing sensitivity in ms, or `False` to disable. |
| `interim_results` | `bool` | `True` | Stream partial recognition results. |
| `keyterm` | `str \| list` | `None` | Keyterms to boost recognition accuracy. |
| `keywords` | `str \| list` | `None` | Keywords to boost (str or list of str). |
| `language_hint` | `str \| list` | `None` | BCP-47 language tag, or list of tags, biasing language detection on Nova-3 multilingual. Deepgram ignores it unless `model="nova-3"` and `language="multi"`, and rejects a tag the multilingual model doesn't cover. Requires deepgram-sdk 7.15.0 or later. |
| `numerals` | `bool` | `False` | Convert spoken numbers to numerals. |
| `profanity_filter` | `bool \| None` | `None` | Filter profanity from transcripts. `None` is not sent, so Deepgram's default applies. |
| `punctuate` | `bool` | `True` | Add punctuation to transcripts. |
| `redact` | `str \| list` | `None` | Redact sensitive information. |
| `redact_usage` | `bool \| None` | `None` | Store `keyterm`, `keywords`, `replace`, `search`, and `extra` as `[REDACTED]` in Deepgram's usage records. Transcription and the response are unaffected. Requires deepgram-sdk 7.19.0 or later. |
| `replace` | `str \| list` | `None` | Word replacement rules. |
| `search` | `str \| list` | `None` | Search terms to highlight. |
| `smart_format` | `bool` | `False` | Apply smart formatting to transcripts. |
| `utterance_end_ms` | `int` | `None` | Silence duration in ms before an utterance-end event. |
| `speaker_format` | `str \| None` | `None` | Format string for diarized speaker runs. Use `{speaker}` for the speaker label, `{speaker_number}` for the speaker's order of first appearance (`1`, `2`, ...), and `{text}` for the transcript text, e.g. `"{speaker}: {text}"`. If `None`, the text is not modified. Updating it at runtime does not reconnect. |
| `version` | `str` | `None` | Model version to transcribe with, e.g. `"2021-03-17.0"` for a dated standard-model version or a custom model's version id. `None` leaves Deepgram on `"latest"`. |

### Usage

```python theme={null}
import os

from pipecat.services.deepgram.stt import DeepgramSTTService

stt = DeepgramSTTService(
    api_key=os.getenv("DEEPGRAM_API_KEY"),
)
```

#### With Custom Settings

```python theme={null}
from pipecat.services.deepgram.stt import DeepgramSTTService

stt = DeepgramSTTService(
    api_key=os.getenv("DEEPGRAM_API_KEY"),
    settings=DeepgramSTTService.Settings(
        model="nova-3-general",
        language="es",
        punctuate=True,
        smart_format=True,
    ),
)
```

### Notes

* **Finalize on VAD stop**: When the pipeline's VAD detects the user has stopped speaking, the service sends a [finalize](https://developers.deepgram.com/docs/finalize) request to Deepgram for faster final transcript delivery.
* **Multilingual support**: Deepgram Nova models support many languages. The default is `Language.EN` (English). Set `language="multi"` in settings to enable multilingual transcription, which will detect and transcribe multiple languages within the same audio stream.
* **Reconnection limit**: After three consecutive attempts fail to produce a connection that stays up, the service stops reconnecting and reports itself unable to do its job, so a [`ServiceSwitcher`](https://docs.pipecat.ai/api-reference/server/composite-services/service-switcher) moves off it. See [Error Handling](https://docs.pipecat.ai/pipecat/fundamentals/error-handling.md).
* **Runtime settings updates**: Changing settings other than `speaker_format` via `STTUpdateSettingsFrame` triggers a reconnection with the new parameters. To avoid audio loss, reconnection is deferred until the current user turn ends (i.e., until `UserStoppedSpeakingFrame` is received). Audio frames arriving during the reconnect are buffered and replayed once the new connection is ready.

### Event Handlers

Fires the [`on_connection_error`](https://docs.pipecat.ai/api-reference/server/events/service-events#on_connection_error) service event when a reconnect after a settings update fails.

## DeepgramSegmentedSTTService

Transcribes each speech segment with one request to Deepgram's pre-recorded API (`POST /v1/listen`) instead of streaming over a WebSocket. It inherits from `SegmentedSTTService`, so it relies on VAD to buffer each utterance. Transcripts are final only; there are no interim results.

**api\_key** `str` *required*

Deepgram API key for authentication.

**aiohttp\_session** `aiohttp.ClientSession` *required*

aiohttp session used for HTTP requests.

**base\_url** `str` (default: "[https://api.deepgram.com](https://api.deepgram.com)")

Base URL for the Deepgram API. Override for a regional endpoint (e.g.
`https://api.eu.deepgram.com`) or a self-hosted deployment.

**sample\_rate** `int` (default: None)

Audio sample rate in Hz. When `None`, uses the pipeline's configured sample
rate.

**tag** `str | list[str]` (default: None)

Custom billing tag.

**mip\_opt\_out** `bool` (default: None)

Opt out of the Deepgram Model Improvement Program.

**settings** `DeepgramSegmentedSTTService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings-2) below.

**ttfs\_p99\_latency** `float` (default: DEEPGRAM\_SEGMENTED\_TTFS\_P99)

P99 latency from speech end to final transcript in seconds. Override for your
deployment.

### Settings

Passed via the `settings` constructor argument using `DeepgramSegmentedSTTService.Settings(...)`. Settings are read for every request, so an update made with `STTUpdateSettingsFrame` applies from the next segment without reconnecting. Each setting is sent as the Deepgram query parameter of the same name, except `diarize` and `speaker_format`; `None` leaves a parameter out. Any other pre-recorded query parameter can be passed through `extra`.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"nova-3-general"` | Deepgram model to use. *(Inherited from base STT settings.)* |
| `language` | `Language \| str` | `Language.EN` | Recognition language. *(Inherited from base STT settings.)* |
| `detect_entities` | `bool` | `False` | Enable named entity detection. |
| `detect_language` | `bool` | `False` | Detect the spoken language and transcribe in it, overriding `language`. The detected language is reported on the transcript. |
| `diarize` | `bool` | `False` | Enable speaker diarization. Each contiguous speaker run is pushed as its own frame, with Deepgram's speaker number (`"0"`, `"1"`, ...) in `speaker.label`. |
| `diarize_model` | `str` | `"latest"` | Diarization model that `diarize` turns on: `"latest"` or a version such as `"v2"`. Sent only when `diarize` is `True`. |
| `dictation` | `bool` | `False` | Enable dictation mode (converts commands to punctuation). |
| `filler_words` | `bool` | `False` | Include filler words such as "uh" and "um". |
| `keyterm` | `str \| list` | `None` | Keyterms to boost recognition accuracy. |
| `keywords` | `str \| list` | `None` | Keywords to boost. |
| `language_hint` | `str \| list` | `None` | BCP-47 language tag, or list of tags, biasing language detection on Nova-3 multilingual. Deepgram ignores it unless `model="nova-3"` and `language="multi"`. |
| `numerals` | `bool` | `False` | Convert spoken numbers to numerals. |
| `profanity_filter` | `bool \| None` | `None` | Filter profanity from transcripts. |
| `punctuate` | `bool` | `True` | Add punctuation to transcripts. |
| `redact` | `str \| list` | `None` | Redact sensitive information. |
| `redact_usage` | `bool \| None` | `None` | Store `keyterm`, `keywords`, `replace`, `search`, `extra`, `custom_topic`, and `custom_intent` as `[REDACTED]` in Deepgram's usage records. Transcription and the response are unaffected. |
| `replace` | `str \| list` | `None` | Word replacement rules. |
| `search` | `str \| list` | `None` | Search terms to highlight. |
| `smart_format` | `bool` | `False` | Apply smart formatting to transcripts. |
| `speaker_format` | `str \| None` | `None` | Format string for diarized speaker runs. Use `{speaker}`, `{speaker_number}`, and `{text}`, e.g. `"{speaker}: {text}"`. If `None`, the text is not modified. |
| `version` | `str` | `None` | Model version to transcribe with. `None` leaves Deepgram on `"latest"`. |

### Usage

```python theme={null}
import aiohttp

from pipecat.services.deepgram.stt import DeepgramSegmentedSTTService

async with aiohttp.ClientSession() as session:
    stt = DeepgramSegmentedSTTService(
        api_key=os.getenv("DEEPGRAM_API_KEY"),
        aiohttp_session=session,
        settings=DeepgramSegmentedSTTService.Settings(
            model="nova-3-general",
            smart_format=True,
        ),
    )
```

## DeepgramFluxSTTService

> [!NOTE]
>
> Deepgram Flux provides its own user turn start and end detection and
> automatically requests `ExternalUserTurnStrategies` at start, so you don't
> need to configure turn strategies manually. Pass your own
> `user_turn_strategies` only to override the service's recommendation. See
> [User Turn
> Strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md)
> for more details.

**api\_key** `str` *required*

Deepgram API key for authentication.

**url** `str` (default: wss\://api.deepgram.com/v2/listen)

WebSocket URL for the Deepgram Flux API. Defaults to Deepgram's Flux endpoint.

**sample\_rate** `int` (default: None)

Audio sample rate in Hz. When `None`, uses the pipeline's configured sample
rate.

**model** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=DeepgramFluxSTTService.Settings(...)` instead.

**mip\_opt\_out** `bool` (default: None)

Opt out of the Deepgram Model Improvement Program.

**flux\_encoding** `str` (default: linear16)

Audio encoding format required by the Flux API. Must be `"linear16"`.

**tag** `list` (default: None)

Tags to label requests for identification during usage reporting.

**params** `InputParams` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=DeepgramFluxSTTService.Settings(...)` instead.

**settings** `DeepgramFluxSTTService.Settings` (default: None)

Configuration settings for the Flux API. See [Settings](#settings-3) below.

**should\_interrupt** `bool` (default: True)

Whether the bot should be interrupted when Flux detects user speech. See [User
Turn
Strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md#externaluserturnstrategies)
if you pass your own `user_turn_strategies`. Ignored with
`vad_force_turn_endpoint=True`.

**vad\_force\_turn\_endpoint** `bool` (default: False)

Whether the pipeline's user turn strategies decide when user turns end,
instead of Flux. Each `VADUserStoppedSpeakingFrame` then asks Flux to finalize
the audio sent so far, so a VAD analyzer is required. The service recommends
no turn strategies in this mode. Can't be combined with
`enable_eager_end_of_turn`; setting both raises `ValueError`.

**watchdog\_min\_timeout** `float` (default: 0.5)

Minimum silence duration in seconds before the watchdog sends silence to
prevent dangling turns. The actual threshold is `max(chunk_duration * 2,
    watchdog_min_timeout)`, adapting automatically to the audio chunk size in use.

**enable\_eager\_end\_of\_turn** `bool` (default: False)

Whether to answer Flux's predicted end of turn ahead of the committed one, so
the gap between the two is spent generating a response rather than waiting.
The response is held until the turn is confirmed, and discarded if the user
resumes speaking or the committed transcript differs from the predicted one.
Requests `EagerUserTurnStrategies` in place of `ExternalUserTurnStrategies`
when enabled. See [User Turn
Strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md#eageruserturnstrategies).

**eager\_match\_policy** `EagerMatchPolicy | None` (default: None)

Decides whether the committed transcript is close enough to the predicted one
to keep the response, when `enable_eager_end_of_turn` is on. `None` uses
`NormalizedMatch()`. Passed to the recommended `EagerUserTurnStrategies`, so
it has no effect if you pass your own `user_turn_strategies`, unless
`stop_merge_mode=MergeMode.EXTEND` adds them to the service's. See [User Turn
Strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md#eageruserturnstrategies).

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `DeepgramFluxSTTService.Settings(...)`. These can be updated mid-conversation with `STTUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description | Update behavior |
| - | - | - | - | - |
| `model` | `str` | `"flux-general-en"` | Deepgram Flux model to use. *(Inherited from base STT settings.)* | reconnect |
| `language` | `Language \| str` | `None` | Not sent to Flux. Use `model="flux-general-multi"` with `language_hints` to choose languages. *(Inherited from base STT settings.)* | |
| `eager_eot_threshold` | `float` | `None` | Confidence at which Flux sends an EagerEndOfTurn prediction. Lower values predict earlier and are withdrawn more often. `None` sends no predictions; `enable_eager_end_of_turn=True` sets it to `0.5`. | configure |
| `eot_threshold` | `float` | `None` | End-of-turn confidence threshold (default 0.7). Lower = faster turn endings. | configure |
| `eot_timeout_ms` | `int` | `None` | Time in ms after speech to finish a turn regardless of confidence (default 5000). | configure |
| `keyterm` | `list` | `[]` | Key terms to boost recognition accuracy for specialized terminology. | configure |
| `min_confidence` | `float` | `None` | Minimum average confidence required to produce a `TranscriptionFrame`. | local |
| `numerals` | `bool` | `None` | Convert spoken numbers to numeral form (e.g. "twenty three" → "23"). | configure |
| `profanity_filter` | `bool` | `None` | Mask recognized profanity in the transcript. | configure |
| `redact` | `str` | `None` | Remove sensitive numbers from the transcript: `"numbers"` or `"aggressive_numbers"`. | reconnect |
| `redact_usage` | `bool` | `None` | Store keyterms as `[REDACTED]` in Deepgram's usage records. Turning it on applies to the live connection; turning it off reconnects, since Flux keeps it on for the rest of a connection. | configure (on), reconnect (off) |
| `language_hints` | `list[Language]` | `None` | Languages to bias transcription toward. Only honored by `flux-general-multi`. Empty list clears hints; `None` means auto-detect. | configure |

> [!NOTE]
>
> **configure**: Updated via `Configure` message over the existing connection
> without reconnecting. **reconnect**: Applied by reconnecting (waits until the
> user stops speaking to avoid audio loss). **local**: Applied immediately
> without connection changes.

### Usage

```python theme={null}
from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService

stt = DeepgramFluxSTTService(
    api_key=os.getenv("DEEPGRAM_API_KEY"),
)
```

#### With EagerEndOfTurn

```python theme={null}
from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService

stt = DeepgramFluxSTTService(
    api_key=os.getenv("DEEPGRAM_API_KEY"),
    enable_eager_end_of_turn=True,
    settings=DeepgramFluxSTTService.Settings(
        eager_eot_threshold=0.5,
        eot_threshold=0.8,
        keyterm=["Pipecat", "Deepgram"],
    ),
)
```

#### Multilingual Support

```python theme={null}
from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService
from pipecat.transcriptions.language import Language

# Use flux-general-multi with language hints
stt = DeepgramFluxSTTService(
    api_key=os.getenv("DEEPGRAM_API_KEY"),
    settings=DeepgramFluxSTTService.Settings(
        model="flux-general-multi",
        language_hints=[Language.EN, Language.ES, Language.FR],
    ),
)
```

#### Updating Settings Mid-Stream

The `keyterm`, `eot_threshold`, `eager_eot_threshold`, `eot_timeout_ms`, `profanity_filter`, and `language_hints` settings can be updated on-the-fly using `STTUpdateSettingsFrame`:

```python theme={null}
from pipecat.frames.frames import STTUpdateSettingsFrame
from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService
from pipecat.transcriptions.language import Language

# During pipeline execution, update settings without reconnecting
await worker.queue_frame(
    STTUpdateSettingsFrame(
        delta=DeepgramFluxSTTService.Settings(
            eot_threshold=0.8,
            keyterm=["Pipecat", "Deepgram"],
        )
    )
)

# Detect-then-lock: narrow language hints mid-stream
await worker.queue_frame(
    STTUpdateSettingsFrame(
        delta=DeepgramFluxSTTService.Settings(
            language_hints=[Language.ES],
        )
    )
)
```

This sends a `Configure` message to Deepgram over the existing WebSocket connection, allowing you to adjust turn detection behavior, key terms, and language hints without interrupting the conversation.

### Notes

* **Turn management**: Flux provides its own turn detection via `StartOfTurn`/`EndOfTurn` events. It proposes each turn boundary instead of pushing the turn frames itself, and automatically requests `ExternalUserTurnStrategies` at start (or `EagerUserTurnStrategies` when `enable_eager_end_of_turn` is on) to avoid conflicting VAD-based turn management. Those strategies resolve the proposals and own the interruption; see [User Turn Strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md) for the controls.
* **Pipeline turn detection**: With `vad_force_turn_endpoint=True`, Flux keeps transcribing but your `user_turn_strategies` (by default, VAD to start the turn and a local smart-turn analyzer to end it) decide when the user's turn ends. Each VAD stop sends Flux a `ForceEndTurn`, so several finalized transcripts can arrive in one user turn; the user aggregator joins them until the turn ends, and `on_end_of_turn` fires for each one. Set `eot_threshold=1.0` to stop Flux finalizing on its own confidence too. Call `force_end_turn()` to finalize on another signal, such as a push-to-talk release.
* **VAD is optional**: When Flux drives turn detection, a VAD (such as `SileroVADAnalyzer`, set with `LLMUserAggregatorParams(vad_analyzer=...)`) is not required for core functionality. Include one if you want useful STT metrics; omit it otherwise.
* **Reconnection**: When the connection drops, or the first connection fails, the service reconnects in the background; audio that arrives meanwhile isn't transcribed. A user turn in progress when the connection drops ends with the transcript received so far, and speech after the reconnect starts a new turn. After three consecutive attempts fail to produce a connection that stays up, the service reports itself unable to do its job, so a [`ServiceSwitcher`](https://docs.pipecat.ai/api-reference/server/composite-services/service-switcher) using `ServiceSwitcherStrategyFailover` moves to its next service.
* **Eager end of turn**: With `enable_eager_end_of_turn=True`, the service answers Flux's predicted end of turn (`EagerEndOfTurn` event) ahead of the committed one, pushing an `EagerTranscriptionFrame` that triggers a speculative inference. The response is held until the turn is confirmed, and discarded if the user resumes speaking (`TurnResumed` event) or the committed transcript differs from the eager one. Each Flux `Update` event pushes an `InterimTranscriptionFrame` holding the transcript of the turn so far, and also fires the `on_update` event.
* **Multilingual support**: Use the `flux-general-multi` model with `language_hints` to bias transcription toward specific languages (EN, ES, FR, DE, HI, RU, PT, JA, IT, NL). `TranscriptionFrame.language` reflects the detected language for each turn. Omit hints for auto-detection or pass a subset to bias toward expected languages.

### Event Handlers

Supports the standard [service connection events](https://docs.pipecat.ai/api-reference/server/events/service-events.md) (`on_connected`, `on_disconnected`, `on_connection_error`), plus turn-level events for more granular conversation tracking:

| Event | Description |
| - | - |
| `on_start_of_turn` | Start of a new turn detected |
| `on_turn_resumed` | A previously paused turn has resumed (only emitted when `eager_eot_threshold` is set) |
| `on_end_of_turn` | End of turn detected |
| `on_eager_end_of_turn` | Early end-of-turn prediction (only emitted when `eager_eot_threshold` is set) |
| `on_update` | Transcript updated |

```python theme={null}
@stt.event_handler("on_start_of_turn")
async def on_start_of_turn(service, transcript):
    print(f"Turn started: {transcript}")

@stt.event_handler("on_end_of_turn")
async def on_end_of_turn(service, transcript):
    print(f"Turn ended: {transcript}")

@stt.event_handler("on_eager_end_of_turn")
async def on_eager_end_of_turn(service, transcript):
    print(f"Early end-of-turn prediction: {transcript}")
```

Turn events receive `(service, transcript)` where `transcript` is the current transcript text. The `on_turn_resumed` event receives only `(service)`.

## DeepgramSageMakerSTTService

**endpoint\_name** `str` *required*

Name of the SageMaker endpoint with Deepgram model deployed.

**region** `str` *required*

AWS region where the SageMaker endpoint is deployed (e.g., `"us-east-2"`).

**encoding** `str` (default: linear16)

Audio encoding format.

**channels** `int` (default: 1)

Number of audio channels.

**multichannel** `bool` (default: False)

Transcribe each audio channel independently.

**sample\_rate** `int` (default: None)

Audio sample rate in Hz. When `None`, uses the pipeline's configured sample
rate.

**mip\_opt\_out** `bool` (default: None)

Opt out of the Deepgram Model Improvement Program.

**live\_options** `LiveOptions` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=DeepgramSageMakerSTTService.Settings(...)` instead.

**settings** `DeepgramSageMakerSTTService.Settings` (default: None)

Runtime-configurable settings for the STT service. See [Settings](#settings-4)
below.

**ttfs\_p99\_latency** `float` (default: DEEPGRAM\_SAGEMAKER\_TTFS\_P99)

P99 latency from speech end to final transcript in seconds. Override for your
deployment.

### Settings

Settings passed via the `settings` constructor argument using `DeepgramSageMakerSTTService.Settings(...)`. Changes sent with `STTUpdateSettingsFrame` aren't applied at runtime: the session keeps the settings it was opened with. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

The SageMaker service inherits all settings from `DeepgramSTTService.Settings`, except that `model` defaults to `"nova-3"`. See [DeepgramSTTService Settings](#settings) above for the full list. `keyterm`, `keywords`, `redact`, `replace`, and `search` each take a single string; list values aren't supported.

### Usage

```python theme={null}
from pipecat.services.deepgram.sagemaker.stt import DeepgramSageMakerSTTService

stt = DeepgramSageMakerSTTService(
    endpoint_name=os.getenv("SAGEMAKER_STT_ENDPOINT_NAME"),
    region=os.getenv("AWS_REGION"),
    settings=DeepgramSageMakerSTTService.Settings(
        model="nova-3",
        language="en",
        interim_results=True,
        punctuate=True,
    ),
)
```

### Notes

* **Finalize on VAD stop**: Like `DeepgramSTTService`, the SageMaker service sends a [finalize](https://developers.deepgram.com/docs/finalize) request when the pipeline's VAD detects the user has stopped speaking.
* **SageMaker deployment**: Requires a Deepgram model deployed to an AWS SageMaker endpoint. See the [Deepgram SageMaker deployment guide](https://developers.deepgram.com/docs/deploy-amazon-sagemaker) for setup instructions.
* **Keepalive**: Automatically sends KeepAlive messages every 5 seconds to maintain the connection during periods of silence.
* **No automatic reconnection**: If the SageMaker session fails to start or the stream ends mid-call, the service doesn't reconnect, so transcription stops for the rest of the session.

### Event Handlers

Supports the standard [service connection events](https://docs.pipecat.ai/api-reference/server/events/service-events.md) (`on_connected`, `on_disconnected`, `on_connection_error`).

## DeepgramFluxSageMakerSTTService

> [!NOTE]
>
> Deepgram Flux provides its own user turn start and end detection and
> automatically requests `ExternalUserTurnStrategies` at start, so you don't
> need to configure turn strategies manually. Pass your own
> `user_turn_strategies` only to override the service's recommendation. See
> [User Turn
> Strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md)
> for more details.

**endpoint\_name** `str` *required*

Name of the SageMaker endpoint with Deepgram Flux model deployed (e.g.,
`"my-deepgram-flux-endpoint"`).

**region** `str` *required*

AWS region where the endpoint is deployed (e.g., `"us-east-2"`).

**encoding** `str` (default: linear16)

Audio encoding format. Must be `"linear16"`.

**sample\_rate** `int` (default: None)

Audio sample rate in Hz. When `None`, uses the pipeline's configured sample
rate.

**mip\_opt\_out** `bool` (default: None)

Opt out of the Deepgram Model Improvement Program.

**tag** `list` (default: None)

Tags to label requests for identification during usage reporting.

**should\_interrupt** `bool` (default: True)

Whether to interrupt the bot when Flux detects user speech. See [User Turn
Strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md#externaluserturnstrategies)
if you pass your own `user_turn_strategies`. Ignored with
`vad_force_turn_endpoint=True`.

**vad\_force\_turn\_endpoint** `bool` (default: False)

Whether the pipeline's user turn strategies decide when user turns end,
instead of Flux. Each `VADUserStoppedSpeakingFrame` then asks Flux to finalize
the audio sent so far, so a VAD analyzer is required. The service recommends
no turn strategies in this mode. Can't be combined with
`enable_eager_end_of_turn`; setting both raises `ValueError`.

**watchdog\_min\_timeout** `float` (default: 0.5)

Minimum silence duration in seconds before the watchdog sends silence to
prevent dangling turns. The actual threshold is `max(chunk_duration * 2,
    watchdog_min_timeout)`, adapting automatically to the audio chunk size in use.

**enable\_eager\_end\_of\_turn** `bool` (default: False)

Whether to answer Flux's predicted end of turn ahead of the committed one, so
the gap between the two is spent generating a response rather than waiting.
The response is held until the turn is confirmed, and discarded if the user
resumes speaking or the committed transcript differs from the predicted one.
Requests `EagerUserTurnStrategies` in place of `ExternalUserTurnStrategies`
when enabled. See [User Turn
Strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md#eageruserturnstrategies).

**eager\_match\_policy** `EagerMatchPolicy | None` (default: None)

Decides whether the committed transcript is close enough to the predicted one
to keep the response, when `enable_eager_end_of_turn` is on. `None` uses
`NormalizedMatch()`. Passed to the recommended `EagerUserTurnStrategies`, so
it has no effect if you pass your own `user_turn_strategies`, unless
`stop_merge_mode=MergeMode.EXTEND` adds them to the service's. See [User Turn
Strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md#eageruserturnstrategies).

**settings** `DeepgramFluxSageMakerSTTService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings-5) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `DeepgramFluxSageMakerSTTService.Settings(...)`. These can be updated mid-conversation with `STTUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

The Flux SageMaker service inherits all settings from `DeepgramFluxSTTService.Settings` with the same on-the-fly configuration support:

| Parameter | Type | Default | Description | Update behavior |
| - | - | - | - | - |
| `model` | `str` | `"flux-general-en"` | Deepgram Flux model to use. *(Inherited from base STT settings.)* | reconnect |
| `language` | `Language \| str` | `None` | Not sent to Flux. Use `model="flux-general-multi"` with `language_hints` to choose languages. *(Inherited from base STT settings.)* | |
| `eager_eot_threshold` | `float` | `None` | Confidence at which Flux sends an EagerEndOfTurn prediction. Lower values predict earlier and are withdrawn more often. `None` sends no predictions; `enable_eager_end_of_turn=True` sets it to `0.5`. | configure |
| `eot_threshold` | `float` | `None` | End-of-turn confidence threshold (default 0.7). Lower = faster turn endings. | configure |
| `eot_timeout_ms` | `int` | `None` | Time in ms after speech to finish a turn regardless of confidence (default 5000). | configure |
| `keyterm` | `list` | `[]` | Key terms to boost recognition accuracy for specialized terminology. | configure |
| `min_confidence` | `float` | `None` | Minimum average confidence required to produce a `TranscriptionFrame`. | local |
| `numerals` | `bool` | `None` | Convert spoken numbers to numeral form (e.g. "twenty three" → "23"). | configure |
| `profanity_filter` | `bool` | `None` | Mask recognized profanity in the transcript. | configure |
| `redact` | `str` | `None` | Remove sensitive numbers from the transcript: `"numbers"` or `"aggressive_numbers"`. | reconnect |
| `redact_usage` | `bool` | `None` | Store keyterms as `[REDACTED]` in Deepgram's usage records. Turning it on applies to the live connection; turning it off reconnects, since Flux keeps it on for the rest of a connection. | configure (on), reconnect (off) |
| `language_hints` | `list[Language]` | `None` | Languages to bias transcription toward. Only honored by `flux-general-multi`. Empty list clears hints; `None` means auto-detect. | configure |

> [!NOTE]
>
> **configure**: Updated via `Configure` message over the existing connection
> without reconnecting. **reconnect**: Applied by reconnecting (waits until the
> user stops speaking to avoid audio loss). **local**: Applied immediately
> without connection changes.

### Usage

```python theme={null}
from pipecat.services.deepgram.flux.sagemaker.stt import DeepgramFluxSageMakerSTTService

stt = DeepgramFluxSageMakerSTTService(
    endpoint_name=os.getenv("SAGEMAKER_FLUX_ENDPOINT_NAME"),
    region=os.getenv("AWS_REGION"),
)
```

#### With Custom Settings

```python theme={null}
from pipecat.services.deepgram.flux.sagemaker.stt import DeepgramFluxSageMakerSTTService

stt = DeepgramFluxSageMakerSTTService(
    endpoint_name=os.getenv("SAGEMAKER_FLUX_ENDPOINT_NAME"),
    region=os.getenv("AWS_REGION"),
    settings=DeepgramFluxSageMakerSTTService.Settings(
        model="flux-general-en",
        eot_threshold=0.7,
        eager_eot_threshold=0.5,
        keyterm=["Pipecat", "AI"],
    ),
)
```

#### Updating Settings Mid-Stream

The `keyterm`, `eot_threshold`, `eager_eot_threshold`, `eot_timeout_ms`, `profanity_filter`, and `language_hints` settings can be updated on-the-fly:

```python theme={null}
from pipecat.frames.frames import STTUpdateSettingsFrame
from pipecat.services.deepgram.flux.sagemaker.stt import DeepgramFluxSageMakerSTTService
from pipecat.transcriptions.language import Language

# Update settings without reconnecting
await worker.queue_frame(
    STTUpdateSettingsFrame(
        delta=DeepgramFluxSageMakerSTTService.Settings(
            eot_threshold=0.8,
            keyterm=["Pipecat", "Deepgram", "SageMaker"],
            language_hints=[Language.EN],
        )
    )
)
```

### Notes

* **Turn management**: Flux provides native turn detection via `StartOfTurn`/`EndOfTurn` events. It proposes each turn boundary instead of pushing the turn frames itself, and automatically requests `ExternalUserTurnStrategies` at start (or `EagerUserTurnStrategies` when `enable_eager_end_of_turn` is on) to avoid conflicting VAD-based turn management. Those strategies resolve the proposals and own the interruption; see [User Turn Strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md) for the controls.
* **Pipeline turn detection**: With `vad_force_turn_endpoint=True`, Flux keeps transcribing but your `user_turn_strategies` (by default, VAD to start the turn and a local smart-turn analyzer to end it) decide when the user's turn ends. Each VAD stop sends Flux a `ForceEndTurn`, so several finalized transcripts can arrive in one user turn; the user aggregator joins them until the turn ends, and `on_end_of_turn` fires for each one. Set `eot_threshold=1.0` to stop Flux finalizing on its own confidence too. Call `force_end_turn()` to finalize on another signal, such as a push-to-talk release.
* **VAD is optional**: When Flux drives turn detection, a VAD (such as `SileroVADAnalyzer`, set with `LLMUserAggregatorParams(vad_analyzer=...)`) is not required for core functionality. Include one if you want useful STT metrics; omit it otherwise.
* **Connection error handling**: When a SageMaker session or Flux connection cannot be established (for example, if the endpoint rejects a setting), the service fails with an error instead of hanging indefinitely. Session establishment and connection confirmation are each bounded by a 10-second timeout.
* **Eager end of turn**: With `enable_eager_end_of_turn=True`, the service answers Flux's predicted end of turn (`EagerEndOfTurn` event) ahead of the committed one, pushing an `EagerTranscriptionFrame` that triggers a speculative inference. The response is held until the turn is confirmed, and discarded if the user resumes speaking (`TurnResumed` event) or the committed transcript differs from the eager one. Each Flux `Update` event pushes an `InterimTranscriptionFrame` holding the transcript of the turn so far, and also fires the `on_update` event.
* **Multilingual support**: Use the `flux-general-multi` model with `language_hints` to bias transcription toward specific languages (EN, ES, FR, DE, HI, RU, PT, JA, IT, NL). `TranscriptionFrame.language` reflects the detected language for each turn. Omit hints for auto-detection or pass a subset to bias toward expected languages.
* **SageMaker deployment**: Requires a Deepgram Flux model deployed to an AWS SageMaker endpoint. Unlike Nova models, Flux provides native turn detection and does not require external VAD.
* **No KeepAlive needed**: The Flux protocol uses a dynamic watchdog mechanism that sends silence when needed to maintain the connection (threshold: `max(chunk_duration * 2, watchdog_min_timeout)`), so manual KeepAlive messages are not required.
* **No automatic reconnection**: If the SageMaker session fails to start or the stream ends mid-call, the service doesn't reconnect, so transcription stops for the rest of the session. If the session ends partway through a user turn, the turn ends with the transcript received so far.

### Event Handlers

Supports the standard [service connection events](https://docs.pipecat.ai/api-reference/server/events/service-events.md) (`on_connected`, `on_disconnected`, `on_connection_error`), plus turn-level events for granular conversation tracking:

| Event | Description |
| - | - |
| `on_start_of_turn` | Start of a new turn detected |
| `on_turn_resumed` | A previously paused turn has resumed |
| `on_end_of_turn` | End of turn detected |
| `on_eager_end_of_turn` | Early end-of-turn prediction |
| `on_update` | Transcript updated |

```python theme={null}
@stt.event_handler("on_start_of_turn")
async def on_start_of_turn(service, transcript):
    print(f"Turn started: {transcript}")

@stt.event_handler("on_end_of_turn")
async def on_end_of_turn(service, transcript):
    print(f"Turn ended: {transcript}")

@stt.event_handler("on_eager_end_of_turn")
async def on_eager_end_of_turn(service, transcript):
    print(f"Early end-of-turn prediction: {transcript}")
```

Turn events receive `(service, transcript)` where `transcript` is the current transcript text. The `on_turn_resumed` event receives only `(service)`.

> [!TIP]
>
> The `InputParams` / `params=` / `live_options=` pattern is deprecated as of
> v0.0.105. Use `Settings` / `settings=` instead. See the [Service Settings
> guide](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for migration details.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
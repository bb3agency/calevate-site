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

# Cartesia Speech-to-Text

> Real-time STT with CartesiaSTTService and turn-aware CartesiaTurnsSTTService over Cartesia's streaming transcription API.

## Overview

Cartesia provides two STT service implementations:

* `CartesiaSTTService` for real-time speech recognition using Cartesia's WebSocket API with the `ink-whisper` model, supporting streaming transcription with both interim and final results for low-latency applications
* `CartesiaTurnsSTTService` for turn-based speech recognition using Cartesia's v2 WebSocket API with the `ink-2` model, where the server drives turn boundaries and pushes structured events for turn lifecycle management including start, updates, eager end predictions, resume, and final turn completion

> [card] [Cartesia STT API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.cartesia.stt.html)
>
> Pipecat's API methods for Cartesia STT integration

> [card] [Cartesia Turns STT API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.cartesia.turns.stt.html)
>
> Pipecat's API methods for Cartesia Turns STT integration

> [card] [Standard STT Example](https://github.com/pipecat-ai/pipecat/blob/main/examples/transcription/transcription-cartesia.py)
>
> Complete example with transcription logging

> [card] [Turns STT Example](https://github.com/pipecat-ai/pipecat/blob/main/examples/transcription/transcription-cartesia-turns.py)
>
> Complete example with turn-based transcription

> [card] [Cartesia Documentation](https://docs.cartesia.ai/api-reference/stt/stt)
>
> Official Cartesia STT documentation and features

> [card] [Cartesia Platform](https://cartesia.ai/)
>
> Access API keys and transcription models

## Installation

To use Cartesia services, install the required dependency:

```bash theme={null}
uv add "pipecat-ai[cartesia]"
```

## Prerequisites

### Cartesia Account Setup

Before using Cartesia STT services, you need:

1. **Cartesia Account**: Sign up at [Cartesia](https://cartesia.ai/)
2. **API Key**: Generate an API key from your account dashboard
3. **Model Access**: Ensure access to the transcription model you plan to use (`ink-whisper` for `CartesiaSTTService`, `ink-2` for `CartesiaTurnsSTTService`)

### Required Environment Variables

* `CARTESIA_API_KEY`: Your Cartesia API key for authentication

## CartesiaSTTService

**api\_key** `str` *required*

Cartesia API key for authentication.

**base\_url** `str`

Custom API endpoint, either a bare host (`"api.cartesia.ai"`) or a URL
carrying a scheme (`"ws://localhost:8000"`). A `ws://` scheme connects over
plain WebSocket instead of the default `wss://`, which is what a local or
proxied endpoint needs. If empty, uses the default.

**extra\_headers** `dict[str, str] | None` (default: None)

Additional headers to send on the WebSocket handshake, for a deployment that
supplies its own authentication or routing headers. Merged after the default
headers, so it can override them.

**encoding** `str` (default: pcm\_s16le)

Audio encoding format.

**sample\_rate** `int | None` (default: None)

Audio sample rate in Hz. If `None`, uses the pipeline sample rate.

**live\_options** `CartesiaLiveOptions | None` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=CartesiaSTTService.Settings(...)` for model/language and direct init
parameters for encoding/sample\_rate instead.

**settings** `CartesiaSTTService.Settings` (default: None)

Runtime-configurable settings for the STT service. See [Settings](#settings)
below.

**ttfs\_p99\_latency** `float | None` (default: CARTESIA\_TTFS\_P99)

P99 latency from speech end to final transcript in seconds. Override for your
deployment.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `CartesiaSTTService.Settings(...)`. These can be updated mid-conversation with `STTUpdateSettingsFrame`, which triggers an automatic reconnection with the new parameters. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"ink-whisper"` | The transcription model to use. *(Inherited from base STT settings.)* |
| `language` | `Language \| str` | `"en"` | Target language for transcription. *(Inherited from base STT settings.)* |
| `keyterm` | `list[str] \| None` | `None` | Key terms or phrases to bias transcription towards (e.g., product names, jargon). Only honored by `ink-2` and `ink-preview` models; ignored with a warning for other models. Cartesia binds keyterms to a connection, so updating this setting via `STTUpdateSettingsFrame` triggers a reconnect. Lists longer than Cartesia's limit of 100 keyterms or 1200 total characters are truncated with a warning. |
| `min_volume` | `float \| None` | `None` | Volume threshold, between 0.0 and 1.0, below which audio counts as silence for automatic transcript finalization. Only honored by `ink-whisper` models; ignored with a warning for other models. Updating this setting via `STTUpdateSettingsFrame` triggers a reconnect. |
| `max_silence_duration_secs` | `float \| None` | `None` | Seconds of silence after which Cartesia finalizes a transcript on its own. Only honored by `ink-whisper` models; ignored with a warning for other models. Updating this setting via `STTUpdateSettingsFrame` triggers a reconnect. |

### Usage

#### Basic Setup

```python theme={null}
import os

from pipecat.services.cartesia.stt import CartesiaSTTService

stt = CartesiaSTTService(
    api_key=os.getenv("CARTESIA_API_KEY"),
)
```

#### With Custom Options

```python theme={null}
from pipecat.services.cartesia.stt import CartesiaSTTService

stt = CartesiaSTTService(
    api_key=os.getenv("CARTESIA_API_KEY"),
    settings=CartesiaSTTService.Settings(
        model="ink-whisper",
        language="es",
    ),
    sample_rate=16000,
)
```

#### With Keyterms (ink-2 and ink-preview)

```python theme={null}
from pipecat.services.cartesia.stt import CartesiaSTTService

stt = CartesiaSTTService(
    api_key=os.getenv("CARTESIA_API_KEY"),
    settings=CartesiaSTTService.Settings(
        model="ink-2",
        keyterm=["Pipecat", "Ink 2", "Cartesia"],
    ),
)
```

### Notes

* **Inactivity timeout**: Cartesia disconnects WebSocket connections after 3 minutes of inactivity. The timeout resets with each message sent. Silence-based keepalive is enabled by default to prevent disconnections.
* **Auto-reconnect**: If the connection drops (e.g., due to timeout), the service reconnects automatically, retrying up to three times. Audio that arrives while it is disconnected is dropped.
* **Runtime settings updates**: Changing settings (e.g., `language`, `model`, or `keyterm`) via `STTUpdateSettingsFrame` triggers a reconnection with the new parameters. To avoid audio loss, reconnection is deferred until the current user turn ends (i.e., until `UserStoppedSpeakingFrame` is received). Audio frames arriving during the reconnect are buffered and replayed once the new connection is ready. This enables safe dynamic language switching and keyterm updates mid-conversation.
* **Keyterm model support**: Keyterms are only supported by `ink-2` and `ink-preview` models. If keyterms are set for any other model (e.g., `ink-whisper`), they are ignored with a warning.
* **Finalize on VAD stop**: When the pipeline's VAD detects the user has stopped speaking, the service sends a `"finalize"` command to flush the transcription session and produce a final result.

### Event Handlers

Cartesia STT supports the standard [service connection events](https://docs.pipecat.ai/api-reference/server/events/service-events.md):

| Event | Description |
| - | - |
| `on_connected` | Connected to Cartesia WebSocket |
| `on_disconnected` | Disconnected from Cartesia WebSocket |
| `on_connection_error` | Connection error occurred |

```python theme={null}
@stt.event_handler("on_connected")
async def on_connected(service):
    print("Connected to Cartesia STT")
```

## CartesiaTurnsSTTService

The server drives turn boundaries with the `ink-2` model, pushing structured events for turn lifecycle management including start, updates, eager end predictions, resume, and final turn completion.

**api\_key** `str` *required*

Cartesia API key for authentication.

**url** `str` (default: wss\://api.cartesia.ai/stt/turns/websocket)

WebSocket URL for the Cartesia Streaming ASR v2 endpoint.

**sample\_rate** `int | None` (default: None)

Audio sample rate in Hz. If `None`, uses the pipeline sample rate.

**should\_interrupt** `bool` (default: True)

Whether to interrupt the bot when the server signals the start of a new turn.
See [User Turn
Strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md#externaluserturnstrategies)
if you pass your own `user_turn_strategies`.

**watchdog\_min\_timeout** `float` (default: 0.5)

Minimum idle timeout (in seconds) before sending silence to prevent dangling
turns. The actual threshold is `max(chunk_duration * 2,
    watchdog_min_timeout)`.

**enable\_eager\_end\_of\_turn** `bool` (default: False)

Whether to answer the server's predicted end of turn (`turn.eager_end`) ahead
of the committed one, so the gap between the two is spent generating a
response rather than waiting. The response is held until the turn is
confirmed, and discarded if the user resumes speaking or the committed
transcript differs from the predicted one. Requests `EagerUserTurnStrategies`
in place of `ExternalUserTurnStrategies` when enabled. See [User Turn
Strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md#eageruserturnstrategies).

**eager\_match\_policy** `EagerMatchPolicy | None` (default: None)

Decides whether the committed transcript is close enough to the predicted one
to keep the response, when `enable_eager_end_of_turn` is on. `None` uses
`NormalizedMatch()`. Passed to the recommended `EagerUserTurnStrategies`, so
it has no effect if you pass your own `user_turn_strategies`, unless
`stop_merge_mode=MergeMode.EXTEND` adds them to the service's. See [User Turn
Strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md#eageruserturnstrategies).

**extra\_headers** `dict[str, str] | None` (default: None)

Optional additional HTTP headers to send with the WebSocket handshake.

**settings** `CartesiaTurnsSTTService.Settings` (default: None)

Runtime-updatable settings. See [Settings](#settings-2) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `CartesiaTurnsSTTService.Settings(...)`. `language_hints` can be updated at runtime. The model and `language` can't be changed at runtime, and attempts to update them will be reported as unhandled.

The four `turn_*` fields tune server-side turn detection. Cartesia binds them to a connection, so updating any of them at runtime triggers a reconnect, and requires the three thresholds to stay in order: `turn_start_threshold` > `turn_eager_end_threshold` > `turn_end_threshold`. See [Cartesia's turn detection documentation](https://docs.cartesia.ai/use-the-api/stt/turns) for the Balanced, Responsive and Patient starting profiles.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"ink-2"` | The transcription model to use. *(Inherited from base STT settings.)* |
| `language` | `Language \| str` | `None` | Not sent to Cartesia; use `language_hints` to steer transcription. *(Inherited from base STT settings.)* |
| `keyterm` | `list[str] \| None` | `None` | Key terms or phrases to bias transcription towards (e.g., product names, jargon). Cartesia binds keyterms to a connection, so updating this setting via `STTUpdateSettingsFrame` triggers a reconnect. Lists longer than Cartesia's limit of 100 keyterms or 1200 total characters are truncated with a warning. |
| `language_hints` | `list[Language] \| None` | `None` | Languages to steer transcription toward, reduced to distinct base codes (`pt` for `Language.PT_BR`). Accepts up to six; more raises `ValueError`. Hints don't stop the model transcribing other languages, and not every model accepts them. Updating this setting via `STTUpdateSettingsFrame` replaces the hints on the open connection without reconnecting. |
| `turn_start_threshold` | `float \| None` | `None` | Likelihood above which the server emits `turn.start`. Range: 0.5–0.9; Cartesia defaults to 0.8 when unset. |
| `turn_eager_end_threshold` | `float \| None` | `None` | Likelihood below which the server emits `turn.eager_end`. Range: 0.3–0.8; Cartesia defaults to 0.6 when unset. |
| `turn_end_threshold` | `float \| None` | `None` | Likelihood below which the server emits `turn.end`. Range: 0.05–0.5; Cartesia defaults to 0.3 when unset. |
| `turn_end_timeout_ms` | `int \| None` | `None` | Milliseconds to wait after the user stops speaking before emitting `turn.end`. Range: 640–11200; Cartesia defaults to 5600 when unset. |

### Usage

#### Basic Setup

```python theme={null}
from pipecat.services.cartesia.turns.stt import CartesiaTurnsSTTService

stt = CartesiaTurnsSTTService(
    api_key=os.getenv("CARTESIA_API_KEY"),
)
```

#### With Custom Configuration

```python theme={null}
from pipecat.services.cartesia.turns.stt import CartesiaTurnsSTTService

stt = CartesiaTurnsSTTService(
    api_key=os.getenv("CARTESIA_API_KEY"),
    sample_rate=16000,
    should_interrupt=True,
    watchdog_min_timeout=1.0,
)
```

#### With Keyterms

```python theme={null}
from pipecat.services.cartesia.turns.stt import CartesiaTurnsSTTService

stt = CartesiaTurnsSTTService(
    api_key=os.getenv("CARTESIA_API_KEY"),
    settings=CartesiaTurnsSTTService.Settings(
        keyterm=["Pipecat", "Ink 2", "Cartesia"],
    ),
)
```

#### With Language Hints

```python theme={null}
from pipecat.services.cartesia.turns.stt import CartesiaTurnsSTTService
from pipecat.transcriptions.language import Language

stt = CartesiaTurnsSTTService(
    api_key=os.getenv("CARTESIA_API_KEY"),
    settings=CartesiaTurnsSTTService.Settings(
        language_hints=[Language.ES, Language.EN],
    ),
)
```

#### With Turn Detection Tuning

```python theme={null}
from pipecat.services.cartesia.turns.stt import CartesiaTurnsSTTService

# Configure for more responsive turn detection
stt = CartesiaTurnsSTTService(
    api_key=os.getenv("CARTESIA_API_KEY"),
    settings=CartesiaTurnsSTTService.Settings(
        turn_start_threshold=0.7,
        turn_eager_end_threshold=0.5,
        turn_end_threshold=0.3,
        turn_end_timeout_ms=3000,
    ),
)
```

#### With Event Handlers

```python theme={null}
from pipecat.services.cartesia.turns.stt import CartesiaTurnsSTTService

stt = CartesiaTurnsSTTService(
    api_key=os.getenv("CARTESIA_API_KEY"),
)

@stt.event_handler("on_turn_start")
async def on_turn_start(service, transcript):
    print(f"User started speaking: {transcript}")

@stt.event_handler("on_turn_end")
async def on_turn_end(service, transcript):
    print(f"Final transcript: {transcript}")
```

### Turn-Based Protocol

The service speaks the v2 turn-based wire protocol:

```
connected → turn.start → turn.update* → (turn.eager_end → turn.resume?)* → turn.end → ...
```

* **`turn.start`**: Server detected the start of a turn. Proposes a turn start, which the user turn strategies resolve into a `UserStartedSpeakingFrame` and, when interruptions are on, an interruption.
* **`turn.update`**: Incremental transcript update. Pushes `InterimTranscriptionFrame`.
* **`turn.eager_end`**: Server eagerly predicted the end of turn. Available via event handler for speculative downstream processing.
* **`turn.resume`**: User resumed speaking after an eager end. Available via event handler.
* **`turn.end`**: Final transcript for the completed turn. Pushes `TranscriptionFrame` (unless the transcript is empty) and proposes a turn stop, which the user turn strategies resolve into a `UserStoppedSpeakingFrame`.

Transcripts are cumulative per turn. There is no `is_final` flag and no `finalize` command: closing the socket ends the session.

### Notes

* **Detected language**: Eager and final transcription frames carry the strongest language the server detected for the turn, or no language when none is reported. Interim transcription frames leave it unset.
* **Connection handling**: The service gives up on a connection if Cartesia's `connected` message doesn't arrive within 10 seconds. It reconnects in the background when the connection drops or the first connection fails, so audio and other frames keep moving through the pipeline. Audio that arrives while the connection is down isn't transcribed. After three attempts in a row fail to produce a confirmed connection, it reports itself unable to do its job, so a [`ServiceSwitcher`](https://docs.pipecat.ai/api-reference/server/composite-services/service-switcher) using `ServiceSwitcherStrategyFailover` moves to its next service.
* **Rejected settings**: If Cartesia rejects the connection's settings, such as an unknown model or an out-of-range turn threshold, the service reports a permanent invalid-request error carrying Cartesia's message instead of retrying.
* **Connection lost mid-turn**: If the connection ends partway through the user's turn, the turn ends with the transcript received so far, as an unfinalized `TranscriptionFrame` followed by a proposed turn stop. If the service reconnects and the user keeps talking, the rest is transcribed as a new turn.
* **Runtime updates**: The model can't be switched at runtime. `language_hints` can be updated at runtime, while `keyterm` and the turn detection thresholds (`turn_start_threshold`, `turn_eager_end_threshold`, `turn_end_threshold`, `turn_end_timeout_ms`) trigger a reconnect when updated via `STTUpdateSettingsFrame`.
* **Watchdog for dangling turns**: If audio stops flowing after a `turn.start`, the service sends silence to prevent the turn from hanging indefinitely. Configure the threshold with `watchdog_min_timeout`.
* **Server-driven turns**: The server controls turn boundaries and automatically requests `ExternalUserTurnStrategies` (or `EagerUserTurnStrategies` when `enable_eager_end_of_turn` is on), so you don't need to configure turn strategies manually. Pass your own `user_turn_strategies` only to override this. There is no client-side `finalize` command.
* **Eager end of turn**: With `enable_eager_end_of_turn=True`, the service answers the server's predicted end of turn (`turn.eager_end` event) ahead of the committed one, pushing an `EagerTranscriptionFrame` that triggers a speculative inference. The response is held until the turn is confirmed, and discarded if the user resumes speaking (`turn.resume` event) or the committed transcript differs from the eager one.
* **Interruption support**: `should_interrupt` (default `True`) decides whether the bot is interrupted when the user starts speaking. See [User Turn Strategies](https://docs.pipecat.ai/api-reference/server/utilities/turn-management/user-turn-strategies.md) if you pass your own `user_turn_strategies`.

### Event Handlers

Cartesia Turns STT supports the following event handlers:

| Event | Handler Signature | Description |
| - | - | - |
| `on_connected` | `async def(service)` | Connected to Cartesia WebSocket |
| `on_disconnected` | `async def(service)` | Disconnected from Cartesia WebSocket |
| `on_connection_error` | `async def(service, error_msg)` | Connection error occurred |
| `on_turn_start` | `async def(service, transcript: str)` | Server detected start of a turn |
| `on_turn_update` | `async def(service, transcript: str)` | Incremental transcript update |
| `on_turn_eager_end` | `async def(service, transcript: str)` | Server eagerly predicted end of turn |
| `on_turn_resume` | `async def(service)` | User resumed speaking after an eager end |
| `on_turn_end` | `async def(service, transcript: str)` | Final transcript for the completed turn |

Example:

```python theme={null}
@stt.event_handler("on_turn_eager_end")
async def on_turn_eager_end(service, transcript):
    print(f"Eager end prediction: {transcript}")
    # Optionally start processing speculatively

@stt.event_handler("on_turn_resume")
async def on_turn_resume(service):
    print("User resumed speaking, discard speculative processing")
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
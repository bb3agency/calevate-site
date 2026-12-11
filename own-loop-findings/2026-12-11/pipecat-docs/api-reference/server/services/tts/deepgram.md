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

# Deepgram Text-to-Speech

> Aura and Flux TTS with DeepgramTTSService, DeepgramHttpTTSService, DeepgramFluxTTSService, DeepgramFluxHttpTTSService, and SageMaker variants.

## Overview

Deepgram provides six TTS service implementations:

* `DeepgramFluxTTSService` for real-time synthesis using Deepgram's Flux WebSocket API, a streaming-first service designed for voice agents with token-level streaming and cross-turn prosody state
* `DeepgramFluxHttpTTSService` for batch synthesis using Deepgram's Flux HTTP API, including voices for languages that only have Flux voices, such as Hindi
* `DeepgramFluxSageMakerTTSService` for real-time Flux synthesis using Deepgram Flux TTS models deployed on AWS SageMaker endpoints via HTTP/2 bidirectional streaming
* `DeepgramTTSService` for real-time streaming synthesis using Deepgram's Aura WebSocket API with support for interruptions and ultra-low latency
* `DeepgramHttpTTSService` for batch synthesis using Deepgram's Aura HTTP API
* `DeepgramSageMakerTTSService` for real-time Aura synthesis using Deepgram Aura TTS models deployed on AWS SageMaker endpoints via HTTP/2 bidirectional streaming

> [card] [Deepgram TTS API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.deepgram.tts.html)
>
> Pipecat's API methods for Deepgram TTS integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-deepgram.py)
>
> Complete example with Silero VAD

> [card] [Flux Example](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-deepgram-flux.py)
>
> Complete example with Flux STT and TTS

> [card] [Flux SageMaker Example](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-deepgram-flux-sagemaker.py)
>
> Complete example with Deepgram Flux on SageMaker

> [card] [SageMaker Example](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-deepgram-sagemaker.py)
>
> Complete example with Deepgram Aura on SageMaker

> [card] [Deepgram Documentation](https://developers.deepgram.com/reference/text-to-speech/speak-streaming)
>
> Official Deepgram Aura TTS API documentation

> [card] [Voice Models](https://developers.deepgram.com/docs/tts-models)
>
> Browse available Aura voice models

## Installation

To use Deepgram TTS services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[deepgram]"
```

For the SageMaker variants, install the SageMaker dependencies:

```bash theme={null}
uv add "pipecat-ai[sagemaker]"
```

For the Flux SageMaker variant, install both Deepgram and SageMaker dependencies:

```bash theme={null}
uv add "pipecat-ai[deepgram,sagemaker]"
```

## Prerequisites

### Deepgram Account Setup

Before using `DeepgramTTSService` or `DeepgramHttpTTSService`, you need:

1. **Deepgram Account**: Sign up at [Deepgram Console](https://console.deepgram.com/signup?jump=keys)
2. **API Key**: Generate an API key from your project dashboard
3. **Voice Selection**: Choose from available Aura voice models

### Required Environment Variables

* `DEEPGRAM_API_KEY`: Your Deepgram API key for authentication

### AWS SageMaker Setup

Before using `DeepgramSageMakerTTSService` or `DeepgramFluxSageMakerTTSService`, you need:

1. **AWS Account**: With credentials configured (via environment variables, AWS CLI, or instance metadata)
2. **SageMaker Endpoint**: A deployed SageMaker endpoint with a [Deepgram TTS model](https://developers.deepgram.com/docs/deploy-amazon-sagemaker)
3. **Voice Selection**: Choose from available Aura voice models (for `DeepgramSageMakerTTSService`) or Flux voice models (for `DeepgramFluxSageMakerTTSService`)

### Flux Setup

Before using `DeepgramFluxTTSService` or `DeepgramFluxHttpTTSService`, you need:

1. **Deepgram Account**: Sign up at [Deepgram Console](https://console.deepgram.com/signup?jump=keys)
2. **API Key**: Generate an API key with Flux TTS access
3. **Voice Selection**: Choose from available Flux voice models (`flux-{voice}-{language}`)

## Configuration

### DeepgramFluxTTSService

**api\_key** `str` *required*

Deepgram API key for authentication.

**url** `str` (default: wss\://api.deepgram.com/v2/speak)

WebSocket URL for the Flux TTS API.

**sample\_rate** `int` (default: None)

Audio sample rate in Hz. When `None`, uses the pipeline's configured sample
rate. Must be one of: 8000, 16000, 24000, 32000, 44100, 48000.

**mip\_opt\_out** `bool | None` (default: None)

Opt out of the Deepgram Model Improvement Program (MIP). See the [MIP
Guide](https://developers.deepgram.com/docs/the-deepgram-model-improvement-partnership-program)
for pricing impacts before setting to `True`.

**tag** `list[str] | None` (default: None)

Tags to label requests for identification during usage reporting.

**text\_aggregation\_mode** `TextAggregationMode` (default: TextAggregationMode.TOKEN)

How to aggregate incoming text before synthesis. Defaults to `TOKEN`,
streaming LLM tokens straight to Flux for the lowest latency. Pass
`TextAggregationMode.SENTENCE` to aggregate text into sentences before
synthesis.

**settings** `DeepgramFluxTTSService.Settings` (default: None)

Runtime-configurable settings. See [DeepgramFluxTTSService
Settings](#deepgramfluxttsservice-settings) below.

#### DeepgramFluxTTSService Settings

Runtime-configurable settings passed via the `settings` constructor argument using `DeepgramFluxTTSService.Settings(...)`. These can be updated mid-conversation with `TTSUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `voice` | `str` | `flux-heather-en` | Flux voice identifier (e.g., `flux-heather-en`, `flux-alexis-en`, `flux-cole-en`). |
| `speed` | `float \| None` | `None` | Speech-rate multiplier, from 0.5 to 1.5 in steps of 0.05. `None` leaves Flux at its default rate. Applied to the open connection via Flux's `Configure` message, so a speed change keeps the cross-turn acoustic state. |
| `expressivity` | `Literal[-2, -1, 0, 1, 2] \| None` | `None` | Expressive range on a calm-to-animated axis. `None` leaves Flux at its default range. Flux fixes expressivity when the connection opens, so a change reconnects. |
| `normalize_volume` | `bool \| None` | `None` | Whether Flux levels the loudness of the generated speech across voices and turns. `None` leaves Flux at its default, which normalizes. Fixed when the connection opens, so a change reconnects. |
| `model` | `str` | *(synced to voice)* | Model identifier. Automatically set to match `voice`. *(Inherited.)* |
| `language` | `Language \| str` | `None` | Language used to split text into sentences; not sent to Deepgram. A change reconnects. *(Inherited.)* |

> [!NOTE]
>
> The `model` field is automatically kept in sync with `voice` for metrics
> tracking. Deepgram's Flux API uses the voice identifier as its model
> parameter.

### DeepgramFluxHttpTTSService

**api\_key** `str` *required*

Deepgram API key for authentication.

**aiohttp\_session** `aiohttp.ClientSession` *required*

An aiohttp session for HTTP requests. You must create and manage this
yourself.

**base\_url** `str` (default: [https://api.deepgram.com](https://api.deepgram.com))

HTTP API base URL.

**sample\_rate** `int` (default: None)

Audio sample rate in Hz. When `None`, uses the pipeline's configured sample
rate. Must be one of: 8000, 16000, 24000, 32000, 44100, 48000.

**mip\_opt\_out** `bool | None` (default: None)

Opt out of the Deepgram Model Improvement Program (MIP). See the [MIP
Guide](https://developers.deepgram.com/docs/the-deepgram-model-improvement-partnership-program)
for pricing impacts before setting to `True`.

**tag** `list[str] | None` (default: None)

Tags to label requests for identification during usage reporting.

**settings** `DeepgramFluxHttpTTSService.Settings` (default: None)

Runtime-configurable settings. See [DeepgramFluxHttpTTSService
Settings](#deepgramfluxhttpttsservice-settings) below.

#### DeepgramFluxHttpTTSService Settings

Runtime-configurable settings passed via the `settings` constructor argument using `DeepgramFluxHttpTTSService.Settings(...)`. These can be updated mid-conversation with `TTSUpdateSettingsFrame` and take effect on the next request. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `voice` | `str` | `flux-heather-en` | Flux voice identifier (e.g., `flux-heather-en`, `flux-anjali-hi`). |
| `speed` | `float \| None` | `None` | Speech-rate multiplier, from 0.5 to 1.5 in steps of 0.05. `None` leaves Flux at its default rate. |
| `expressivity` | `Literal[-2, -1, 0, 1, 2] \| None` | `None` | Expressive range on a calm-to-animated axis. `None` leaves Flux at its default range. |
| `normalize_volume` | `bool \| None` | `None` | Whether Flux levels the loudness of the generated speech. `None` leaves Flux at its default, which normalizes. |
| `model` | `str` | *(synced to voice)* | Model identifier. Automatically set to match `voice`. *(Inherited.)* |
| `language` | `Language \| str` | `None` | Language used to split text into sentences; not sent to Deepgram. *(Inherited.)* |

### DeepgramFluxSageMakerTTSService

**endpoint\_name** `str` *required*

Name of the SageMaker endpoint with a Deepgram Flux TTS model deployed (e.g.,
`"my-deepgram-flux-tts-endpoint"`).

**region** `str` *required*

AWS region where the endpoint is deployed (e.g., `"us-east-2"`).

**sample\_rate** `int` (default: None)

Audio sample rate in Hz. When `None`, uses the pipeline's configured sample
rate. Must be one of: 8000, 16000, 24000, 32000, 44100, 48000.

**mip\_opt\_out** `bool | None` (default: None)

Opt out of the Deepgram Model Improvement Program (MIP). See the [MIP
Guide](https://developers.deepgram.com/docs/the-deepgram-model-improvement-partnership-program)
for pricing impacts before setting to `True`.

**tag** `list[str] | None` (default: None)

Tags to label requests for identification during usage reporting.

**text\_aggregation\_mode** `TextAggregationMode` (default: TextAggregationMode.TOKEN)

How to aggregate incoming text before synthesis. Defaults to `TOKEN`,
streaming LLM tokens straight to Flux for the lowest latency. Pass
`TextAggregationMode.SENTENCE` to aggregate text into sentences before
synthesis.

**settings** `DeepgramFluxSageMakerTTSService.Settings` (default: None)

Runtime-configurable settings. See [DeepgramFluxSageMakerTTSService
Settings](#deepgramfluxsagemakerttsservice-settings) below.

#### DeepgramFluxSageMakerTTSService Settings

Runtime-configurable settings passed via the `settings` constructor argument using `DeepgramFluxSageMakerTTSService.Settings(...)`. These can be updated mid-conversation with `TTSUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `voice` | `str` | `flux-heather-en` | Flux voice identifier (e.g., `flux-heather-en`, `flux-alexis-en`, `flux-cole-en`). |
| `speed` | `float \| None` | `None` | Speech-rate multiplier, from 0.5 to 1.5 in steps of 0.05. `None` leaves Flux at its default rate. Applied to the open connection via Flux's `Configure` message, so a speed change keeps the cross-turn acoustic state. |
| `expressivity` | `Literal[-2, -1, 0, 1, 2] \| None` | `None` | Expressive range on a calm-to-animated axis. `None` leaves Flux at its default range. Flux fixes expressivity when the connection opens, so a change reconnects. |
| `normalize_volume` | `bool \| None` | `None` | Whether Flux levels the loudness of the generated speech across voices and turns. `None` leaves Flux at its default, which normalizes. Fixed when the connection opens, so a change reconnects. |
| `model` | `str` | *(synced to voice)* | Model identifier. Automatically set to match `voice`. *(Inherited.)* |
| `language` | `Language \| str` | `None` | Language used to split text into sentences; not sent to Deepgram. A change reconnects. *(Inherited.)* |

> [!NOTE]
>
> The `model` field is automatically kept in sync with `voice` for metrics
> tracking. Deepgram's Flux API uses the voice identifier as its model
> parameter.

### DeepgramTTSService

**api\_key** `str` *required*

Deepgram API key for authentication.

**voice** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=DeepgramTTSService.Settings(voice=...)` instead.

**settings** `DeepgramTTSService.Settings` (default: None)

Runtime-configurable settings. See [DeepgramTTSService
Settings](#deepgramttsservice-settings) below.

**base\_url** `str` (default: wss\://api.deepgram.com)

WebSocket base URL for Deepgram API.

**sample\_rate** `int` (default: None)

Output audio sample rate in Hz. When `None`, uses the pipeline's configured
sample rate.

**encoding** `str` (default: linear16)

Audio encoding format. Must be one of: `"linear16"`, `"mulaw"`, `"alaw"`.
Pipecat passes the returned audio on as 16-bit PCM without decoding it, so
only `"linear16"` plays correctly.

**mip\_opt\_out** `bool | None` (default: None)

Opt out of the Deepgram Model Improvement Program (MIP). See the [MIP
Guide](https://developers.deepgram.com/docs/the-deepgram-model-improvement-partnership-program)
for pricing impacts before setting to `True`.

#### DeepgramTTSService Settings

Runtime-configurable settings passed via the `settings` constructor argument using `DeepgramTTSService.Settings(...)`. These can be updated mid-conversation with `TTSUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `None` | Model identifier. *(Inherited.)* |
| `voice` | `str` | `"aura-2-helena-en"` | Voice identifier. *(Inherited.)* |
| `language` | `Language \| str` | `None` | Language used to split text into sentences; not sent to Deepgram. *(Inherited.)* |
| `speed` | `float \| None` | `None` | Speech-rate multiplier, from 0.7 to 1.5. `None` leaves Aura at its default rate. Supported by Aura-2 English and Spanish voices; Deepgram recommends ≥ 0.9 for Spanish. |

### DeepgramHttpTTSService

**api\_key** `str` *required*

Deepgram API key for authentication.

**voice** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=DeepgramHttpTTSService.Settings(voice=...)` instead.

**settings** `DeepgramHttpTTSService.Settings` (default: None)

Runtime-configurable settings. See [DeepgramHttpTTSService
Settings](#deepgramhttpttsservice-settings) below.

**aiohttp\_session** `aiohttp.ClientSession` *required*

An aiohttp session for HTTP requests. You must create and manage this
yourself.

**base\_url** `str` (default: [https://api.deepgram.com](https://api.deepgram.com))

HTTP API base URL.

**sample\_rate** `int` (default: None)

Output audio sample rate in Hz.

**encoding** `str` (default: linear16)

Audio encoding format. Pipecat passes the returned audio on as 16-bit PCM
without decoding it, so only `"linear16"` plays correctly.

**mip\_opt\_out** `bool | None` (default: None)

Opt out of the Deepgram Model Improvement Program (MIP). See the [MIP
Guide](https://developers.deepgram.com/docs/the-deepgram-model-improvement-partnership-program)
for pricing impacts before setting to `True`.

#### DeepgramHttpTTSService Settings

Runtime-configurable settings passed via the `settings` constructor argument using `DeepgramHttpTTSService.Settings(...)`. These can be updated mid-conversation with `TTSUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `None` | Model identifier. *(Inherited.)* |
| `voice` | `str` | `"aura-2-helena-en"` | Voice identifier. *(Inherited.)* |
| `language` | `Language \| str` | `None` | Language used to split text into sentences; not sent to Deepgram. *(Inherited.)* |
| `speed` | `float \| None` | `None` | Speech-rate multiplier, from 0.7 to 1.5. `None` leaves Aura at its default rate. Supported by Aura-2 English and Spanish voices; Deepgram recommends ≥ 0.9 for Spanish. |

### DeepgramSageMakerTTSService

**endpoint\_name** `str` *required*

Name of the SageMaker endpoint with Deepgram TTS model deployed.

**region** `str` *required*

AWS region where the SageMaker endpoint is deployed (e.g., `"us-east-2"`).

**voice** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=DeepgramSageMakerTTSService.Settings(voice=...)` instead.

**settings** `DeepgramSageMakerTTSService.Settings` (default: None)

Service settings. See [DeepgramSageMakerTTSService
Settings](#deepgramsagemakerttsservice-settings) below.

**sample\_rate** `int` (default: None)

Output audio sample rate in Hz. When `None`, uses the pipeline's configured
sample rate.

**encoding** `str` (default: linear16)

Audio encoding format. Pipecat passes the returned audio on as 16-bit PCM
without decoding it, so only `"linear16"` plays correctly.

#### DeepgramSageMakerTTSService Settings

Settings passed via the `settings` constructor argument using `DeepgramSageMakerTTSService.Settings(...)`. A `voice` change sent with `TTSUpdateSettingsFrame` isn't applied: the session keeps the voice it was opened with. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `None` | Model identifier. *(Inherited.)* |
| `voice` | `str` | `"aura-2-helena-en"` | Voice identifier. *(Inherited.)* |
| `language` | `Language \| str` | `None` | Language used to split text into sentences; not sent to Deepgram. *(Inherited.)* |

## Usage

### Basic Setup

```python theme={null}
import os

from pipecat.services.deepgram.tts import DeepgramTTSService

tts = DeepgramTTSService(
    api_key=os.getenv("DEEPGRAM_API_KEY"),
    settings=DeepgramTTSService.Settings(
        voice="aura-2-helena-en",
    ),
)
```

### Flux Service

```python theme={null}
from pipecat.services.deepgram.flux.tts import DeepgramFluxTTSService

tts = DeepgramFluxTTSService(
    api_key=os.getenv("DEEPGRAM_API_KEY"),
    settings=DeepgramFluxTTSService.Settings(
        voice="flux-heather-en",
        speed=1.05,
        expressivity=1,
    ),
)
```

To aggregate text into sentences before synthesis instead of streaming tokens, pass `text_aggregation_mode`:

```python theme={null}
from pipecat.services.tts_service import TextAggregationMode

tts = DeepgramFluxTTSService(
    api_key=os.getenv("DEEPGRAM_API_KEY"),
    text_aggregation_mode=TextAggregationMode.SENTENCE,
    settings=DeepgramFluxTTSService.Settings(
        voice="flux-heather-en",
    ),
)
```

### Flux HTTP Service

```python theme={null}
import aiohttp

from pipecat.services.deepgram.flux.tts import DeepgramFluxHttpTTSService

async with aiohttp.ClientSession() as session:
    tts = DeepgramFluxHttpTTSService(
        api_key=os.getenv("DEEPGRAM_API_KEY"),
        aiohttp_session=session,
        settings=DeepgramFluxHttpTTSService.Settings(
            voice="flux-anjali-hi",
        ),
    )
```

### Flux SageMaker Service

```python theme={null}
from pipecat.services.deepgram.flux.sagemaker.tts import DeepgramFluxSageMakerTTSService

tts = DeepgramFluxSageMakerTTSService(
    endpoint_name=os.getenv("SAGEMAKER_TTS_ENDPOINT_NAME"),
    region=os.getenv("AWS_REGION"),
    settings=DeepgramFluxSageMakerTTSService.Settings(
        voice="flux-cole-en",
        speed=1.05,
    ),
)
```

### HTTP Service

```python theme={null}
import aiohttp
from pipecat.services.deepgram.tts import DeepgramHttpTTSService

async with aiohttp.ClientSession() as session:
    tts = DeepgramHttpTTSService(
        api_key=os.getenv("DEEPGRAM_API_KEY"),
        settings=DeepgramHttpTTSService.Settings(
            voice="aura-2-helena-en",
        ),
        aiohttp_session=session,
    )
```

### SageMaker Service

```python theme={null}
from pipecat.services.deepgram.sagemaker.tts import DeepgramSageMakerTTSService

tts = DeepgramSageMakerTTSService(
    endpoint_name=os.getenv("SAGEMAKER_TTS_ENDPOINT_NAME"),
    region=os.getenv("AWS_REGION"),
    settings=DeepgramSageMakerTTSService.Settings(
        voice="aura-2-helena-en",
    ),
)
```

## Notes

* **Choosing a service**: The Aura WebSocket service (`DeepgramTTSService`) and Aura SageMaker service (`DeepgramSageMakerTTSService`) both support real-time streaming with interruption handling, making them suitable for interactive conversations. The HTTP service (`DeepgramHttpTTSService`) is simpler but processes each request as a batch. The Flux services (`DeepgramFluxTTSService` and `DeepgramFluxSageMakerTTSService`) are streaming-first options built for voice agents, with token-level streaming and cross-turn prosody state. `DeepgramFluxHttpTTSService` synthesizes each request as a batch with no cross-turn prosody state, so use it where a streaming service doesn't fit.
* **Encoding validation**: The WebSocket service validates the `encoding` parameter at initialization and raises a `ValueError` for unsupported formats.
* **SageMaker deployment**: The SageMaker services (`DeepgramSageMakerTTSService` and `DeepgramFluxSageMakerTTSService`) require a Deepgram TTS model deployed to an AWS SageMaker endpoint. See the [Deepgram SageMaker deployment guide](https://developers.deepgram.com/docs/deploy-amazon-sagemaker) for setup instructions.
* **Refused connections**: When Deepgram refuses the WebSocket connection (an out-of-range setting, a bad API key), the `ErrorFrame` and the `on_connection_error` event carry Deepgram's reason, such as `Deepgram refused the connection (HTTP 400): 'speed' must be within documented range.` `DeepgramTTSService` and `DeepgramFluxTTSService` are then unusable, so a configured failover can take over. A rate limit (429) or server error (5xx) is retried.
* **Pronunciation hints**: Aura-2 services (`DeepgramTTSService`, `DeepgramHttpTTSService`, and `DeepgramSageMakerTTSService`) support inline pronunciation objects for English and Spanish. Flux's inline pronunciation markup is Early Access and is rejected with a fatal `DATA-0002` on any connection whose `speed` is not 1.0, so `pronunciation_transform_ipa()` speaks words as written. See the [voice controls documentation](https://developers.deepgram.com/docs/tts-voice-controls) for which controls each model supports.

### Flux notes

* **Token Streaming**: By default (`TextAggregationMode.TOKEN`), LLM tokens are sent to Flux immediately without buffering for sentence boundaries. Flux internally determines synthesis boundaries, so aggregating sentences typically only adds latency.
* **Cross-Turn Prosody**: Flux maintains acoustic state across turns on a single connection, preserving prosody and pacing throughout the conversation. This state survives interruptions and persists for the life of the connection (or until the server's one-hour session timeout).
* **Interruption Handling**: Interruptions are handled by sending Flux's `Interrupt` message to cancel the active turn without closing the connection, so the cross-turn acoustic state that keeps a voice consistent survives a barge-in. Because an interruption no longer closes the connection, `on_connected` and `on_disconnected` stop firing on every barge-in.
* **Voice Controls**: `speed` (0.5 to 1.5) is applied to the open connection with Flux's `Configure` message, so a speed change keeps the cross-turn acoustic state. `expressivity` (-2 to 2) and `normalize_volume` are fixed when the connection opens, so a change reconnects.
* **Sample Rate**: The supported rates are 8000, 16000, 24000, 32000, 44100, and 48000 Hz. An unsupported rate is reported as a warning when connecting but does not raise a `ValueError`.
* **Audio Format**: Flux audio is always returned as linear PCM (`linear16`), the format used internally by Pipecat pipelines.

## Event Handlers

The WebSocket and SageMaker services (`DeepgramTTSService`, `DeepgramFluxTTSService`, `DeepgramSageMakerTTSService`, and `DeepgramFluxSageMakerTTSService`) support the standard [service connection events](https://docs.pipecat.ai/api-reference/server/events/service-events.md):

| Event | Description |
| - | - |
| `on_connected` | Connected to Deepgram (WebSocket or SageMaker) |
| `on_disconnected` | Disconnected from Deepgram |
| `on_connection_error` | Connection error occurred |

```python theme={null}
@tts.event_handler("on_connected")
async def on_connected(service):
    print("Connected to Deepgram")
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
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

# Twilio Frame Serializer

> TwilioFrameSerializer integrates Pipecat with Twilio's Media Streams WebSocket protocol for phone call audio.

## Overview

`TwilioFrameSerializer` enables integration with Twilio's Media Streams WebSocket protocol, allowing your Pipecat application to handle phone calls via Twilio's voice services with bidirectional audio conversion, DTMF event handling, and automatic call termination.

> [card] [Twilio Serializer API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.serializers.twilio.html)
>
> Pipecat's API methods for Twilio Media Streams integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat-examples/tree/main/twilio-chatbot)
>
> Complete telephony examples with Twilio

> [card] [Twilio Documentation](https://www.twilio.com/docs/voice/media-streams)
>
> Official Twilio Media Streams documentation

> [card] [Twilio Console](https://console.twilio.com/)
>
> Manage phone numbers and Media Stream configuration

## Installation

The `TwilioFrameSerializer` does not require any additional dependencies beyond the core Pipecat library:

```bash theme={null}
uv add "pipecat-ai"
```

## Prerequisites

### Twilio Account Setup

Before using TwilioFrameSerializer, you need:

1. **Twilio Account**: Sign up at [Twilio Console](https://console.twilio.com/)
2. **Phone Number**: Purchase a Twilio phone number with voice capabilities
3. **Media Streams**: Configure your phone number to use Media Streams
4. **Webhook Configuration**: Set up webhook endpoints for call handling

### Required Environment Variables

* `TWILIO_ACCOUNT_SID`: Your Twilio Account SID for authentication
* `TWILIO_AUTH_TOKEN`: Your Twilio Auth Token for API operations

### Required Configuration

* **Stream SID**: Provided by Twilio during Media Stream connection
* **Call SID**: Required for automatic call termination (optional)

### Key Features

* **Bidirectional Audio**: Convert between Pipecat and Twilio audio formats
* **DTMF Handling**: Process touch-tone events from callers
* **Auto Hang-up**: Terminate calls via Twilio's REST API
* **μ-law Encoding**: Handle Twilio's standard audio encoding format

## Configuration

**stream\_sid** `str` *required*

The Twilio Media Stream SID.

**call\_sid** `str` (default: None)

The associated Twilio Call SID. Required when `auto_hang_up` is enabled.

**account\_sid** `str` (default: None)

Twilio account SID. Required when `auto_hang_up` is enabled.

**auth\_token** `str` (default: None)

Twilio Auth Token. When `auto_hang_up` is enabled, provide either this or
`api_key_sid` and `api_key_secret`, not both.

**api\_key\_sid** `str` (default: None)

Twilio API key SID (starts with `SK`). Alternative to `auth_token` for auto
hang-up. Keyword-only; must be provided with `api_key_secret`.

**api\_key\_secret** `str` (default: None)

Twilio API key secret. Keyword-only; must be provided with `api_key_sid`.

**region** `str` (default: None)

Twilio region (e.g., `"au1"`, `"ie1"`). Must be specified together with `edge`
when `base_url` is not provided.

**edge** `str` (default: None)

Twilio edge location (e.g., `"sydney"`, `"dublin"`). Must be specified
together with `region` when `base_url` is not provided.

**base\_url** `str` (default: None)

REST API base URL (scheme + host, e.g., `https://api.twilio.com`) used for
auto hang-up. Defaults to the host derived from `region`/`edge`. Set this to
target a Twilio-API-compatible backend or a self-hosted server.

**params** `InputParams` (default: None)

Configuration parameters for audio and hang-up behavior. See
[InputParams](#inputparams) below.

### InputParams

| Parameter | Type | Default | Description |
| - | - | - | - |
| `audio_in_sample_rate` | `int` | `8000` | Sample rate of the audio Twilio sends (Hz). Incoming audio is converted to the pipeline's input rate. |
| `audio_out_sample_rate` | `int` | `8000` | Sample rate of the audio sent to Twilio (Hz). |
| `twilio_sample_rate` | `int \| None` | `None` | *Deprecated since 1.16.0.* Use `audio_in_sample_rate` and `audio_out_sample_rate` instead. Removed in 2.0.0. |
| `sample_rate` | `int \| None` | `None` | *Deprecated since 1.16.0.* Has no effect: incoming audio is converted to `PipelineParams.audio_in_sample_rate`. Removed in 2.0.0. |
| `auto_hang_up` | `bool` | `True` | Whether to automatically terminate the call on `EndFrame` or `CancelFrame`. |
| `ignore_rtvi_messages` | `bool` | `True` | Whether to ignore RTVI protocol messages during serialization. |
| `resampler_clear_after_secs` | `float \| None` | `0.2` | *Deprecated since 1.16.0.* Has no effect. No replacement. Removed in 2.0.0. |

## Usage

### Basic Setup

```python theme={null}
import os

from pipecat.serializers.twilio import TwilioFrameSerializer
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketParams,
    FastAPIWebsocketTransport,
)

serializer = TwilioFrameSerializer(
    stream_sid=stream_sid,
    call_sid=call_sid,
    account_sid=os.getenv("TWILIO_ACCOUNT_SID"),
    auth_token=os.getenv("TWILIO_AUTH_TOKEN"),
)

transport = FastAPIWebsocketTransport(
    websocket=websocket,
    params=FastAPIWebsocketParams(
        audio_in_enabled=True,
        audio_out_enabled=True,
        add_wav_header=False,
        serializer=serializer,
    )
)
```

### Without Auto Hang-up

```python theme={null}
serializer = TwilioFrameSerializer(
    stream_sid=stream_sid,
    params=TwilioFrameSerializer.InputParams(
        auto_hang_up=False,
    ),
)
```

## Notes

* **Auto hang-up requires credentials**: When `auto_hang_up` is enabled (the default), you must provide `call_sid`, `account_sid`, and either `auth_token` or both `api_key_sid` and `api_key_secret`. A `ValueError` is raised at initialization if any are missing, if `auth_token` is combined with any part of an API key, or if only one of `api_key_sid` and `api_key_secret` is given. Credentials must belong to the configured `region`, since each Twilio region has its own Auth Token and API keys.
* **Region and edge pairing**: When `base_url` is not provided, both `region` and `edge` must be specified together if either is set. Twilio's API uses the FQDN format `api.{edge}.{region}.twilio.com`. This requirement does not apply when `base_url` is provided, since `base_url` is used verbatim and ignores `region`/`edge`.
* **Audio format**: Twilio uses 8kHz mu-law (PCMU) audio encoding. The serializer automatically converts between this format and Pipecat's PCM audio.
* **DTMF support**: Touch-tone digit events from callers are converted to `InputDTMFFrame` objects.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
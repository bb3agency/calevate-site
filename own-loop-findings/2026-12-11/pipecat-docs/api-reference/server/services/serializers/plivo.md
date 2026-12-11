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

# Plivo Frame Serializer

> PlivoFrameSerializer integrates Pipecat with Plivo's Audio Streaming WebSocket protocol for telephony bots.

## Overview

`PlivoFrameSerializer` enables integration with Plivo's Audio Streaming WebSocket protocol, allowing your Pipecat application to handle phone calls via Plivo's voice services with bidirectional audio conversion, DTMF event handling, and automatic call termination.

> [card] [Plivo Serializer API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.serializers.plivo.html)
>
> Pipecat's API methods for Plivo Audio Streaming integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat-examples/tree/main/plivo-chatbot)
>
> Complete telephony examples with Plivo

> [card] [Plivo Documentation](https://www.plivo.com/docs/voice/api/stream/)
>
> Official Plivo Audio Streaming documentation

> [card] [Plivo Console](https://console.plivo.com/)
>
> Manage phone numbers and streaming configuration

## Installation

The `PlivoFrameSerializer` does not require any additional dependencies beyond the core Pipecat library:

```bash theme={null}
uv add "pipecat-ai"
```

## Prerequisites

### Plivo Account Setup

Before using PlivoFrameSerializer, you need:

1. **Plivo Account**: Sign up at [Plivo Console](https://console.plivo.com/)
2. **Phone Number**: Purchase a Plivo phone number with voice capabilities
3. **Audio Streaming**: Configure your phone number for WebSocket streaming
4. **Webhook Configuration**: Set up webhook endpoints for call handling

### Required Environment Variables

* `PLIVO_AUTH_ID`: Your Plivo Auth ID for authentication
* `PLIVO_AUTH_TOKEN`: Your Plivo Auth Token for API operations

### Required Configuration

* **Stream ID**: Provided by Plivo during Audio Streaming connection
* **Call ID**: Required for automatic call termination (optional)

### Key Features

* **Bidirectional Audio**: Convert between Pipecat and Plivo audio formats
* **DTMF Handling**: Process touch-tone events from callers
* **Auto Hang-up**: Terminate calls via Plivo's REST API
* **μ-law Encoding**: Handle Plivo's standard audio encoding format

## Configuration

**stream\_id** `str` *required*

The Plivo Stream ID.

**call\_id** `str` (default: None)

The associated Plivo Call ID. Required when `auto_hang_up` is enabled.

**auth\_id** `str` (default: None)

Plivo auth ID. Required when `auto_hang_up` is enabled.

**auth\_token** `str` (default: None)

Plivo auth token. Required when `auto_hang_up` is enabled.

**params** `InputParams` (default: None)

Configuration parameters for audio and hang-up behavior. See
[InputParams](#inputparams) below.

### InputParams

| Parameter | Type | Default | Description |
| - | - | - | - |
| `audio_in_sample_rate` | `int` | `8000` | Sample rate of the audio Plivo sends (Hz). Incoming audio is converted to the pipeline's input rate. |
| `audio_out_sample_rate` | `int` | `8000` | Sample rate of the audio sent to Plivo (Hz). |
| `plivo_sample_rate` | `int \| None` | `None` | *Deprecated since 1.16.0.* Use `audio_in_sample_rate` and `audio_out_sample_rate` instead. Removed in 2.0.0. |
| `sample_rate` | `int \| None` | `None` | *Deprecated since 1.16.0.* Has no effect: incoming audio is converted to `PipelineParams.audio_in_sample_rate`. Removed in 2.0.0. |
| `auto_hang_up` | `bool` | `True` | Whether to automatically terminate the call on `EndFrame` or `CancelFrame`. |
| `ignore_rtvi_messages` | `bool` | `True` | Whether to ignore RTVI protocol messages during serialization. |
| `resampler_clear_after_secs` | `float \| None` | `0.2` | *Deprecated since 1.16.0.* Has no effect. No replacement. Removed in 2.0.0. |

## Usage

### Basic Setup

```python theme={null}
import os

from pipecat.serializers.plivo import PlivoFrameSerializer
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketParams,
    FastAPIWebsocketTransport,
)

serializer = PlivoFrameSerializer(
    stream_id=stream_id,
    call_id=call_id,
    auth_id=os.getenv("PLIVO_AUTH_ID"),
    auth_token=os.getenv("PLIVO_AUTH_TOKEN"),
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
serializer = PlivoFrameSerializer(
    stream_id=stream_id,
    params=PlivoFrameSerializer.InputParams(
        auto_hang_up=False,
    ),
)
```

## Notes

* **Auto hang-up requires credentials**: When `auto_hang_up` is enabled (the default), you must provide `call_id`, `auth_id`, and `auth_token`. A `ValueError` is raised at initialization if any are missing.
* **Audio format**: Plivo uses 8kHz mu-law (PCMU) audio encoding. The serializer automatically converts between this format and Pipecat's PCM audio.
* **DTMF support**: Touch-tone digit events from callers are converted to `InputDTMFFrame` objects.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
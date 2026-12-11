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

# Exotel Frame Serializer

> ExotelFrameSerializer integrates Pipecat pipelines with Exotel's WebSocket media streaming protocol for phone calls.

## Overview

`ExotelFrameSerializer` enables integration with Exotel's WebSocket media streaming protocol, allowing your Pipecat application to handle phone calls via Exotel's voice services with bidirectional audio conversion and DTMF event handling for Indian telephony infrastructure.

> [card] [Exotel Serializer API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.serializers.exotel.html)
>
> Pipecat's API methods for Exotel WebSocket integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat-examples/tree/main/exotel-chatbot)
>
> Complete telephony examples with Exotel

> [card] [Exotel Documentation](https://developer.exotel.com/)
>
> Official Exotel developer documentation

## Installation

The `ExotelFrameSerializer` does not require any additional dependencies beyond the core Pipecat library:

```bash theme={null}
uv add "pipecat-ai"
```

## Prerequisites

### Exotel Account Setup

Before using ExotelFrameSerializer, you need:

1. **Exotel Account**: Sign up at [Exotel Console](https://my.exotel.com/auth/register)
2. **Phone Number**: Purchase an Exotel phone number with voice capabilities
3. **Media Streaming**: Configure your phone number for WebSocket streaming
4. **Webhook Configuration**: Set up webhook endpoints for call handling

### Required Configuration

* **Stream ID**: Provided by Exotel during WebSocket connection
* **Call SID**: Associated Exotel Call SID (optional)

### Key Features

* **Bidirectional Audio**: Convert between Pipecat and Exotel audio formats
* **DTMF Handling**: Process touch-tone events from callers
* **Indian Telephony**: Optimized for Indian voice infrastructure
* **WebSocket Streaming**: Real-time audio streaming via WebSocket protocol

## Configuration

**stream\_sid** `str` *required*

The Exotel Media Stream SID.

**call\_sid** `str` (default: None)

The associated Exotel Call SID (optional).

**params** `InputParams` (default: None)

Configuration parameters for audio settings. See [InputParams](#inputparams)
below.

### InputParams

| Parameter | Type | Default | Description |
| - | - | - | - |
| `audio_in_sample_rate` | `int` | `8000` | Sample rate of the audio Exotel sends (Hz). Incoming audio is converted to the pipeline's input rate. |
| `audio_out_sample_rate` | `int` | `8000` | Sample rate of the audio sent to Exotel (Hz). |
| `exotel_sample_rate` | `int \| None` | `None` | *Deprecated since 1.16.0.* Use `audio_in_sample_rate` and `audio_out_sample_rate` instead. Removed in 2.0.0. |
| `sample_rate` | `int \| None` | `None` | *Deprecated since 1.16.0.* Has no effect: incoming audio is converted to `PipelineParams.audio_in_sample_rate`. Removed in 2.0.0. |
| `ignore_rtvi_messages` | `bool` | `True` | Whether to ignore RTVI protocol messages during serialization. |
| `resampler_clear_after_secs` | `float \| None` | `0.2` | *Deprecated since 1.16.0.* Has no effect. No replacement. Removed in 2.0.0. |

## Usage

### Basic Setup

```python theme={null}
from pipecat.serializers.exotel import ExotelFrameSerializer
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketParams,
    FastAPIWebsocketTransport,
)

serializer = ExotelFrameSerializer(
    stream_sid=stream_sid,
    call_sid=call_sid,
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

## Notes

* **Linear PCM audio**: Exotel uses raw 16-bit linear PCM audio, not mu-law encoding. The serializer handles resampling between Exotel's sample rate and the pipeline rate.
* **No auto hang-up**: Unlike Twilio and Plivo, the Exotel serializer does not include automatic call termination.
* **DTMF support**: Touch-tone digit events from callers are converted to `InputDTMFFrame` objects.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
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

# Genesys AudioHook Serializer

> GenesysAudioHookSerializer connects Pipecat to Genesys Cloud Contact Center via the AudioHook WebSocket protocol.

## Overview

`GenesysAudioHookSerializer` enables integration with Genesys Cloud Contact Center via the AudioHook protocol (v2), allowing your Pipecat application to handle contact center interactions with bidirectional audio streaming, DTMF event handling, barge-in support, and Architect flow variable passing.

> [card] [Genesys Serializer API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.serializers.genesys.html)
>
> Pipecat's API methods for Genesys AudioHook integration

> [card] [Genesys AudioHook Documentation](https://developer.genesys.cloud/devapps/audiohook)
>
> Official Genesys AudioHook protocol reference

## Installation

The `GenesysAudioHookSerializer` does not require any additional dependencies beyond the core Pipecat library:

```bash theme={null}
uv add "pipecat-ai"
```

## Prerequisites

### Genesys Cloud Setup

Before using GenesysAudioHookSerializer, you need:

1. **Genesys Cloud Organization**: Access to a Genesys Cloud org with AudioHook enabled
2. **AudioHook Integration**: Configure an AudioHook integration in Genesys Cloud admin
3. **Architect Flow**: Create an Architect flow that uses the AudioHook action to connect calls to your Pipecat application
4. **WebSocket Endpoint**: A publicly accessible WebSocket endpoint for Genesys to connect to

### Key Features

* **Bidirectional Audio**: Stream audio between Genesys and Pipecat in PCMU format at 8kHz
* **Protocol Handshake**: Automatic handling of open/opened, close/closed, and ping/pong messages
* **DTMF Handling**: Process touch-tone events from callers
* **Barge-in Support**: Notify Genesys when the user interrupts bot audio
* **Pause/Resume**: Handle hold scenarios, and pause or resume the stream from your bot
* **Architect Variables**: Pass input/output variables between Architect flows and your bot
* **Stereo Support**: Process external (customer) audio, internal (agent) audio, or both channels

## Configuration

**params** `InputParams` (default: None)

Configuration parameters for audio and protocol behavior. See
[InputParams](#inputparams) below.

### InputParams

| Parameter | Type | Default | Description |
| - | - | - | - |
| `audio_in_sample_rate` | `int` | `8000` | Sample rate of the audio Genesys sends (Hz). Incoming audio is converted to the pipeline's input rate. |
| `audio_out_sample_rate` | `int` | `8000` | Sample rate of the audio sent to Genesys (Hz). |
| `genesys_sample_rate` | `int \| None` | `None` | *Deprecated since 1.16.0.* Use `audio_in_sample_rate` and `audio_out_sample_rate` instead. Removed in 2.0.0. |
| `sample_rate` | `int \| None` | `None` | *Deprecated since 1.16.0.* Has no effect: incoming audio is converted to `PipelineParams.audio_in_sample_rate`. Removed in 2.0.0. |
| `channel` | `AudioHookChannel` | `"external"` | Which audio channels to process: `"external"` (customer), `"internal"` (agent), or `"both"` (stereo). |
| `media_format` | `AudioHookMediaFormat` | `"PCMU"` | Audio format: `"PCMU"` (mu-law) or `"L16"` (16-bit linear PCM). |
| `process_external` | `bool` | `True` | Whether to process external (customer) audio. |
| `process_internal` | `bool` | `False` | Whether to process internal (agent) audio. |
| `supported_languages` | `list[str]` | `None` | List of language codes the bot supports (e.g., `["en-US", "es-ES"]`). |
| `selected_language` | `str` | `None` | Default language code to use. |
| `start_paused` | `bool` | `False` | Whether Genesys starts the audio stream paused. Send `create_resume_request()` to start it. |
| `ignore_rtvi_messages` | `bool` | `True` | Whether to ignore RTVI protocol messages during serialization. |
| `resampler_clear_after_secs` | `float \| None` | `0.2` | *Deprecated since 1.16.0.* Has no effect. No replacement. Removed in 2.0.0. |

## Usage

### Basic Setup

```python theme={null}
from pipecat.serializers.genesys import GenesysAudioHookSerializer
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketTransport,
    FastAPIWebsocketParams,
)

serializer = GenesysAudioHookSerializer()

transport = FastAPIWebsocketTransport(
    websocket=websocket,
    params=FastAPIWebsocketParams(
        audio_in_enabled=True,
        audio_out_enabled=True,
        serializer=serializer,
        audio_out_10ms_chunks=20,
    ),
)
```

### With Language Support

```python theme={null}
serializer = GenesysAudioHookSerializer(
    params=GenesysAudioHookSerializer.InputParams(
        supported_languages=["en-US", "es-ES", "fr-FR"],
        selected_language="en-US",
    )
)
```

### Accessing Call Metadata

After the AudioHook session opens, you can access call metadata from the serializer:

```python theme={null}
# Participant info (ani, dnis, etc.)
participant = serializer.participant

# Custom input variables from the Architect flow
input_vars = serializer.input_variables

# Conversation and session IDs
conversation_id = serializer.conversation_id
session_id = serializer.session_id
```

### Setting Output Variables

Output variables are passed back to the Genesys Architect flow when the session closes, allowing your bot to influence downstream call routing and logic:

```python theme={null}
# Set variables during the conversation
serializer.set_output_variables({
    "intent": "billing_inquiry",
    "customer_verified": True,
    "summary": "Customer asked about their bill",
    "transfer_to": "billing_queue",
})
```

### Server-Initiated Disconnect

To disconnect the session from the server side (e.g., when the bot has finished):

```python theme={null}
from pipecat.frames.frames import OutputTransportMessageUrgentFrame

# Send a disconnect message through the pipeline
disconnect_msg = serializer.create_disconnect_message(
    reason="completed",
    action="transfer",
    output_variables={"intent": "resolved"},
)
await worker.queue_frame(OutputTransportMessageUrgentFrame(message=disconnect_msg))
```

### Event Handlers

The serializer emits an event for each AudioHook message it receives from Genesys: `on_open`, `on_close`, `on_ping`, `on_paused`, `on_resumed`, `on_update` (participant or configuration changes), `on_error`, and `on_dtmf`. Each handler receives the serializer and the Genesys message as a dict:

```python theme={null}
@serializer.event_handler("on_open")
async def on_open(serializer, message):
    logger.info(f"Session opened: {serializer.conversation_id}")

@serializer.event_handler("on_close")
async def on_close(serializer, message):
    logger.info("Session closing")

@serializer.event_handler("on_dtmf")
async def on_dtmf(serializer, message):
    digit = message.get("parameters", {}).get("digit")
    logger.info(f"DTMF digit pressed: {digit}")

@serializer.event_handler("on_paused")
async def on_paused(serializer, message):
    logger.info("Audio paused (caller on hold)")

@serializer.event_handler("on_resumed")
async def on_resumed(serializer, message):
    logger.info("Audio resumed")
```

`on_pause` is also emitted when Genesys pauses the stream.

**on\_pause** `event` *deprecated*

*Deprecated since 1.16.0, removed in 2.0.0.* Use `on_paused` instead.

## Frames

**Sent to the serializer:**

| Frame | Fields | Effect |
| - | - | - |
| `EndFrame`, `CancelFrame` | | Sends a `disconnect` message with reason `"completed"`, action `"transfer"`, and the output variables |
| `InterruptionFrame` | | Sends a barge-in event, so Genesys stops playing the audio it has queued |
| `OutputTransportMessageFrame`, `OutputTransportMessageUrgentFrame` | `message` | Sends `message` as JSON when it is a `dict` with a `"version"` field, as the serializer's messages are. Other messages are dropped |

**Pushed by the serializer:**

| Frame | Fields | Meaning |
| - | - | - |
| `InputDTMFFrame` | `button` | The caller pressed a keypad key |

## Methods

### create\_pause\_request()

```python theme={null}
def create_pause_request() -> dict[str, Any]
```

Returns a `pause` message asking Genesys to pause the audio stream. Genesys answers with `paused`, which pauses the session. Send it in an `OutputTransportMessageUrgentFrame`:

```python theme={null}
await worker.queue_frame(
    OutputTransportMessageUrgentFrame(message=serializer.create_pause_request())
)
```

### create\_resume\_request()

```python theme={null}
def create_resume_request() -> dict[str, Any]
```

Returns a `resume` message asking Genesys to resume the audio stream. Genesys answers with `resumed`, which resumes the session. Send it in an `OutputTransportMessageUrgentFrame`, including to start a session opened with `start_paused=True`:

```python theme={null}
await worker.queue_frame(
    OutputTransportMessageUrgentFrame(message=serializer.create_resume_request())
)
```

### create\_resumed\_response()

```python theme={null}
def create_resumed_response() -> dict[str, Any]
```

*Deprecated since 1.16.0, removed in 2.0.0.* Use `create_resume_request()` instead.

## Protocol Details

### AudioHook v2 Protocol

The Genesys AudioHook protocol uses WebSocket connections with two frame types:

* **Text frames**: JSON control messages for session lifecycle (open, close, ping, pause, resume, etc.)
* **Binary frames**: Raw audio data in PCMU or L16 format

### Message Flow

A typical session follows this sequence:

1. Genesys connects to your WebSocket endpoint
2. Genesys sends an `open` message with session metadata
3. The serializer automatically responds with `opened`
4. Bidirectional audio streaming begins via binary frames
5. Genesys sends periodic `ping` messages; the serializer responds with `pong`
6. When the call ends, Genesys sends `close`; the serializer responds with `closed` (including any output variables)

### Audio Format

* **Default encoding**: PCMU (mu-law) at 8kHz mono
* **Automatic resampling**: The serializer converts between the 8kHz Genesys format and your pipeline's sample rate using Pipecat's built-in resampling
* **Stereo handling**: When channel is set to `"both"`, Genesys sends stereo audio with external (customer) on the left channel and internal (agent) on the right. The serializer extracts the external channel for processing.

## Notes

* **Fixed packet size**: Set `audio_out_10ms_chunks=20` on your transport parameters. This sends outbound audio in 200 ms packets, since Genesys rate-limits incoming messages.
* **No extra dependencies**: The serializer uses Pipecat's built-in G.711 conversion functions (`pcm_to_ulaw`, `ulaw_to_pcm` in `pipecat.audio.g711`) and audio resampler.
* **Pause/resume**: When Genesys pauses the stream (e.g., caller placed on hold) it sends `paused`, and the serializer drops incoming and outgoing audio until Genesys sends `resumed`. Use `create_pause_request()` and `create_resume_request()` to ask Genesys to pause or resume.
* **Output variables**: Variables set via `set_output_variables()` are included in the `closed` response when Genesys terminates the session. These variables become available in the Architect flow for routing decisions.
* **L16 format**: The serializer accepts `AudioHookMediaFormat.L16` as a configuration option but drops all audio in both directions with it. Use PCMU (the default).


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
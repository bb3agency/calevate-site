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

# Vonage Video Connector Transport

> VonageVideoConnectorTransport provides real-time WebRTC audio and video for Pipecat using the Vonage Video API.

## Overview

`VonageVideoConnectorTransport` provides real-time WebRTC audio and video communication using the Vonage Video API. It handles bidirectional media streams, participant management, and session lifecycle events, enabling you to build AI-powered applications that participate in Vonage Video sessions.

> [!WARNING]
>
> The Vonage Video Connector library runs on Linux AMD64 and ARM64 platforms
> only (Python 3.11 to 3.14).

> [card] [VonageVideoConnectorTransport API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.transports.vonage.video_connector.html)
>
> Pipecat's API methods for Vonage Video Connector integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/transports/transports-vonage.py)
>
> Complete Vonage Video Connector voice agent example

> [card] [Vonage Video API Documentation](https://developer.vonage.com/en/video/overview)
>
> Official Vonage Video API documentation and guides

> [card] [Vonage Dashboard](https://ui.idp.vonage.com/ui/auth/registration)
>
> Sign up for Vonage API access and application management

## Installation

To use `VonageVideoConnectorTransport`, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[vonage-video-connector]"
```

> [!NOTE]
>
> The `vonage-video-connector` extra installs the Vonage Video Connector native
> library, which is only available on Linux AMD64 and ARM64 with Python 3.11 to
> 3.14.

## Prerequisites

### Vonage Account Setup

Before using `VonageVideoConnectorTransport`, you need:

1. **Vonage Account**: Sign up at [Vonage Dashboard](https://ui.idp.vonage.com/ui/auth/registration)
2. **Application**: Create a Vonage Video API application in the dashboard
3. **Session**: Create a Vonage Video session (via the server SDK or REST API)
4. **Token**: Generate a participant token for the session

> [!TIP]
>
> The [Vonage Video Playground](https://tools.vonage.com/video/playground) is an
> easy way to create a session and generate a token for testing — no code
> required.

### Required Environment Variables

* `VONAGE_APPLICATION_ID`: Your Vonage Video application ID
* `VONAGE_SESSION_ID`: The ID of the Video API session to join
* `VONAGE_TOKEN`: A valid participant token for the session

### Key Features

* **Vonage Video API**: Integrate with Vonage's managed WebRTC infrastructure
* **Audio and Video I/O**: Bidirectional audio and video streaming
* **Captions**: Receive real-time transcription frames from session participants
* **Individual Audio Streams**: Subscribe to per-participant audio instead of, or in addition to, the session-level mix
* **Participant Management**: Stream subscription and participant lifecycle events
* **Auto-subscription**: Optionally auto-subscribe to incoming audio, video, and captions streams
* **Interruption Handling**: Automatic media buffer clearing on pipeline interruptions

## Configuration

### VonageVideoConnectorTransport

**application\_id** `str` *required*

Your Vonage Video API application identifier.

**session\_id** `str` *required*

The ID of the Vonage Video session to connect to.

**token** `str` *required*

A valid participant token for the session.

**params** `VonageVideoConnectorTransportParams` *required*

Transport configuration parameters. See
[VonageVideoConnectorTransportParams](#vonagevideoconnectortransportparams)
below and
[TransportParams](https://docs.pipecat.ai/api-reference/server/services/transport/transport-params.md)
for inherited base parameters.

### VonageVideoConnectorTransportParams

Inherits all parameters from [TransportParams](https://docs.pipecat.ai/api-reference/server/services/transport/transport-params.md) (audio, video settings) with these additional fields:

**publisher\_name** `str` (default: "Bot")

Display name for the bot's published stream in the session.

**publisher\_enable\_opus\_dtx** `bool` (default: False)

Whether to enable Opus Discontinuous Transmission (DTX) for the publisher
audio, which reduces bandwidth when no audio is being sent.

**session\_enable\_migration** `bool` (default: False)

Whether to enable session migration, allowing the connection to survive
network changes.

**audio\_in\_auto\_subscribe** `bool` (default: True)

Whether to automatically subscribe to incoming audio streams from session
participants.

**audio\_in\_frame\_source** `AudioInFrameSource` (default: AudioInFrameSource.MIXED)

Which incoming audio frames the transport emits: `AudioInFrameSource.MIXED`
for the session-wide mixed `InputAudioRawFrame`,
`AudioInFrameSource.INDIVIDUAL` for per-participant `UserAudioRawFrame`s, or
`AudioInFrameSource.BOTH`.

**video\_in\_auto\_subscribe** `bool` (default: False)

Whether to automatically subscribe to incoming video streams from session
participants. Requires `video_in_enabled` to be `True`.

**captions\_in\_enabled** `bool` (default: False)

Whether to enable captions input. When enabled, the transport will process
incoming transcription frames from subscribers.

**captions\_in\_auto\_subscribe** `bool` (default: False)

Whether to automatically subscribe to incoming captions streams from session
participants. Requires `captions_in_enabled` to be `True`.

**video\_in\_preferred\_resolution** `tuple[int, int]` (default: None)

Preferred `(width, height)` resolution for auto-subscribed video input
streams.

**video\_in\_preferred\_framerate** `int` (default: None)

Preferred framerate for auto-subscribed video input streams.

**clear\_buffers\_on\_interruption** `bool` (default: True)

Whether to clear media buffers in the Vonage Video Connector when an
`InterruptionFrame` is received. Enable this for conversational AI
applications that need to stop playback immediately when the user interrupts;
disable it for recording or streaming scenarios where all media should be
preserved.

**video\_connector\_log\_level** `str` (default: "INFO")

Log level for the Vonage Video Connector native library. Accepted values:
`"DEBUG"`, `"INFO"`, `"WARNING"`, `"ERROR"`.

### SubscribeSettings

Used with `subscribe_to_stream()` to control per-stream subscription quality when `audio_in_auto_subscribe`, `video_in_auto_subscribe`, or `captions_in_auto_subscribe` are disabled.

**subscribe\_to\_audio** `bool` (default: True)

Whether to subscribe to the stream's audio track.

**subscribe\_to\_video** `bool` (default: False)

Whether to subscribe to the stream's video track. Video frames reach the
pipeline only when `video_in_enabled` is `True`.

**subscribe\_to\_captions** `bool` (default: False)

Whether to subscribe to the stream's captions track. Captions reach the
pipeline only when `captions_in_enabled` is `True`.

**preferred\_resolution** `tuple[int, int]` (default: None)

Preferred `(width, height)` resolution for the subscribed video track. The
server provides the closest available quality if the exact resolution is
unavailable.

**preferred\_framerate** `int` (default: None)

Preferred framerate for the subscribed video track.

## Usage

`VonageVideoConnectorTransport` connects your Pipecat bot to a Vonage Video session where it can communicate with participants through audio and video streams. The transport handles session joining, stream subscription, and media conversion automatically.

Use `pipecat.runner.vonage.configure()` to read credentials from environment variables:

```python theme={null}
from pipecat.runner.vonage import configure
from pipecat.transports.vonage.video_connector import (
    VonageVideoConnectorTransport,
    VonageVideoConnectorTransportParams,
)

(application_id, session_id, token) = await configure()

transport = VonageVideoConnectorTransport(
    application_id,
    session_id,
    token,
    VonageVideoConnectorTransportParams(
        audio_in_enabled=True,
        audio_out_enabled=True,
        publisher_name="Bot",
    ),
)
```

See the [complete example](https://github.com/pipecat-ai/pipecat/blob/main/examples/transports/transports-vonage.py) for a full implementation including:

* Session credential configuration via environment variables
* Transport setup with audio input and output
* Pipeline integration with an LLM service
* Event handling to trigger the bot when a participant connects

### Subscribing to streams manually

When `audio_in_auto_subscribe`, `video_in_auto_subscribe`, or `captions_in_auto_subscribe` is disabled, subscribe to a specific participant's stream with `subscribe_to_stream()`, passing [SubscribeSettings](#subscribesettings) to control which tracks are received and at what quality. The `streamId` is available from the `on_participant_joined` event data.

```python theme={null}
from pipecat.transports.vonage.video_connector import SubscribeSettings

await transport.subscribe_to_stream(
    stream_id="participant_stream_id",
    params=SubscribeSettings(
        subscribe_to_audio=True,
        subscribe_to_video=True,
        subscribe_to_captions=True,
        preferred_resolution=(1280, 720),
        preferred_framerate=30,
    ),
)
```

### Receiving captions

Enable captions to receive real-time `TranscriptionFrame` and `InterimTranscriptionFrame` from participants. Each frame includes the `user_id` (stream ID) of the speaker.

```python theme={null}
transport = VonageVideoConnectorTransport(
    application_id,
    session_id,
    token,
    VonageVideoConnectorTransportParams(
        audio_in_enabled=True,
        audio_out_enabled=True,
        captions_in_enabled=True,
        captions_in_auto_subscribe=True,
    ),
)
```

### Individual audio streams

By default, audio input is received as a session-level mix of all participants. Set `audio_in_frame_source` to `AudioInFrameSource.INDIVIDUAL` or `AudioInFrameSource.BOTH` to receive per-subscriber `UserAudioRawFrame` frames with a `user_id` field identifying the source participant. This enables use cases like speaker diarization or per-participant processing.

```python theme={null}
from pipecat.transports.vonage.video_connector import (
    AudioInFrameSource,
    VonageVideoConnectorTransportParams,
)

params = VonageVideoConnectorTransportParams(
    audio_in_enabled=True,
    audio_in_frame_source=AudioInFrameSource.BOTH,
)
```

## Event Handlers

`VonageVideoConnectorTransport` provides event handlers for session lifecycle, participant stream management, and subscriber connectivity. Register handlers using the `@event_handler` decorator on the transport instance.

### Events Summary

| Event | Description |
| - | - |
| `on_joined` | Bot joined the Vonage session |
| `on_left` | Bot left the Vonage session |
| `on_error` | Transport error occurred |
| `on_first_participant_joined` | First participant stream joined the session (sync) |
| `on_participant_joined` | A participant stream joined the session (sync) |
| `on_participant_left` | A participant stream left the session |
| `on_client_connected` | Transport connected to a participant's stream (sync) |
| `on_client_disconnected` | Transport disconnected from a participant's stream |

### Session Lifecycle

#### on\_joined

Fired when the bot successfully connects to the Vonage Video session.

```python theme={null}
@transport.event_handler("on_joined")
async def on_joined(transport, data):
    print(f"Joined session: {data['sessionId']}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `VonageVideoConnectorTransport` | The transport instance |
| `data` | `dict` | Event data containing `sessionId` |

#### on\_left

Fired when the bot disconnects from the Vonage Video session.

```python theme={null}
@transport.event_handler("on_left")
async def on_left(transport, data):
    print(f"Left session: {data['sessionId']}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `VonageVideoConnectorTransport` | The transport instance |
| `data` | `dict` | Event data containing `sessionId` |

#### on\_error

Fired when a transport-level error occurs.

```python theme={null}
@transport.event_handler("on_error")
async def on_error(transport, error):
    print(f"Transport error: {error}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `VonageVideoConnectorTransport` | The transport instance |
| `error` | `str` | Error description |

### Participants

#### on\_first\_participant\_joined

Fired when the first participant stream is received in the session. Commonly used to trigger the bot's initial response.

```python theme={null}
@transport.event_handler("on_first_participant_joined")
async def on_first_participant_joined(transport, data):
    print(f"First participant joined stream: {data['streamId']}")
    await worker.queue_frames([LLMRunFrame()])
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `VonageVideoConnectorTransport` | The transport instance |
| `data` | `dict` | Event data containing `sessionId`, `streamId`, and `connectionData` |

> [!NOTE]
>
> This is a **synchronous** event — the session will not proceed until all
> handlers complete. Keep handlers fast.

#### on\_participant\_joined

Fired when any participant stream is received in the session.

```python theme={null}
@transport.event_handler("on_participant_joined")
async def on_participant_joined(transport, data):
    print(f"Participant joined stream: {data['streamId']}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `VonageVideoConnectorTransport` | The transport instance |
| `data` | `dict` | Event data containing `sessionId`, `streamId`, and `connectionData` |

> [!NOTE]
>
> This is a **synchronous** event — the session will not proceed until all
> handlers complete. Keep handlers fast.

> [!NOTE]
>
> Both `on_first_participant_joined` and `on_participant_joined` fire for the
> first stream. Use `on_first_participant_joined` if you only need to react
> once.

#### on\_participant\_left

Fired when a participant's stream is dropped from the session.

```python theme={null}
@transport.event_handler("on_participant_left")
async def on_participant_left(transport, data):
    print(f"Participant left stream: {data['streamId']}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `VonageVideoConnectorTransport` | The transport instance |
| `data` | `dict` | Event data containing `sessionId`, `streamId`, and `connectionData` |

### Subscribers

#### on\_client\_connected

Fired when the transport successfully connects to a participant's stream — at this point the subscription is established and media is flowing.

```python theme={null}
@transport.event_handler("on_client_connected")
async def on_client_connected(transport, data):
    print(f"Client connected to stream: {data['streamId']}")
    await worker.queue_frames([LLMRunFrame()])
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `VonageVideoConnectorTransport` | The transport instance |
| `data` | `dict` | Event data containing `subscriberId`, `streamId`, and `connectionData` |

> [!NOTE]
>
> This is a **synchronous** event — the session will not proceed until all
> handlers complete. Keep handlers fast.

#### on\_client\_disconnected

Fired when the transport disconnects from a participant's stream, either due to an explicit unsubscription or a connection drop.

```python theme={null}
@transport.event_handler("on_client_disconnected")
async def on_client_disconnected(transport, data):
    print(f"Client disconnected from stream: {data['streamId']}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `VonageVideoConnectorTransport` | The transport instance |
| `data` | `dict` | Event data containing `subscriberId`, `streamId`, and `connectionData` |

## Additional Resources

* [Events Overview](https://docs.pipecat.ai/api-reference/server/events/overview.md) - Overview of all events in Pipecat
* [TransportParams](https://docs.pipecat.ai/api-reference/server/services/transport/transport-params.md) - Base transport parameters reference


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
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

# Daily WebRTC Transport

> DailyTransport connects Pipecat pipelines to Daily's hosted WebRTC infrastructure for real-time audio and video sessions.

## Overview

`DailyTransport` provides real-time audio and video communication using Daily's hosted WebRTC platform. It handles bidirectional media streams, participant management, transcription, recording, and telephony features without requiring your own WebRTC infrastructure. Daily manages all the complexity of WebRTC connections, NAT traversal, and global media routing.

> [card] [DailyTransport API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.transports.daily.transport.html)
>
> Transport methods and configuration options

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/transports/transports-daily.py)
>
> Complete Daily transport voice agent example

> [card] [Daily API Documentation](https://docs.daily.co/reference/rest-api)
>
> Official Daily REST API and platform documentation

> [card] [Daily Dashboard](https://dashboard.daily.co/u/signup?pipecat=true)
>
> Sign up for Daily API access and room management

## Installation

To use `DailyTransport`, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[daily]"
```

## Prerequisites

### Daily Account Setup

Before using DailyTransport, you need:

1. **Daily Account**: Sign up at [Daily Dashboard](https://dashboard.daily.co/u/signup?pipecat=true)
2. **API Key**: Generate a Daily API key from your dashboard
3. **Room Creation**: Daily rooms must be created before connecting (see Usage section)

### Required Environment Variables

* `DAILY_API_KEY`: Your Daily API key for room creation and management

## Key Features

* **Hosted WebRTC**: No infrastructure setup required - Daily handles all WebRTC complexity
* **Multi-participant Support**: Handle multiple participants with individual audio/video tracks
* **Multi-track Audio/Video**: Publish multiple custom audio and video tracks simultaneously with per-track configuration, including built-in support for Daily's `screenAudio` and `screenVideo` destinations
* **Built-in Transcription**: Real-time speech-to-text with Deepgram integration
* **Telephony Integration**: Dial-in/dial-out support for phone numbers via [SIP](https://docs.pipecat.ai/pipecat/telephony/twilio-daily-sip.md)/[PSTN](https://docs.pipecat.ai/pipecat/telephony/daily-pstn.md)
* **Recording & Streaming**: Built-in call recording and live streaming capabilities
* **Global Infrastructure**: Daily's edge network ensures low latency worldwide
* **Advanced Controls**: Participant management, permissions, and media routing

## Configuration

### DailyTransport

**room\_url** `str` *required*

URL of the Daily room to connect to.

**token** `str | None` *required*

Authentication token for the room, or `None`. Required for private rooms or
when specific permissions are needed.

**bot\_name** `str` *required*

Display name for the bot in the call.

**params** `DailyParams` (default: DailyParams())

Transport configuration parameters. See [DailyParams](#dailyparams) below and
[TransportParams](https://docs.pipecat.ai/api-reference/server/services/transport/transport-params.md)
for inherited base parameters.

**input\_name** `str` (default: None)

Optional name for the input transport processor.

**output\_name** `str` (default: None)

Optional name for the output transport processor.

### DailyParams

Inherits all parameters from [TransportParams](https://docs.pipecat.ai/api-reference/server/services/transport/transport-params.md) (audio and video settings) with these additional fields:

**api\_url** `str` (default: [https://api.daily.co/v1](https://api.daily.co/v1))

Daily API base URL.

**api\_key** `str`

Daily API authentication key. Required when `dialin_settings` is set.

**audio\_in\_user\_tracks** `bool` (default: True)

Receive users' audio in separate tracks rather than a mixed stream.

**dialin\_settings** `DailyDialinSettings` (default: None)

Settings for dial-in functionality. See
[DailyDialinSettings](#dailydialinsettings) below.

**camera\_out\_enabled** `bool` (default: True)

Whether to enable the main camera output track.

**camera\_out\_send\_settings** `Dict[str, Any]` (default: None)

Camera output track publishing settings. This dict is passed verbatim to the
Daily client's camera publishing settings, allowing full control over
encoding, codec, bitrate, and framerate. See [Daily
VideoPublishingSettings](https://reference-python.daily.co/types.html#videopublishingsettings).

**custom\_audio\_track\_params** `Mapping[str, DailyCustomAudioTrackParams]` (default: None)

Per-destination configuration for custom audio tracks. See
[DailyCustomAudioTrackParams](#dailycustomaudiotrackparams) below.

**custom\_video\_track\_params** `Mapping[str, DailyCustomVideoTrackParams]` (default: None)

Per-destination configuration for custom video tracks. See
[DailyCustomVideoTrackParams](#dailycustomvideotrackparams) below.

**initial\_receive\_bitrate** `int | None` (default: None)

Expected download bandwidth in bits per second. The SFU starts its estimate of
what it can send the bot from this value, so incoming video reaches full
quality sooner. `None` keeps Daily's default of 1 Mbps.

**microphone\_out\_enabled** `bool` (default: True)

Whether to enable the main microphone track.

**transcription\_enabled** `bool` (default: False)

Whether to enable Daily's built-in speech transcription (powered by Deepgram).
Requires a `token`: without one, transcription doesn't start and `on_error`
fires.

**transcription\_settings** `DailyTranscriptionSettings` (default: DailyTranscriptionSettings())

Configuration for the transcription service. See
[DailyTranscriptionSettings](#dailytranscriptionsettings) below.

### DailyDialinSettings

Settings for Daily's dial-in (SIP) functionality.

**call\_id** `str`

Call ID (UUID) representing the session ID in the SIP network.

**call\_domain** `str`

Call domain (UUID) representing your Daily domain on the SIP network.

### DailyTranscriptionSettings

Configuration for Daily's built-in transcription service (Deepgram).

**language** `str` (default: en)

ISO language code for transcription.

**model** `str` (default: nova-2-general)

Deepgram transcription model to use.

**profanity\_filter** `bool` (default: True)

Whether to filter profanity from transcripts.

**redact** `bool` (default: False)

Whether to redact sensitive information.

**endpointing** `bool` (default: True)

Whether to use endpointing to determine speech segments.

**punctuate** `bool` (default: True)

Whether to add punctuation to transcripts.

**includeRawResponse** `bool` (default: True)

Whether to include raw response data from Deepgram. Keep it `True`: with
`False`, every transcript is pushed as an `InterimTranscriptionFrame` and no
`TranscriptionFrame` reaches the pipeline.

**extra** `Mapping[str, Any]` (default: \{"interim\_results": True})

Additional parameters passed to the Deepgram transcription service.

### DailyCustomAudioTrackParams

Configuration for a custom audio track. If `send_settings` is not provided, the track will use the default audio publishing settings (bitrate, channel config, etc.). A destination with no entry in `custom_audio_track_params` gets a mono track at the transport's output sample rate.

**sample\_rate** `int` (default: None)

Audio sample rate in Hz. Defaults to transport's output sample rate.

**channels** `int` (default: 1)

Number of audio channels.

**send\_settings** `Dict[str, Any]` (default: None)

Optional Daily sendSettings dict for this track. See [Daily
AudioPublishingSettings](https://reference-python.daily.co/types.html#audiopublishingsettings).

### DailyCustomVideoTrackParams

Configuration for a custom video track. If `send_settings` is not provided, the track will use the default video publishing settings (framerate, bitrate, codec, etc.). A destination with no entry in `custom_video_track_params` uses the transport's `video_out_width`, `video_out_height`, and `video_out_color_format`.

**width** `int` (default: 1024)

Video width in pixels.

**height** `int` (default: 768)

Video height in pixels.

**color\_format** `str` (default: RGB)

Video color format (e.g., "RGB", "RGBA", "BGRA").

**send\_settings** `Dict[str, Any]` (default: None)

Optional Daily sendSettings dict for this track. See [Daily
VideoPublishingSettings](https://reference-python.daily.co/types.html#videopublishingsettings).

## Usage

DailyTransport connects your Pipecat bot to Daily rooms where it can communicate with participants through audio, video, and data channels. Rooms must be created using the Daily API before your bot can join.

The transport integrates with Pipecat's pipeline to process participant audio through your STT, LLM, and TTS services, then send responses back to participants.

See the [complete example](https://github.com/pipecat-ai/pipecat/blob/main/examples/transports/transports-daily.py) for a full implementation including:

* Daily room creation and token management
* Transport configuration with transcription and VAD
* Pipeline integration with participant event handling
* Advanced features like recording and dial-out

## Frames

**Sent to the transport:**

| Frame | Fields | Effect |
| - | - | - |
| `DailySIPTransferFrame` | `settings` | Transfers the phone or SIP call to `settings["toEndPoint"]`, a phone number or SIP URI, once the audio queued before it has played. Without a `sessionId` in `settings`, it transfers the dial-out session, else the dial-in session. |
| `DailySIPReferFrame` | `settings` | Sends a SIP REFER for the call to `settings["toEndPoint"]`, once the audio queued before it has played. Without a `sessionId` in `settings`, it refers the dial-out session, else the dial-in session, and with neither it fails with an error. |
| `DailyUpdateRemoteParticipantsFrame` | `remote_participants` | Applies Daily's [remote participant updates](https://reference-python.daily.co/api_reference.html#daily.CallClient.update_remote_participants), such as permissions, once the audio queued before it has played. |
| `DailyOutputDTMFFrame` | `buttons`, `session_id`, `digit_duration_ms`, `method` | Sends DTMF tones once the audio queued before it has played. Without `session_id`, it sends to the dial-out session, else the dial-in session, and with neither it sends nothing and pushes an `ErrorFrame`. `None` for `digit_duration_ms` or `method` (`"telephone-event"`, `"sip-info"`, or `"auto"`) uses Daily's default. |
| `DailyOutputDTMFUrgentFrame` | `buttons`, `session_id`, `digit_duration_ms`, `method` | Sends DTMF tones at once, as `DailyOutputDTMFFrame` does. |
| `DailyOutputTransportMessageFrame` | `message`, `participant_id` | Sends an app message to `participant_id`, or to everyone when it is `None`, once the audio queued before it has played. |
| `DailyOutputTransportMessageUrgentFrame` | `message`, `participant_id` | Sends an app message at once, as `DailyOutputTransportMessageFrame` does. |

When Daily rejects a transfer, REFER, or participant update, the transport pushes an `ErrorFrame`. [`OutputDTMFFrame`](https://docs.pipecat.ai/api-reference/server/frames/data-frames#outputdtmfframe) and [`OutputDTMFUrgentFrame`](https://docs.pipecat.ai/api-reference/server/frames/system-frames#outputdtmfurgentframe) also go over Daily's DTMF channel rather than as audio tones, to the dial-out session, else the dial-in session.

**Pushed by the transport:**

| Frame | Fields | Meaning |
| - | - | - |
| `DailyInputTransportMessageFrame` | `message`, `participant_id` | An app message from participant `participant_id`, pushed both upstream and downstream. It is an [`InputTransportMessageFrame`](https://docs.pipecat.ai/api-reference/server/frames/system-frames#inputtransportmessageframe). |

Queue a goodbye and a transfer together, and the transfer waits for the goodbye to finish playing:

```python theme={null}
from pipecat.frames.frames import TTSSpeakFrame
from pipecat.transports.daily.transport import DailySIPTransferFrame

goodbye = TTSSpeakFrame("Transferring you to our billing team now.")
transfer = DailySIPTransferFrame(settings={"toEndPoint": "+15551234567"})
# Otherwise the caller talking over the goodbye drops the transfer
goodbye.interruptible = False
transfer.interruptible = False

await worker.queue_frames([goodbye, transfer])
```

For a transfer the LLM decides on, see [Implementing a cold transfer](https://docs.pipecat.ai/pipecat/telephony/daily-pstn.md#implementing-a-cold-transfer).

## Methods

### capture\_participant\_transcription()

```python theme={null}
async def capture_participant_transcription(participant_id: str)
```

Requests Daily's built-in transcription for a participant. Does nothing unless `transcription_enabled` is set; see [Using built-in transcription](#using-built-in-transcription).

### capture\_participant\_audio()

```python theme={null}
async def capture_participant_audio(
    participant_id: str,
    audio_source: str = "microphone",
    sample_rate: int = 16000,
)
```

Captures one of a participant's audio sources (`"microphone"`, `"screenAudio"`, or a custom track name) and pushes it as `UserAudioRawFrame`s with `user_id` set to the participant and `transport_source` set to `audio_source`. With `audio_in_user_tracks=True`, the default, each participant's microphone is captured as they join, so call this for other sources. Requires `audio_in_enabled=True` and `transport.input()` in the pipeline.

### capture\_participant\_video()

```python theme={null}
async def capture_participant_video(
    participant_id: str,
    framerate: int | None = 30,
    video_source: str = "camera",
    color_format: str = "RGB",
    *,
    on_request_only: bool = False,
)
```

Captures one of a participant's video sources and pushes its frames as `UserImageRawFrame`s in `color_format`. The other arguments work as in [Capturing video on demand](https://docs.pipecat.ai/api-reference/server/services/transport/transport-params.md#capturing-video-on-demand). Requires `video_in_enabled=True` and `transport.input()` in the pipeline.

### start\_dialout()

```python theme={null}
async def start_dialout(
    settings: Mapping[str, Any] | None = None,
) -> tuple[str, str | None]
```

Dials out from the room and returns `(session_id, error)`, where `error` is `None` on success. `settings` takes Daily's [dial-out settings](https://reference-python.daily.co/api_reference.html#daily.CallClient.start_dialout), such as `phoneNumber` or `sipUri`. The room needs dial-out enabled; see [Daily PSTN](https://docs.pipecat.ai/pipecat/telephony/daily-pstn.md#dial-out) and [Daily SIP](https://docs.pipecat.ai/pipecat/telephony/daily-sip.md#dial-out).

### stop\_dialout()

```python theme={null}
async def stop_dialout(participant_id: str) -> str | None
```

Hangs up the dial-out call to a participant and returns an error description, or `None` on success.

### start\_recording()

```python theme={null}
async def start_recording(
    streaming_settings: Mapping[str, Any] | None = None,
    stream_id: str | None = None,
    force_new: bool | None = None,
) -> tuple[str, str | None]
```

Starts Daily's cloud recording and returns `(stream_id, error)`, where `error` is `None` on success. Cloud recording must be enabled on the room or token via `enable_recording`; see [DailyRESTHelper](https://docs.pipecat.ai/api-reference/server/utilities/daily/rest-helper.md). The recording events are under [Recording](#recording).

```python theme={null}
@transport.event_handler("on_first_participant_joined")
async def on_first_participant_joined(transport, participant):
    stream_id, error = await transport.start_recording()
    if error:
        logger.error(f"Failed to start recording: {error}")
```

To record from the moment the bot joins instead, configure the meeting token with `DailyRESTHelper`:

```python theme={null}
from pipecat.transports.daily.utils import (
    DailyMeetingTokenParams,
    DailyMeetingTokenProperties,
)

token = await helper.get_token(
    room_url="https://your-domain.daily.co/my-room",
    params=DailyMeetingTokenParams(
        properties=DailyMeetingTokenProperties(
            enable_recording="cloud",
            start_cloud_recording=True,
        )
    ),
)
```

### stop\_recording()

```python theme={null}
async def stop_recording(stream_id: str | None = None) -> str | None
```

Stops a cloud recording and returns an error description, or `None` on success.

### update\_publishing()

```python theme={null}
async def update_publishing(publishing_settings: Mapping[str, Any]) -> str | None
```

Updates the bot's [publishing settings](https://reference-python.daily.co/types.html#publishingsettings), such as camera encodings, and returns an error description, or `None` on success.

### participants()

```python theme={null}
def participants() -> Mapping[str, Any]
```

Returns the participants in the room as Daily reports them, keyed by participant ID, with the bot under the key `"local"`.

## Notes

### Using built-in transcription

Daily can transcribe the call for you (powered by Deepgram) instead of you adding a dedicated STT service to the pipeline. Set `transcription_enabled=True` on `DailyParams`:

```python theme={null}
from pipecat.transports.daily.transport import (
    DailyTransport,
    DailyParams,
    DailyTranscriptionSettings,
)

transport = DailyTransport(
    room_url,
    token,
    "Voice Bot",
    DailyParams(
        audio_in_enabled=True,
        audio_out_enabled=True,
        transcription_enabled=True,
        transcription_settings=DailyTranscriptionSettings(
            language="en",
            model="nova-3-general",
        ),
    ),
)
```

With this enabled, Daily runs transcription server-side and the transport pushes `TranscriptionFrame`s into the pipeline. **You do not add a separate STT service** (no `DeepgramSTTService`, etc.) — the transport fills that role. Your bot receives the same transcriptions in-call participants see, and you can also handle them directly via the [`on_transcription_message`](#on_transcription_message) event.

The transport requests transcription only for participants passed to `capture_participant_transcription()`, so call it for each participant you want transcribed:

```python theme={null}
@transport.event_handler("on_first_participant_joined")
async def on_first_participant_joined(transport, participant):
    await transport.capture_participant_transcription(participant["id"])
```

When to use this versus a dedicated STT service:

* **Built-in (`transcription_enabled=True`)**: one less service to wire up. Billed by Daily per participant-minute, separate from your own Deepgram key. Less control over provider and tuning.
* **Dedicated STT service in the pipeline**: full control over provider, model, and settings, billed on your own provider account. This is what most Pipecat examples use. See [Speech to Text](https://docs.pipecat.ai/pipecat/learn/speech-to-text.md).

> [!WARNING]
>
> Only enable one STT service. Enabling `transcription_enabled` **and** adding
> an STT processor will transcribe the same audio twice and bill you twice.

### Screen Audio Destination

DailyTransport includes built-in support for Daily's `screenAudio` destination. When `"screenAudio"` is included in the `audio_out_destinations` parameter, a dedicated screen audio track is automatically created when the transport starts:

```python theme={null}
params = DailyParams(
    audio_out_enabled=True,
    audio_out_destinations=["screenAudio"]
)

# Route frames to the screen audio track
frame = OutputAudioRawFrame(...)
frame.transport_destination = "screenAudio"
```

Optionally configure the `screenAudio` track with custom parameters:

```python theme={null}
params = DailyParams(
    audio_out_enabled=True,
    audio_out_destinations=["screenAudio"],
    custom_audio_track_params={
        "screenAudio": DailyCustomAudioTrackParams(
            sample_rate=48000,
            channels=2,
            send_settings={"maxBitrate": 128000}
        )
    }
)
```

### Screen Video Destination

DailyTransport includes built-in support for Daily's `screenVideo` destination. When `"screenVideo"` is included in the `video_out_destinations` parameter, a dedicated screen video track is automatically created when the transport starts:

```python theme={null}
params = DailyParams(
    video_out_enabled=True,
    video_out_is_live=True,
    video_out_width=1280,
    video_out_height=720,
    video_out_destinations=["screenVideo"]
)

# Route frames to the screen video track
frame = OutputImageRawFrame(...)
frame.transport_destination = "screenVideo"
```

### Camera Publishing Settings

The `camera_out_send_settings` parameter provides full control over the camera track's publishing configuration:

```python theme={null}
params = DailyParams(
    camera_out_send_settings={
        "maxQuality": "high",
        "encodings": {
            "high": {"maxBitrate": 2_000_000, "maxFramerate": 30}
        },
    },
)
```

> [!WARNING]
>
> The `TransportParams.video_out_bitrate` parameter is deprecated for Daily. Use
> `DailyParams.camera_out_send_settings` instead to configure camera publishing
> encodings (bitrate, framerate, codec, etc.).

## Event Handlers

DailyTransport provides event handlers for room lifecycle, participant management, messaging, telephony, and recording. Register handlers using the `@event_handler` decorator on the transport instance.

### Events Summary

| Event | Description |
| - | - |
| `on_joined` | Bot joined the room |
| `on_connected` | Bot connected to the room |
| `on_left` | Bot left the room |
| `on_before_leave` | About to leave the room (sync) |
| `on_error` | Transport error occurred |
| `on_call_state_updated` | Call state changed |
| `on_network_connection_status_updated` | A network connection for the call was interrupted or connected |
| `on_first_participant_joined` | First participant joined the room |
| `on_participant_joined` | A participant joined |
| `on_participant_left` | A participant left |
| `on_participant_updated` | A participant's state updated |
| `on_client_connected` | A participant connected |
| `on_client_disconnected` | A participant disconnected |
| `on_active_speaker_changed` | Active speaker changed |
| `on_app_message` | App message received |
| `on_transcription_message` | Transcription message received |
| `on_transcription_stopped` | Transcription stopped |
| `on_transcription_error` | Transcription error occurred |
| `on_recording_started` | Recording started |
| `on_recording_stopped` | Recording stopped |
| `on_recording_error` | Recording error occurred |
| `on_dialin_connected` | Dial-in call connected |
| `on_dialin_ready` | Dial-in SIP endpoint ready |
| `on_dialin_stopped` | Dial-in call stopped |
| `on_dialin_error` | Dial-in error |
| `on_dialin_warning` | Dial-in warning |
| `on_dialout_answered` | Dial-out call answered |
| `on_dialout_connected` | Dial-out call connected |
| `on_dialout_stopped` | Dial-out call stopped |
| `on_dialout_error` | Dial-out error |
| `on_dialout_warning` | Dial-out warning |
| `on_dtmf_event` | DTMF keypad tone received |

### Room Lifecycle

#### on\_joined

Fired when the bot successfully joins the Daily room.

```python theme={null}
@transport.event_handler("on_joined")
async def on_joined(transport, data):
    print(f"Bot joined the room: {data}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `DailyTransport` | The transport instance |
| `data` | `dict` | Join event data from Daily |

#### on\_connected

Fired when the bot connects to the Daily room. This is an alias for `on_joined` that provides a consistent event name across all transport types.

```python theme={null}
@transport.event_handler("on_connected")
async def on_connected(transport, data):
    print(f"Bot connected to the room: {data}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `DailyTransport` | The transport instance |
| `data` | `dict` | Join event data from Daily |

#### on\_left

Fired when the bot leaves the Daily room.

```python theme={null}
@transport.event_handler("on_left")
async def on_left(transport):
    print("Bot left the room")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `DailyTransport` | The transport instance |

#### on\_before\_leave

Fired synchronously just before the bot leaves the room. Use this for cleanup that must happen before disconnection, such as stopping transcription.

```python theme={null}
@transport.event_handler("on_before_leave")
async def on_before_leave(transport):
    print("About to leave the room...")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `DailyTransport` | The transport instance |

> [!NOTE]
>
> This is a **synchronous** event — the bot will not leave the room until all
> handlers complete. Keep handlers fast.

#### on\_error

Fired when a transport-level error occurs.

It also fires once when the call ends without `leave()` (the bot is ejected, or the room or meeting ends). The transport then drops app messages until it joins again.

```python theme={null}
@transport.event_handler("on_error")
async def on_error(transport, error):
    print(f"Transport error: {error}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `DailyTransport` | The transport instance |
| `error` | `str` | Error message |

#### on\_call\_state\_updated

Fired when the call state changes (e.g., joining, joined, leaving, left).

```python theme={null}
@transport.event_handler("on_call_state_updated")
async def on_call_state_updated(transport, state):
    print(f"Call state: {state}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `DailyTransport` | The transport instance |
| `state` | `str` | The new call state |

#### on\_network\_connection\_status\_updated

Fired when a network connection needed for the call is interrupted or connects.

While the `"signalling"` connection is interrupted, the transport logs a warning and drops app messages until it reconnects. A failed app message is reported once as an error until a send succeeds.

```python theme={null}
@transport.event_handler("on_network_connection_status_updated")
async def on_network_connection_status_updated(transport, status):
    print(f"{status['connection']}: {status['event']}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `DailyTransport` | The transport instance |
| `status` | `dict` | `connection` (`"signalling"`, `"sendTransport"`, or `"recvTransport"`) and `event` (`"connected"` or `"interrupted"`) |

### Participants

#### on\_first\_participant\_joined

Fired when the first participant (other than the bot) joins the room. This is commonly used to start the conversation.

```python theme={null}
@transport.event_handler("on_first_participant_joined")
async def on_first_participant_joined(transport, participant):
    await worker.queue_frame(TTSSpeakFrame("Hello! How can I help you today?"))
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `DailyTransport` | The transport instance |
| `participant` | `dict` | Participant data from Daily |

#### on\_participant\_joined

Fired when any participant joins the room.

```python theme={null}
@transport.event_handler("on_participant_joined")
async def on_participant_joined(transport, participant):
    print(f"Participant joined: {participant['id']}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `DailyTransport` | The transport instance |
| `participant` | `dict` | Participant data from Daily |

> [!NOTE]
>
> When a participant joins, both `on_participant_joined` and
> `on_client_connected` fire. Use `on_first_participant_joined` if you only need
> to react to the first participant.

#### on\_participant\_left

Fired when a participant leaves the room.

```python theme={null}
@transport.event_handler("on_participant_left")
async def on_participant_left(transport, participant, reason):
    print(f"Participant {participant['id']} left: {reason}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `DailyTransport` | The transport instance |
| `participant` | `dict` | Participant data from Daily |
| `reason` | `str` | Reason the participant left |

#### on\_participant\_updated

Fired when a participant's state changes (e.g., audio/video tracks enabled/disabled).

```python theme={null}
@transport.event_handler("on_participant_updated")
async def on_participant_updated(transport, participant):
    print(f"Participant updated: {participant['id']}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `DailyTransport` | The transport instance |
| `participant` | `dict` | Updated participant data from Daily |

#### on\_client\_connected / on\_client\_disconnected

Transport-agnostic aliases that fire alongside `on_participant_joined` and `on_participant_left` respectively, for compatibility with other transports. Both receive `(transport, participant)`: `on_client_disconnected` gets no `reason`.

```python theme={null}
@transport.event_handler("on_client_connected")
async def on_client_connected(transport, participant):
    print(f"Client connected: {participant['id']}")
```

#### on\_active\_speaker\_changed

Fired when the active speaker in the room changes.

```python theme={null}
@transport.event_handler("on_active_speaker_changed")
async def on_active_speaker_changed(transport, participant):
    print(f"Active speaker: {participant['id']}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `DailyTransport` | The transport instance |
| `participant` | `dict` | Active speaker participant data |

### Messaging

#### on\_app\_message

Fired when an app message is received from a participant.

```python theme={null}
@transport.event_handler("on_app_message")
async def on_app_message(transport, message, sender):
    print(f"Message from {sender}: {message}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `DailyTransport` | The transport instance |
| `message` | `Any` | The message content |
| `sender` | `str` | The sender's participant ID |

#### on\_transcription\_message

Fired when a transcription message is received from Daily's built-in transcription service.

```python theme={null}
@transport.event_handler("on_transcription_message")
async def on_transcription_message(transport, message):
    print(f"Transcription: {message['text']}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `DailyTransport` | The transport instance |
| `message` | `dict` | Transcription message with `text`, `participantId`, `timestamp`, and `rawResponse` fields |

#### on\_transcription\_stopped / on\_transcription\_error

Events for monitoring Daily's built-in transcription.

```python theme={null}
@transport.event_handler("on_transcription_stopped")
async def on_transcription_stopped(transport, stopped_by, stopped_by_error):
    print(f"Transcription stopped by {stopped_by} (error: {stopped_by_error})")

@transport.event_handler("on_transcription_error")
async def on_transcription_error(transport, message):
    print(f"Transcription error: {message}")
```

**Parameters:**

| Event | Parameters |
| - | - |
| `on_transcription_stopped` | `transport`, `stopped_by` (str), `stopped_by_error` (bool) |
| `on_transcription_error` | `transport`, `message` (str) |

### Recording

To start and stop a recording, see [start\_recording()](#start_recording) and [stop\_recording()](#stop_recording).

#### on\_recording\_started / on\_recording\_stopped / on\_recording\_error

Events for monitoring Daily's built-in recording feature.

```python theme={null}
@transport.event_handler("on_recording_started")
async def on_recording_started(transport, status):
    print(f"Recording started: {status}")

@transport.event_handler("on_recording_error")
async def on_recording_error(transport, stream_id, message):
    print(f"Recording error for {stream_id}: {message}")
```

**Parameters:**

| Event | Parameters |
| - | - |
| `on_recording_started` | `transport`, `status` (dict) |
| `on_recording_stopped` | `transport`, `stream_id` (str) |
| `on_recording_error` | `transport`, `stream_id` (str), `message` (str) |

### Telephony: Dial-in

Events for monitoring incoming phone calls. See the [telephony guides](https://docs.pipecat.ai/pipecat/telephony/overview.md) for setup details.

#### on\_dialin\_ready

Fired when the dial-in SIP endpoint is ready to receive calls. If `dialin_settings` are configured, Pipecat automatically calls the Daily `pinlessCallUpdate` API.

```python theme={null}
@transport.event_handler("on_dialin_ready")
async def on_dialin_ready(transport, sip_endpoint):
    print(f"Dial-in ready at: {sip_endpoint}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `DailyTransport` | The transport instance |
| `sip_endpoint` | `str` | The SIP endpoint URI |

#### on\_dialin\_connected / on\_dialin\_stopped / on\_dialin\_error / on\_dialin\_warning

Lifecycle events for dial-in calls. All receive `(transport, data)` where `data` is a `dict` with event details.

```python theme={null}
@transport.event_handler("on_dialin_connected")
async def on_dialin_connected(transport, data):
    print(f"Dial-in connected: {data}")

@transport.event_handler("on_dialin_error")
async def on_dialin_error(transport, data):
    print(f"Dial-in error: {data}")
```

### Telephony: Dial-out

Events for monitoring outgoing phone calls. All receive `(transport, data)` where `data` is a `dict` with event details.

| Event | Description |
| - | - |
| `on_dialout_answered` | Dial-out call was answered |
| `on_dialout_connected` | Dial-out call connected |
| `on_dialout_stopped` | Dial-out call stopped |
| `on_dialout_error` | Dial-out error occurred |
| `on_dialout_warning` | Dial-out warning |

```python theme={null}
@transport.event_handler("on_dialout_answered")
async def on_dialout_answered(transport, data):
    print(f"Dial-out answered: {data}")

@transport.event_handler("on_dialout_error")
async def on_dialout_error(transport, data):
    print(f"Dial-out error: {data}")
```

### Telephony: DTMF

#### on\_dtmf\_event

Fired when a DTMF (dual-tone multi-frequency) keypad tone is received from a phone caller. The transport automatically pushes an `InputDTMFFrame` into the pipeline, enabling your bot to react to keypad presses.

```python theme={null}
@transport.event_handler("on_dtmf_event")
async def on_dtmf_event(transport, data):
    tone = data["tone"]
    print(f"Received DTMF tone: {tone}")
```

**Parameters:**

| Parameter | Type | Description |
| - | - | - |
| `transport` | `DailyTransport` | The transport instance |
| `data` | `dict` | DTMF event data from Daily containing `tone` (string) |

> [!NOTE]
>
> DTMF tones are automatically converted to `InputDTMFFrame` and pushed into the
> pipeline. You can handle these frames in your processors to implement IVR
> menus or other telephony interactions. Tones outside the keypad (`A` through
> `D`) are logged and skipped, but `on_dtmf_event` handlers still receive them.

## Additional Resources

* [Events Overview](https://docs.pipecat.ai/api-reference/server/events/overview.md) - Overview of all events in Pipecat
* [Daily REST Helper Utility](https://docs.pipecat.ai/api-reference/server/utilities/daily/rest-helper.md)
* [Pipecat Development Runner's Transport Utilities](https://docs.pipecat.ai/api-reference/server/utilities/runner/transport-utils.md)
* [Client SDK Integration](https://docs.pipecat.ai/api-reference/client/js/transports/daily.md)


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
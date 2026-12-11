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

# TransportParams

> TransportParams is the base configuration class shared by all Pipecat transports: audio input, audio output, and video settings.

## Overview

`TransportParams` is the base configuration class for all Pipecat transports. It controls audio input/output settings and video settings. Every transport's params class (`DailyParams`, `LiveKitParams`, `SingleClientWebsocketServerParams`, etc.) inherits from `TransportParams`.

You typically pass these via the transport's `params` argument:

```python theme={null}
from pipecat.transports.daily.transport import DailyTransport, DailyParams

transport = DailyTransport(
    room_url,
    token,
    "Bot",
    params=DailyParams(
        audio_in_enabled=True,
        audio_out_enabled=True,
        audio_out_sample_rate=24000,
        video_out_enabled=True,
        video_out_width=1280,
        video_out_height=720,
    ),
)
```

## Audio Output

**audio\_out\_enabled** `bool` (default: False)

Enable audio output streaming.

**audio\_out\_sample\_rate** `int` (default: None)

Output audio sample rate in Hz. When `None`, uses
`PipelineParams.audio_out_sample_rate` (24000 by default).

**audio\_out\_channels** `int` (default: 1)

Number of output audio channels.

**audio\_out\_bitrate** `int` (default: 96000)

Output audio bitrate in bits per second. Only `DailyTransport` uses it.

**audio\_out\_10ms\_chunks** `int` (default: 4)

Number of 10ms chunks to buffer before sending output audio. Higher values
increase latency but reduce overhead.

**audio\_out\_filter** `BaseAudioFilter` (default: None)

Audio filter to apply to output audio of the default destination, before the
mixer. Audio the transport generates itself (mixer audio, end silence, DTMF
tones) is not filtered. If the filter raises when it starts or while
filtering, the transport pushes a non-fatal `ErrorFrame`, handled in
[`on_pipeline_error`](https://docs.pipecat.ai/api-reference/server/pipeline/pipeline-worker#on_pipeline_error),
and passes audio through unfiltered for the rest of the session. On a
transport that is already built, set the filter with
`transport.input().set_audio_in_filter()` before the transport starts, and
read it with the `audio_in_filter` property.

**audio\_out\_volume** `float` (default: 1.0)

Volume of the output audio, as a multiplier on its samples, applied after the
filter and before the mixer. A `VolumeFrame` changes it while the transport
runs, and a `VolumeGainFrame` adjusts it for some audio.

**audio\_out\_mixer** `BaseAudioMixer | Mapping[str | None, BaseAudioMixer]` (default: None)

Audio mixer instance for combining audio streams, or a mapping of destination
names to mixer instances. In a mapping, the `None` key sets the mixer for the
default destination.

**audio\_out\_destinations** `List[str]` (default: \[])

List of audio output destination identifiers for routing audio to specific
participants or endpoints.

**audio\_out\_end\_silence\_secs** `int` (default: 2)

Seconds of silence to send after an `EndFrame`. Set to `0` to disable.

**audio\_out\_auto\_silence** `bool` (default: True)

Insert silence frames when the audio output queue is empty. When `False`, the
transport waits for audio data instead of inserting silence, which is useful
for scenarios that require uninterrupted audio playback without artificial
gaps. Only `DailyTransport` and `SmallWebRTCTransport` use it.

**audio\_out\_write\_timeout\_secs** `float` (default: 10.0)

Maximum time in seconds a single write to the transport may take before the
peer is considered gone. A client that stops reading leaves the write waiting
with nothing to fail, so exceeding this timeout marks the transport as
unusable.

## Audio Input

**audio\_in\_enabled** `bool` (default: False)

Enable audio input streaming.

**audio\_in\_sample\_rate** `int` (default: None)

Input audio sample rate in Hz. When `None`, uses
`PipelineParams.audio_in_sample_rate` (16000 by default).

**audio\_in\_channels** `int` (default: 1)

Number of input audio channels.

**audio\_in\_filter** `BaseAudioFilter` (default: None)

Audio filter to apply to incoming audio (e.g., noise suppression). If the
filter raises when it starts or while filtering, the transport pushes a
non-fatal `ErrorFrame`, handled in
[`on_pipeline_error`](https://docs.pipecat.ai/api-reference/server/pipeline/pipeline-worker#on_pipeline_error),
and passes audio through unfiltered for the rest of the session.

**audio\_in\_stream\_on\_start** `bool` (default: True)

Start audio input streaming immediately when the transport starts. When
`False`, audio input begins when an `InputTransportStartAudioStreamingFrame`
reaches the input transport; the RTVI processor pushes one when the client is
ready. Only `DailyTransport` uses it.

**audio\_in\_passthrough** `bool` (default: True)

Pass input audio frames downstream through the pipeline. When `False`, input
audio is not pushed downstream, so processors after the input transport, such
as STT, receive none.

## Video Output

**video\_out\_enabled** `bool` (default: False)

Enable video output streaming.

**video\_out\_is\_live** `bool` (default: False)

Enable real-time video output. When `True`, each `OutputImageRawFrame` is
queued and sent at `video_out_framerate`. When `False`, the latest image is
redrawn repeatedly at `video_out_framerate`.

**video\_out\_width** `int` (default: 1024)

Video output width in pixels.

**video\_out\_height** `int` (default: 768)

Video output height in pixels.

**video\_out\_bitrate** `int | None` *deprecated* (default: None)

*Deprecated since 1.1.0, removed in 2.0.0.* Use provider-specific settings
instead (e.g., `DailyParams.camera_out_send_settings` for Daily).

**video\_out\_framerate** `int` (default: 30)

Video output frame rate in frames per second.

**video\_out\_color\_format** `str` (default: RGB)

Video output color format string.

**video\_out\_codec** `str` (default: None)

Preferred video codec for output (e.g., `VP8`, `H264`, `H265`).

**video\_out\_destinations** `List[str]` (default: \[])

List of video output destination identifiers.

## Video Input

**video\_in\_enabled** `bool` (default: False)

Enable video input streaming.

**video\_in\_sources** `dict[str, VideoInSourceParams]` (default: \{})

Video sources to capture from each user as they connect, keyed by source
(`"camera"`, `"screenVideo"`, or a transport-specific custom source).
`DailyTransport` captures them from each participant as they join,
`SmallWebRTCTransport` when the peer connects, and `LiveKitTransport` when the
participant's track is subscribed. Sources not listed are captured only when
the application asks, for example with the transport's
`capture_participant_video()`. Requires `video_in_enabled=True`. Other
transports log a warning and ignore it.

### VideoInSourceParams

Controls how a transport captures one video source from the user.

**framerate** `int` (default: 30)

Frames per second to pass on from this source. Must be at least 1. Cannot be
set together with `on_request_only=True`.

**on\_request\_only** `bool` (default: False)

Pass on frames only to answer a `UserImageRequestFrame`, rather than
continuously at `framerate`.

```python theme={null}
from pipecat.transports.base_transport import VideoInSourceParams
from pipecat.transports.daily.transport import DailyParams

params = DailyParams(
    video_in_enabled=True,
    video_in_sources={
        "camera": VideoInSourceParams(framerate=1),
        "screenVideo": VideoInSourceParams(on_request_only=True),
    },
)
```

### Capturing video on demand

`BaseTransport.capture_participant_video(participant_id, framerate=30, video_source="camera", *, on_request_only=False)` captures a user's video source on demand and takes precedence over `video_in_sources` for that source. It is implemented by `DailyTransport`, `SmallWebRTCTransport` and `LiveKitTransport`. Other transports, including `TavusTransport` and `LemonSliceTransport`, log a warning. A `framerate` of `None` passes on every frame, and `on_request_only=True` passes on only the frames that answer image requests. Passing `framerate=0` is deprecated since 1.13.0; use `on_request_only=True`.

`BaseTransport.get_client_id(client)` returns the `participant_id` for the client passed to `on_client_connected`: the participant id on Daily, the participant identity on LiveKit, the peer connection id on SmallWebRTC and the stream id on Vonage. Other transports log a warning and return an empty string.

```python theme={null}
client_id = transport.get_client_id(client)
await transport.capture_participant_video(client_id, framerate=1, video_source="screenVideo")
```

On `SmallWebRTCTransport`, calling `capture_participant_video()` without a `participant_id` is deprecated since 1.13.0.

## Transport Subclasses

Each transport extends `TransportParams` with provider-specific fields:

| Transport | Params Class | Additional Fields |
| - | - | - |
| [DailyTransport](https://docs.pipecat.ai/api-reference/server/services/transport/daily.md) | `DailyParams` | `api_key`, `api_url`, `audio_in_user_tracks`, `camera_out_enabled`, `camera_out_send_settings`, `custom_audio_track_params`, `custom_video_track_params`, `dialin_settings`, `microphone_out_enabled`, `transcription_enabled`, `transcription_settings` |
| [LiveKitTransport](https://docs.pipecat.ai/api-reference/server/services/transport/livekit.md) | `LiveKitParams` | `audio_in_user_tracks`, `audio_out_queue_size_ms`, `video_out_max_bitrate` |
| [SmallWebRTCTransport](https://docs.pipecat.ai/api-reference/server/services/transport/small-webrtc.md) | `TransportParams` | Uses base class directly |
| [SingleClientWebsocketServerTransport](https://docs.pipecat.ai/api-reference/server/services/transport/websocket-server.md) | `SingleClientWebsocketServerParams` | `add_wav_header`, `serializer`, `session_timeout`, `allowed_origins` |
| [FastAPIWebsocketTransport](https://docs.pipecat.ai/api-reference/server/services/transport/fastapi-websocket.md) | `FastAPIWebsocketParams` | `add_wav_header`, `serializer`, `session_timeout`, `fixed_audio_packet_size`, `allowed_origins`, `ws_close_timeout` |


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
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

# Callbacks and Events

> Handle bot events and state changes in the Pipecat JavaScript client with PipecatClient callbacks and event listeners.

The Pipecat JavaScript client listens for messages and events from the bot via the transport layer. This allows you to respond to changes in state, errors, and other events. The client implements the RTVI standard for these communications.

## Event Handling Options

You can handle events in two ways:

### 1. Callbacks

Define handlers in the client constructor:

```typescript theme={null}
import { PipecatClient } from "@pipecat-ai/client-js";
import { DailyTransport } from "@pipecat-ai/daily-transport";

const pcClient = new PipecatClient({
  transport: new DailyTransport(),
  callbacks: {
    onBotReady: () => console.log("Bot ready via callback"),
    // ... other callbacks
  },
});
```

### 2. Event Listeners

Add handlers using the event emitter pattern:

```typescript theme={null}
pcClient.on(RTVIEvent.BotReady, () => console.log("Bot ready via event"));
```

> [!NOTE]
>
> Events and callbacks provide the same functionality. Choose the pattern that
> best fits your application's architecture.

## Callbacks

### State and Connectivity

**onConnected**

Local user successfully established a connection to the transport.

**onDisconnected**

Local user disconnected from the transport, either intentionally by calling
`pcClient.disconnect()` or due to an error.

**onTransportStateChanged** `state:TransportState`

Provides a `TransportState` string representing the connectivity state of the
local client. See [transports](https://docs.pipecat.ai/api-reference/client/js/transports/transport.md) for state explanation.

**onBotStarted** `botResponse: unknown`

A call to [`startBot()`](./client-methods#startbot) (i.e. a pre-connection
REST endpoint) was successful and the bot should now be started or in the
process of starting. The callback receives any data returned from your
endpoint.

**onBotReady** `botReadyData:BotReadyData`

The bot has been instantiated, its pipeline is configured, and it is receiving
user media and interactions. This method is passed a `BotReadyData` object,
which contains the RTVI `version` number. Since the bot is remote and may be
using a different version of RTVI than the client, you can use the passed
`version` string to check for compatibility. Bots on RTVI 2.2.0+ also send
`capabilities`, described under
[`botCapabilities`](https://docs.pipecat.ai/api-reference/client/js/client-methods#botcapabilities).

**onBotConnected** `participant: Participant`

Bot connected to the transport and is configuring. Note: bot connectivity does
not infer that its pipeline is yet ready to run. Please use `onBotReady`
instead.

**onBotDisconnected** `participant: Participant`

Bot disconnected from the transport. This may occur due to session expiry, a
pipeline error or for any reason the server deems the session over. By
default, the client will also disconnect when this fires. Set
`disconnectOnBotDisconnect: false` in the constructor to keep the client
connected.

**onParticipantJoined** `participant: Participant`

A participant joined the session. Fires for all participants, including the
bot and the local user.

**onParticipantLeft** `participant: Participant`

A participant left the session. Fires for all participants, including the bot
and the local user.

### Messages and Errors

**onServerMessage** `data:any`

Receives custom messages sent from the server to the client. This provides a
generic channel for server-to-client communication. The data structure is
flexible and defined by the server implementation.

**onSystemLog** `data:SystemLogData`

A line of the bot's log, as `{text}`, for debugging. The bot sends it only
when Pipecat's `system_logs_enabled` `RTVIObserverParams` setting is on.

**onMessageError** `message:RTVIMessage`

Response error when an action fails or an unknown message type is sent from
the client.

**onUnsupportedFeature** `error:UnsupportedFeatureError`

The transport doesn't support a feature requested through `enableCam()`,
`enableScreenShare()`, or `selectedCam`, such as enabling a camera on an
audio-only transport. The error carries a `feature` naming what was
unavailable. Without this callback such a request appears to succeed and does
nothing. `sendDTMF()` and `sendFile()` throw `UnsupportedFeatureError` instead
of calling this callback.

**onScreenShareError** `errorMessage:string`

Screen sharing failed to start, most often because the user dismissed the
browser's picker.

**onError** `message:RTVIMessage`

An error signalled by the bot, or raised locally: by the client when a message
is too large or fails to send, and by some transports when their connection
fails (a Daily fatal error, a WebSocket error or close, a MoQ relay that can't
be reached). The message parameter is of type
`error` and matches [the RTVI
standard](https://docs.pipecat.ai/api-reference/standards/rtvi/latest.md#error). Its `data` field includes
an `error` string that describes the error and a `fatal` boolean indicating if
the error is unrecoverable and resulted in a bot disconnection. If `fatal` is
true, the client will automatically disconnect. The `message` field is
deprecated; use `error` instead. When `startBot()` fails, the message is of
type `error-response` and its `data` is `{ message, fatal: true }`, with no
`error` field.

### Media and Devices

**onAvailableMicsUpdated** `mics:MediaDeviceInfo[]`

Lists available local media microphone devices. Triggered when a new device
becomes available, a device is removed, or in response to
`pcClient.initDevices()`.

**onAvailableCamsUpdated** `cams:MediaDeviceInfo[]`

Lists available local media camera devices. Triggered when a new device
becomes available, a device is removed, or in response to
`pcClient.initDevices()`.

**onAvailableSpeakersUpdated** `speakers:MediaDeviceInfo[]`

Lists available local speaker devices. Triggered when a new device becomes
available, a device is removed, or in response to `pcClient.initDevices()`.

**onMicUpdated** `mic:MediaDeviceInfo`

User selected a new microphone as their selected/active device.

**onCamUpdated** `cam:MediaDeviceInfo`

User selected a new camera as their selected/active device.

**onMediaStateChanged** `mediaState:MediaState`

Per-device mic/cam state changed: a permission granted or denied, or a device
that couldn't be acquired. See
[`mediaState`](https://docs.pipecat.ai/api-reference/client/js/client-methods#mediastate) for the
shape and what each state means.

**onMediaSupportChanged** `mediaSupport:MediaSupport`

Which kinds of media can flow in the session changed, for example when the bot
reports its capabilities. See
[`mediaSupport`](https://docs.pipecat.ai/api-reference/client/js/client-methods#mediasupport) for the
shape.

**onSpeakerUpdated** `speaker:MediaDeviceInfo`

User selected a new speaker as their selected/active device.

**onDeviceError** `error:DeviceError`

Error related to media devices, such as camera or microphone issues. This
could be due to permissions, device unavailability, or other related problems.
See the [DeviceError](https://docs.pipecat.ai/api-reference/client/js/errors.md#deviceerror) section for more details about the
return type.

**onTrackStarted** `track: MediaStreamTrack, participant?: Participant`

Media track from a local or remote participant/bot was started and playable.
Can be either an audio or video track.

**onTrackStopped** `track: MediaStreamTrack, participant?: Participant`

Media track from a local or remote participant/bot was stopped and no longer
playable.

**onScreenTrackStarted** `track: MediaStreamTrack, participant?: Participant`

Media track from a local or remote participant's screenshare was started and
playable. Can be either an audio or video track.

**onScreenTrackStopped** `track: MediaStreamTrack, participant?: Participant`

Media track from a local or remote participant's screenshare was stopped and
no longer playable.

### Audio and Voice Activity

**onClientUserAudioLevel** `level:number`

How loud the user's microphone audio is (0 to 1), as the transport measures it
on the device. Reported regularly.

**onClientBotAudioLevel** `level:number`

How loud the bot's audio is (0 to 1), as the transport measures it on the
device while playing it. Reported regularly.

**onLocalAudioLevel** `level: number` *deprecated*

Deprecated. Use `onClientUserAudioLevel` instead.

**onRemoteAudioLevel** `level: number, participant: Participant` *deprecated*

Deprecated. Use `onClientBotAudioLevel` instead.

**onServerUserAudioLevel** `data:AudioLevelData`

How loud the user's audio is, as `{value}` from 0 to 1, as the bot received
it. Sent regularly while audio comes in. The bot sends it only when Pipecat's
`user_audio_level_enabled` `RTVIObserverParams` setting is on.

**onServerBotAudioLevel** `data:AudioLevelData`

How loud the bot's audio is, as `{value}` from 0 to 1, as the bot produced it.
Sent regularly while it speaks. The bot sends it only when Pipecat's
`bot_audio_level_enabled` `RTVIObserverParams` setting is on.

**onBotStartedSpeaking**

The bot started speaking/sending speech audio.

**onBotStoppedSpeaking**

The bot stopped speaking/sending speech audio.

**onBotInterrupted**

The bot's in-flight output was cut off, either by the user speaking or by text
sent with `run_immediately`. Whatever the bot was mid-saying will not be
spoken. Sent by bots on RTVI 2.0.0 and later.

**onUserStartedSpeaking**

The local user started speaking. This method is more reliable than using audio
gain and is the result of the bot's VAD (voice activity detection) model. This
provides a more accurate result in noisy environments.

**onUserStoppedSpeaking**

The local user stopped speaking, indicated by the VAD model.

**onVadUserStartedSpeaking**

The bot's voice activity detection heard the user start speaking. It reacts to
any voice, sooner than `onUserStartedSpeaking`, which fires when the bot
decides the user's turn started. The bot sends it only when Pipecat's
`vad_user_speaking_enabled` `RTVIObserverParams` setting is on.

**onVadUserStoppedSpeaking**

The bot's voice activity detection heard the user stop speaking. It reacts to
any pause, sooner than `onUserStoppedSpeaking`, which fires when the bot
decides the user's turn ended. The bot sends it only when Pipecat's
`vad_user_speaking_enabled` `RTVIObserverParams` setting is on.

**onUserMuteStarted**

The server has started ignoring audio from the client (server-side muting).
The client should continue sending audio normally but may want to show an
indication to the user that their input is not being processed. See [User
Input Muting](https://docs.pipecat.ai/pipecat/fundamentals/user-input-muting.md) for more details.

**onUserMuteStopped**

The server has stopped ignoring audio from the client (server-side muting
ended). The client can update its UI to indicate that the user's input is
being processed again.

### Transcription

**onUserTranscript** `TranscriptData` *deprecated*

Deprecated. Use `onUserInput` to show what the user said, or `onSttRawText` to
inspect what the STT produced. Transcribed local user input (both partial and
final).

Callback receives a `TranscriptData` object:

**TranscriptData**

**text** `string`

The transcribed text.

**final** `boolean`

Indicates if the text is final (true) or partial (false).

**timestamp** `string`

The timestamp of the transcription.

**user\_id** `string`

The ID of the user the transcription is for.

**onUserInput** `UserInputData`

What the user said or typed: transcriptions, text sent with `sendText()`, and
backchannels (RTVI 2.2.0+). The callback receives a `UserInputData` object:

**UserInputData**

**text** `string`

The text of the input.

**input\_type** `'transcription' | 'chat' | 'backchannel'`

`transcription` is speech the bot transcribed, `chat` is text sent with
`sendText()`, and `backchannel` is a short acknowledgment the user said
while the bot talked, such as "mhm". A backchannel doesn't interrupt the
bot or reach the LLM.

**timestamp** `string`

The timestamp of the input.

**final** `boolean`

Whether the text is final. Only an interim transcription isn't.

**user\_id** `string`

The ID of the user who spoke or typed. For `chat`, set only when the
transport knows the sender, such as Daily and LiveKit.

**msg\_id** `string`

For `chat`, the ID of the send-text message, as returned by `sendText()`.

**speaker** `TranscriptionSpeaker`

For a `transcription`, who said it, when the bot's STT service tells speakers apart with diarization.
Unlike `user_id`, which is the transport participant, it tells apart
people sharing one microphone. Interim transcriptions can carry one too. `{ label, number }`: `label` is the STT
provider's label for the speaker, such as "A" or "S1", and `number` is the
speaker's place in the order speakers first spoke, starting at 1.

**onBotOutput** `BotOutputData`

A best-effort stream of the bot's output text, including both spoken and unspoken content. This callback is triggered as the bot aggregates the LLM's response into sentences or other logical text blocks as well as word-by-word during TTS synthesis. The callback receives a `BotOutputData` object:

**BotOutputData**

**text** `string`

The aggregated output text from the bot.

**will\_be\_spoken** `boolean`

Whether this text is destined for TTS. `false` for content the bot produced
but will not speak.

**spoken\_status** `'new' | 'in-progress' | 'completed'`

How far synthesis has got with this segment.

**spoken\_progress** `SpokenProgressData`

`{ accumulated_text, remaining_text }`: what has been spoken so far and
what is still to come, for rendering text in time with the audio.

**segment\_id** `number`

Identifies the segment this output belongs to, so word-level updates can be
matched to the sentence they refine.

**spoken** `boolean` *deprecated*

*RTVI protocol 1.4.x only. Use `will_be_spoken` instead.*

**output\_type** `'backchannel' | 'sentence' | 'token' | 'word' | string`

The type of text in this output (e.g., "sentence", "code"). "backchannel",
"sentence", "token" and "word" are reserved output types defined by the RTVI
standard. A "backchannel" is a short acknowledgment the bot says while the
user talks, such as "Mm-hmm." (RTVI 2.2.0+). Other output types
may be defined by custom text aggregators used by the server. "word" outputs are sent at the time of TTS
synthesis for real-time word-level streaming and can be used in lieu of
`onBotTtsText` if desired. Filled in from `text_type` or `aggregated_by`
when the bot sends only those.

**text\_type** `'backchannel' | 'sentence' | 'token' | 'word' | string` *deprecated*

Deprecated. Use `output_type` instead, which carries the same value.

**aggregated\_by** `'backchannel' | 'sentence' | 'token' | 'word' | string` *deprecated*

Deprecated. Use `output_type` instead, which carries the same value.

**onBotTranscript** `text:BotLLMTextData` *deprecated*

*Deprecated since client-js 1.5.0.* Use `onBotOutput` instead. Finalized bot
output text generated by the LLM. Sentence aggregated.

### Service-specific Events

**onBotLlmSearchResponse** `BotLLMSearchResponseData`

Bot LLM search response text generated by the LLM service. This is typically
used for search or retrieval tasks.

> [!WARNING]
>
> Search capabilities are currently only supported by Google Gemini. To take
> advantage of this event, your pipeline must include a
> [`GoogleLLMService`](https://docs.pipecat.ai/api-reference/server/services/llm/google) and your
> pipeline worker should include the
> [`GoogleRTVIObserver`](https://docs.pipecat.ai/api-reference/server/rtvi/google-rtvi-observer) in
> lieu of the typical `RTVIObserver`.

**BotLLMSearchResponseData**

**search\_result** `string`

The search result text.

**rendered\_content** `string`

The rendered content of the search result.

**origins** `LLMSearchOrigin[]`

The origins of the search result.

**LLMSearchOrigin**

**site\_uri** `string`

The URI of the site where the search result was found.

**site\_title** `string`

The title of the site where the search result was found.

**results** `LLMSearchResult[]`

The individual search results.

**LLMSearchResult**

**text** `string`

The text of the search result.

**confidence** `number[]`

The confidence scores for the search result.

**onUserLlmText** `UserLLMTextData`

The text the bot received as user input, as `{text}`. Useful when the user
typed rather than spoke, or to see the transcript the LLM actually acted on.

**onBotLlmText** `BotLLMTextData` *deprecated*

Deprecated. Use `onBotOutput` to show the bot's text, or `onLlmRawText` to
inspect what the LLM produced. Streamed LLM token response text generated by
the LLM service.

**BotLLMTextData**

**text** `string`

The text of the LLM response.

**onBotLlmStarted**

LLM service inference started.

**onBotLlmStopped**

LLM service inference concluded.

**onBotLlmMarker** `BotLLMMarkerData`

The marker the bot's LLM put in a response, outside the text it speaks, such
as one saying whether the user's turn was complete. Sent once per response,
when it ends. It carries the response's raw text, so it's for evaluating and
debugging the bot, not for showing to the user. The bot sends it only when
Pipecat's `bot_llm_marker_enabled` `RTVIObserverParams` setting is on.

**BotLLMMarkerData**

**text** `string`

The marker as the LLM produced it; empty when the response carried none.

**kind** `string`

What the marker means, such as `complete`, `short`, or `long` for markers
that say whether the user's turn was complete, or `silent` for a dropped
reply.

**raw** `string`

The response's text as the LLM produced it, markers included.

**onBotTtsText** `BotTTSTextData` *deprecated*

Deprecated. Use `onBotOutput` to show the bot's text, or `onTtsRawText` to
inspect what the TTS produced. If your TTS service supports streamed responses
over sockets, the text parameter contains the words from TTS service as they
are spoken. If you are using a HTTP based TTS service, the text parameter will
contain the full text of the TTS response.

**BotTTSTextData**

**text** `string`

The text of the LLM response.

**onBotTtsStarted**

TTS service started inference.

**onBotTtsStopped**

TTS service inference concluded.

### Raw Text Events

Raw text events are for debugging what the STT, LLM, and TTS services produced (RTVI 2.2.0+). The bot sends them only when the corresponding `stt_raw_text_enabled`, `llm_raw_text_enabled`, or `tts_raw_text_enabled` `RTVIObserverParams` option is enabled.

**onSttRawText** `STTRawTextData`

Each transcription as the STT produced it, both partial and final.

**STTRawTextData**

**text** `string`

The transcribed text.

**final** `boolean`

Indicates if the text is final (true) or interim (false).

**timestamp** `string`

The timestamp of the transcription.

**user\_id** `string`

The ID of the user the transcription is for.

**speaker** `TranscriptionSpeaker`

Who said it, when the bot's STT service tells speakers apart with diarization.
Unlike `user_id`, which is the transport participant, it tells apart
people sharing one microphone. `{ label, number }`: `label` is the STT
provider's label for the speaker, such as "A" or "S1", and `number` is the
speaker's place in the order speakers first spoke, starting at 1.

**onLlmRawText** `LLMRawTextData`

Each chunk of text as the LLM streamed it.

**LLMRawTextData**

**text** `string`

The chunk of text.

**onTtsRawText** `TTSRawTextData`

Text the TTS speaks, as it is spoken.

**TTSRawTextData**

**text** `string`

The spoken text.

### Function Calling

**onLLMFunctionCallStarted** `LLMFunctionCallStartedData`

A function call has been initiated by the LLM. The metadata included depends
on the server's [`function_call_report_level`](https://docs.pipecat.ai/api-reference/server/rtvi/rtvi-observer#configuration) configuration.

**LLMFunctionCallStartedData**

**function\_name** `string`

Name of the function being called. Only included if report level is `NAME` or `FULL`.

**onLLMFunctionCallInProgress** `LLMFunctionCallInProgressData`

A function call is in progress. This replaces the deprecated `onLLMFunctionCall`
callback and is the event that triggers registered
[`FunctionCallHandler`s](https://docs.pipecat.ai/api-reference/client/js/client-methods#registerfunctioncallhandler)
when a `function_name` is present.

**LLMFunctionCallInProgressData**

**function\_name** `string`

Name of the function being called. Only included if report level is `NAME` or `FULL`.

**tool\_call\_id** `string`

Unique identifier for this function call.

**arguments** `Record\<string, unknown\>`

Arguments passed to the function. Only included if report level is `FULL`.

**onLLMFunctionCallStopped** `LLMFunctionCallStoppedData`

A function call has completed or been cancelled.

**LLMFunctionCallStoppedData**

**function\_name** `string`

Name of the function that was called. Only included if report level is `NAME` or `FULL`.

**tool\_call\_id** `string`

Identifier matching the original function call.

**cancelled** `boolean`

Whether the function call was cancelled before completing.

**result** `unknown`

The result of the function call, if available. Only included if report level is `FULL`.

**onLLMFunctionCall** `LLMFunctionCallData` *deprecated*

*Deprecated since client-js 1.6.0.* Use `onLLMFunctionCallInProgress` instead.
A function call request from the LLM.

### User Interface

**onUICommand** `data:UICommandData`

The bot sent a UI command for your app to act on. `data` is `{ command, payload }`;
standard commands are `scroll_to`, `highlight`, `select_text`, `click`, `focus`,
`set_input_value`, `toast`, and `navigate` (the [React
SDK](https://docs.pipecat.ai/api-reference/client/react/hooks.md#user-interface) ships default handlers).
See [the RTVI standard](https://docs.pipecat.ai/api-reference/standards/rtvi/latest.md#user-interface) for payload shapes.

**onUIJobGroup** `data:UIJobGroupData`

A lifecycle envelope for background work the bot dispatched, for rendering a
progress card. `data.kind` is one of `group_started`, `job_update`,
`job_completed`, `group_completed`. Cancel a group with
[`cancelUIJobGroup()`](https://docs.pipecat.ai/api-reference/client/js/client-methods#user-interface).

### Conversation Flows

**onFlowNodeEntered** `data:FlowNodeEnteredData`

The bot's conversation flow, built with Pipecat Flows, entered a node,
including its first node and a node it enters again (RTVI 2.4.0+). See
[`flowNode`](https://docs.pipecat.ai/api-reference/client/js/client-methods#flownode) for the fields
of `FlowNodeEnteredData`.

### Other

**onMetrics** `data:PipecatMetricsData`

Pipeline metrics data provided by Pipecat. [Learn
more](https://docs.pipecat.ai/pipecat/fundamentals/metrics.md).

## Events

Each callback described above has a corresponding event that can be listened for using the `.on()` method. This allows you to handle the same functionality using either callbacks or event listeners, depending on your preferred architecture.

Here's the complete reference mapping events to their corresponding callbacks:

### State and Connectivity Events

| Event Name | Callback Name | Data Type |
| - | - | - |
| `Connected` | `onConnected` | - |
| `Disconnected` | `onDisconnected` | - |
| `TransportStateChanged` | `onTransportStateChanged` | `TransportState` |
| `BotStarted` | `onBotStarted` | `unknown` |
| `BotReady` | `onBotReady` | `BotReadyData` |
| `BotConnected` | `onBotConnected` | `Participant` |
| `BotDisconnected` | `onBotDisconnected` | `Participant` |
| `ParticipantConnected` | `onParticipantJoined` | `Participant` |
| `ParticipantLeft` | `onParticipantLeft` | `Participant` |

### Message and Error Events

| Event Name | Callback Name | Data Type |
| - | - | - |
| `ServerMessage` | `onServerMessage` | `any` |
| `SystemLog` | `onSystemLog` | `SystemLogData` |
| `MessageError` | `onMessageError` | `RTVIMessage` |
| `Error` | `onError` | `RTVIMessage` |
| `UnsupportedFeature` | `onUnsupportedFeature` | `UnsupportedFeatureError` |

### Media Events

| Event Name | Callback Name | Data Type |
| - | - | - |
| `TrackStarted` | `onTrackStarted` | `MediaStreamTrack, Participant` |
| `TrackStopped` | `onTrackStopped` | `MediaStreamTrack, Participant` |
| `AvailableMicsUpdated` | `onAvailableMicsUpdated` | `MediaDeviceInfo[]` |
| `AvailableCamsUpdated` | `onAvailableCamsUpdated` | `MediaDeviceInfo[]` |
| `MicUpdated` | `onMicUpdated` | `MediaDeviceInfo` |
| `CamUpdated` | `onCamUpdated` | `MediaDeviceInfo` |
| `SpeakerUpdated` | `onSpeakerUpdated` | `MediaDeviceInfo` |
| `AvailableSpeakersUpdated` | `onAvailableSpeakersUpdated` | `MediaDeviceInfo[]` |
| `ScreenTrackStarted` | `onScreenTrackStarted` | `MediaStreamTrack, Participant` |
| `ScreenTrackStopped` | `onScreenTrackStopped` | `MediaStreamTrack, Participant` |
| `ScreenShareError` | `onScreenShareError` | `string` |
| `MediaStateUpdated` | `onMediaStateChanged` | `MediaState` |
| `MediaSupportUpdated` | `onMediaSupportChanged` | `MediaSupport` |
| `DeviceError` | `onDeviceError` | `DeviceError` |

### Audio Activity Events

| Event Name | Callback Name | Data Type |
| - | - | - |
| `ClientUserAudioLevel` | `onClientUserAudioLevel` | `number` |
| `ClientBotAudioLevel` | `onClientBotAudioLevel` | `number` |
| ~~`LocalAudioLevel`~~ | ~~`onLocalAudioLevel`~~ | `number` |
| ~~`RemoteAudioLevel`~~ | ~~`onRemoteAudioLevel`~~ | `number, Participant` |
| `ServerUserAudioLevel` | `onServerUserAudioLevel` | `AudioLevelData` |
| `ServerBotAudioLevel` | `onServerBotAudioLevel` | `AudioLevelData` |
| `BotStartedSpeaking` | `onBotStartedSpeaking` | - |
| `BotStoppedSpeaking` | `onBotStoppedSpeaking` | - |
| `BotInterrupted` | `onBotInterrupted` | - |
| `UserStartedSpeaking` | `onUserStartedSpeaking` | - |
| `UserStoppedSpeaking` | `onUserStoppedSpeaking` | - |
| `VadUserStartedSpeaking` | `onVadUserStartedSpeaking` | - |
| `VadUserStoppedSpeaking` | `onVadUserStoppedSpeaking` | - |
| `UserMuteStarted` | `onUserMuteStarted` | - |
| `UserMuteStopped` | `onUserMuteStopped` | - |

### Text and Transcription Events

| Event Name | Callback Name | Data Type |
| - | - | - |
| ~~`UserTranscript`~~ | ~~`onUserTranscript`~~ | `TranscriptData` |
| `UserInput` | `onUserInput` | `UserInputData` |
| `UserLlmText` | `onUserLlmText` | `UserLLMTextData` |
| `BotOutput` | `onBotOutput` | `BotOutputData` |
| ~~`BotTranscript`~~ | ~~`onBotTranscript`~~ | `BotLLMTextData` |
| ~~`BotLlmText`~~ | ~~`onBotLlmText`~~ | `BotLLMTextData` |
| ~~`BotTtsText`~~ | ~~`onBotTtsText`~~ | `BotTTSTextData` |
| `SttRawText` | `onSttRawText` | `STTRawTextData` |
| `LlmRawText` | `onLlmRawText` | `LLMRawTextData` |
| `TtsRawText` | `onTtsRawText` | `TTSRawTextData` |

### Service State Events

| Event Name | Callback Name | Data Type |
| - | - | - |
| `BotLlmSearchResponse` | `onBotLlmSearchResponse` | `BotLLMSearchResponseData` |
| `BotLlmMarker` | `onBotLlmMarker` | `BotLLMMarkerData` |
| `BotLlmStarted` | `onBotLlmStarted` | - |
| `BotLlmStopped` | `onBotLlmStopped` | - |
| `BotTtsStarted` | `onBotTtsStarted` | - |
| `BotTtsStopped` | `onBotTtsStopped` | - |

### Function Call Events

| Event Name | Callback Name | Data Type |
| - | - | - |
| `LLMFunctionCallStarted` | `onLLMFunctionCallStarted` | `LLMFunctionCallStartedData` |
| `LLMFunctionCallInProgress` | `onLLMFunctionCallInProgress` | `LLMFunctionCallInProgressData` |
| `LLMFunctionCallStopped` | `onLLMFunctionCallStopped` | `LLMFunctionCallStoppedData` |
| ~~`LLMFunctionCall`~~ | ~~`onLLMFunctionCall`~~ | `LLMFunctionCallData` |

### User Interface Events

| Event Name | Callback Name | Data Type |
| - | - | - |
| `UICommand` | `onUICommand` | `UICommandData` |
| `UIJobGroup` | `onUIJobGroup` | `UIJobGroupData` |

Streaming snapshots and sending UI events are [client methods](https://docs.pipecat.ai/api-reference/client/js/client-methods.md#user-interface); see [the RTVI standard](https://docs.pipecat.ai/api-reference/standards/rtvi/latest.md#user-interface) for payload types.

### Conversation Flow Events

| Event Name | Callback Name | Data Type |
| - | - | - |
| `FlowNodeEntered` | `onFlowNodeEntered` | `FlowNodeEnteredData` |

### Other Events

| Event Name | Callback Name | Data Type |
| - | - | - |
| `Metrics` | `onMetrics` | `PipecatMetricsData` |

## Usage Example

```typescript theme={null}
import { PipecatClient, RTVIEvent } from "@pipecat-ai/client-js";
import { DailyTransport } from "@pipecat-ai/daily-transport";

// Using callbacks
const pcClient = new PipecatClient({
  transport: new DailyTransport(),
  callbacks: {
    onBotReady: () => console.log("Bot ready via callback"),
    onUserInput: (data) => console.log("User said:", data.text),
  },
});

// Alternate approach: Using event listeners
pcClient.on(RTVIEvent.BotReady, () => {
  console.log("Bot ready via event");
});
```

## Transport Compatibility


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
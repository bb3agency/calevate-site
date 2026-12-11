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

# Media Management

> Managing microphones, cameras, speakers, and media tracks in Pipecat client applications.

**React**

You are currently viewing the React version of this page. Use the dropdown
to the right to customize this page for your client framework.

**JavaScript**

You are currently viewing the JavaScript version of this page. Use the
dropdown to the right to customize this page for your client framework.

**React Native**

You are currently viewing the React Native version of this page. Use the
dropdown to the right to customize this page for your client framework.

**iOS**

You are currently viewing the iOS version of this page. Use the dropdown to
the right to customize this page for your client framework.

**Android**

You are currently viewing the Android version of this page. Use the dropdown
to the right to customize this page for your client framework.

The Pipecat client handles media at two levels: **local devices** (the user's mic, camera, and speakers) and **media tracks** (the live audio/video streams flowing between client and bot). This page covers how to work with both.

## Bot audio output

**React**

Drop [`PipecatClientAudio`](https://docs.pipecat.ai/api-reference/client/react/components#pipecatclientaudio) inside your [`PipecatClientProvider`](https://docs.pipecat.ai/api-reference/client/react/components#pipecatclientprovider) and it handles everything — it mounts a hidden `<audio>` element and wires up the bot's audio track automatically:

```tsx theme={null}
import {
  PipecatClientAudio,
  PipecatClientProvider,
} from "@pipecat-ai/client-react";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <PipecatClientProvider client={client}>
    <App />
    <PipecatClientAudio /> {/* bot voice plays through this */}
  </PipecatClientProvider>,
);
```

No props required. Just make sure it lives inside the provider.

**JavaScript**

You need to attach the bot's audio track to an `<audio>` element manually. Listen for `TrackStarted` and attach any incoming bot audio track:

```ts theme={null}
import { RTVIEvent } from "@pipecat-ai/client-js";

const audioEl = document.createElement("audio");
audioEl.autoplay = true;
document.body.appendChild(audioEl);

client.on(RTVIEvent.TrackStarted, (track, participant) => {
  if (!participant?.local && track.kind === "audio") {
    audioEl.srcObject = new MediaStream([track]);
  }
});
```

**React Native**

Audio output is handled automatically by the platform via `DailyMediaManager` — no additional setup required. The bot's audio plays through the device speaker as soon as the session connects.

```tsx theme={null}
import { PipecatClient } from "@pipecat-ai/client-js";
import { RNSmallWebRTCTransport } from "@pipecat-ai/react-native-small-webrtc-transport";
import { DailyMediaManager } from "@pipecat-ai/react-native-daily-media-manager";

const client = new PipecatClient({
  transport: new RNSmallWebRTCTransport({
    mediaManager: new DailyMediaManager(),
  }),
  enableMic: true,
});
```

**iOS**

Audio output is handled automatically by the SDK — no additional setup required. The bot's audio plays through the device speaker as soon as the session connects.

**Android**

Audio output is handled automatically by the transport — no additional setup required. The bot's audio plays through the device speaker as soon as the session connects.

***

## Microphone

### Enabling and muting

**React**

Set `enableMic: true` in the [constructor](https://docs.pipecat.ai/api-reference/client/js/client-constructor.md) to start the session with the mic active. This is the default:

```tsx theme={null}
const client = new PipecatClient({
  transport: new DailyTransport(),
  enableMic: true,
});
```

**JavaScript**

Set `enableMic: true` in the [constructor](https://docs.pipecat.ai/api-reference/client/js/client-constructor.md) to start the session with the mic active. This is the default:

```tsx theme={null}
const client = new PipecatClient({
  transport: new DailyTransport(),
  enableMic: true,
});
```

**React Native**

Set `enableMic: true` in the [constructor](https://docs.pipecat.ai/api-reference/client/js/client-constructor.md) to start the session with the mic active. This is the default:

```tsx theme={null}
const client = new PipecatClient({
  transport: new DailyTransport(),
  enableMic: true,
});
```

**iOS**

Pass `enableMic: true` to `PipecatClientOptions` to start the session with the mic active. This is the default:

```swift theme={null}
// Inside a @MainActor function (e.g. your connect() method)
let options = PipecatClientOptions(transport: SmallWebRTCTransport(), enableMic: true)
let client = PipecatClient(options: options)
```

**Android**

Pass `enableMic = true` to `PipecatClientOptions` to start the session with the mic active. This is the default:

```kotlin theme={null}
val options = PipecatClientOptions(callbacks = callbacks, enableMic = true)
val client = PipecatClientSmallWebRTC(SmallWebRTCTransport(context), options)
```

**React**

Use [`usePipecatClientMicControl`](https://docs.pipecat.ai/api-reference/client/react/hooks#usepipecatclientmiccontrol) to mute and unmute within a component:

```tsx theme={null}
import { usePipecatClientMicControl } from "@pipecat-ai/client-react";

function MicButton() {
  const { enableMic, isMicEnabled } = usePipecatClientMicControl();

  return (
    <button onClick={() => enableMic(!isMicEnabled)}>
      {isMicEnabled ? "Mute" : "Unmute"}
    </button>
  );
}
```

Or use the headless [`PipecatClientMicToggle`](https://docs.pipecat.ai/api-reference/client/react/components#pipecatclientmictoggle) component, which provides the same state via a render prop.

**JavaScript**

Call [`enableMic()`](https://docs.pipecat.ai/api-reference/client/js/client-methods#enablemic-enable-boolean) to mute and unmute. Check the current state with [`isMicEnabled`](https://docs.pipecat.ai/api-reference/client/js/client-methods#ismicenabled):

```ts theme={null}
client.enableMic(false); // mute
client.enableMic(true); // unmute

const muted = !client.isMicEnabled;
```

**React Native**

Call [`enableMic()`](https://docs.pipecat.ai/api-reference/client/js/client-methods#enablemic-enable-boolean) to mute and unmute. Track state with `useState`:

```tsx theme={null}
import { useState } from "react";
import { Button } from "react-native";

function MicButton() {
  const [isMicEnabled, setIsMicEnabled] = useState(true);

  const toggle = () => {
    const next = !isMicEnabled;
    client.enableMic(next);
    setIsMicEnabled(next);
  };

  return <Button title={isMicEnabled ? "Mute" : "Unmute"} onPress={toggle} />;
}
```

**iOS**

Call `enableMic(enable:completion:)` to mute and unmute. Mark the enclosing function `@MainActor` so you can read and write published state directly inside the completion:

```swift theme={null}
@MainActor
func toggleMic() {
  client.enableMic(enable: !isMicEnabled) { [weak self] result in
    switch result {
    case .success():
      self.isMicEnabled = self.client.isMicEnabled ?? false
    case .failure(let error):
      print("Mic toggle error: \(error)")
    }
  }
}
```

Check current state with `client.isMicEnabled`.

**Android**

Call `enableMic()` to mute and unmute. It returns a `Future` you can chain:

```kotlin theme={null}
fun toggleMic() {
    client.enableMic(!client.isMicEnabled).withCallback { result ->
        result.errorOrNull?.let { Log.e("Bot", "Mic error: ${it.description}") }
    }
}
```

Check current state with `client.isMicEnabled`.

### Switching microphones

**React**

[`usePipecatClientMediaDevices`](https://docs.pipecat.ai/api-reference/client/react/hooks#usepipecatclientmediadevices) gives you a reactive device list and setters:

```tsx theme={null}
import { usePipecatClientMediaDevices } from "@pipecat-ai/client-react";

function MicSelector() {
  const { availableMics, selectedMic, updateMic } =
    usePipecatClientMediaDevices();

  return (
    <select
      value={selectedMic?.deviceId}
      onChange={(e) => updateMic(e.target.value)}
    >
      {availableMics.map((mic) => (
        <option key={mic.deviceId} value={mic.deviceId}>
          {mic.label}
        </option>
      ))}
    </select>
  );
}
```

**JavaScript**

Enumerate available devices with [`getAllMics()`](https://docs.pipecat.ai/api-reference/client/js/client-methods#getallmics), then switch by `deviceId` using [`updateMic()`](https://docs.pipecat.ai/api-reference/client/js/client-methods#updatemic):

```ts theme={null}
const mics = await client.getAllMics();
client.updateMic(mics[1].deviceId);
```

Listen for `AvailableMicsUpdated` to react when devices are plugged in or removed:

```ts theme={null}
client.on(RTVIEvent.AvailableMicsUpdated, (mics) => {
  renderMicList(mics);
});
```

**React Native**

Enumerate available devices with [`getAllMics()`](https://docs.pipecat.ai/api-reference/client/js/client-methods#getallmics), then switch by `deviceId` using [`updateMic()`](https://docs.pipecat.ai/api-reference/client/js/client-methods#updatemic):

```tsx theme={null}
const mics = await client.getAllMics();
client.updateMic(mics[1].deviceId);
```

**iOS**

Enumerate available microphones with `getAllMics()` and switch with `updateMic(micId:completion:)`:

```swift theme={null}
let mics = client.getAllMics() // [MediaDeviceInfo]
client.updateMic(micId: mics[1].id, completion: nil)
```

Listen for device changes via the delegate:

```swift theme={null}
func onAvailableMicsUpdated(mics: [MediaDeviceInfo]) {
  Task { @MainActor in
    self.availableMics = mics
  }
}
```

**Android**

Enumerate available microphones with `getAllMics()` and switch with `updateMic()`:

```kotlin theme={null}
client.getAllMics().withCallback { result ->
    val mics = result.valueOrNull ?: return@withCallback
    client.updateMic(mics[1].id)
}
```

Listen for device changes via the callback:

```kotlin theme={null}
override fun onAvailableMicsUpdated(mics: List<MediaDeviceInfo>) {
    this@MyManager.availableMics.value = mics
}
```

***

## Camera

**React**

Camera is disabled by default. Enable it in the [constructor](https://docs.pipecat.ai/api-reference/client/js/client-constructor.md):

```tsx theme={null}
const client = new PipecatClient({
  transport: new DailyTransport(),
  enableCam: true,
});
```

**JavaScript**

Camera is disabled by default. Enable it in the [constructor](https://docs.pipecat.ai/api-reference/client/js/client-constructor.md):

```tsx theme={null}
const client = new PipecatClient({
  transport: new DailyTransport(),
  enableCam: true,
});
```

**React Native**

Camera is disabled by default. Enable it in the [constructor](https://docs.pipecat.ai/api-reference/client/js/client-constructor.md):

```tsx theme={null}
const client = new PipecatClient({
  transport: new DailyTransport(),
  enableCam: true,
});
```

**iOS**

Camera is disabled by default. Pass `enableCam: true` to `PipecatClientOptions` to enable it at session start:

```swift theme={null}
// Inside a @MainActor function (e.g. your connect() method)
let options = PipecatClientOptions(
  transport: SmallWebRTCTransport(),
  enableMic: true,
  enableCam: true
)
let client = PipecatClient(options: options)
```

> [!NOTE]
>
> Not all transports support video. `enableCam` has no effect on transports that
> don't support it (e.g. WebSocket).

**React**

Use [`usePipecatClientCamControl`](https://docs.pipecat.ai/api-reference/client/react/hooks#usepipecatclientcamcontrol) to toggle the camera, and [`PipecatClientVideo`](https://docs.pipecat.ai/api-reference/client/react/components#pipecatclientvideo) to render the feed:

```tsx theme={null}
import { usePipecatClientCamControl } from "@pipecat-ai/client-react";

const { enableCam, isCamEnabled } = usePipecatClientCamControl();
```

```tsx theme={null}
import { PipecatClientVideo } from "@pipecat-ai/client-react";

<PipecatClientVideo participant="local" fit="cover" mirror />;
```

Use `participant="bot"` to render the bot's video feed instead. Switch cameras via `availableCams` / `updateCam` from [`usePipecatClientMediaDevices`](https://docs.pipecat.ai/api-reference/client/react/hooks#usepipecatclientmediadevices).

**JavaScript**

Toggle the camera with [`enableCam()`](https://docs.pipecat.ai/api-reference/client/js/client-methods#enablecam-enable-boolean) and check state with [`isCamEnabled`](https://docs.pipecat.ai/api-reference/client/js/client-methods#iscamenabled):

```ts theme={null}
client.enableCam(true);
const isOn = client.isCamEnabled;
```

To render the local video feed, attach the track to a `<video>` element after the session starts:

```ts theme={null}
client.on(RTVIEvent.TrackStarted, (track, participant) => {
  if (participant?.local && track.kind === "video") {
    const videoEl = document.getElementById("local-video") as HTMLVideoElement;
    videoEl.srcObject = new MediaStream([track]);
  }
});
```

Switch cameras with [`getAllCams()`](https://docs.pipecat.ai/api-reference/client/js/client-methods#getallcams) / [`updateCam()`](https://docs.pipecat.ai/api-reference/client/js/client-methods#updatecam).

**React Native**

Toggle the camera with [`enableCam()`](https://docs.pipecat.ai/api-reference/client/js/client-methods#enablecam-enable-boolean):

```tsx theme={null}
client.enableCam(true);
const isOn = client.isCamEnabled;
```

Switch cameras with [`getAllCams()`](https://docs.pipecat.ai/api-reference/client/js/client-methods#getallcams) / [`updateCam()`](https://docs.pipecat.ai/api-reference/client/js/client-methods#updatecam). To render video, use the `DailyMediaManager`'s video rendering capabilities per the React Native Daily SDK docs.

**iOS**

Toggle the camera during a session with `enableCam(enable:completion:)`:

```swift theme={null}
@MainActor
func toggleCam() {
  client.enableCam(enable: !isCamEnabled) { [weak self] result in
    switch result {
    case .success():
      self.isCamEnabled = self.client.isCamEnabled ?? false
    case .failure(let error):
      print("Cam toggle error: \(error)")
    }
  }
}
```

Switch cameras with `getAllCams()` and `updateCam(camId:completion:)`:

```swift theme={null}
let cams = client.getAllCams() // [MediaDeviceInfo]
client.updateCam(camId: cams[1].id, completion: nil)
```

Receive track events to store the video track for rendering:

```swift theme={null}
func onTrackStarted(track: MediaStreamTrack, participant: Participant?) {
  Task { @MainActor in
    if track.kind == .video {
      if participant?.local ?? true {
        self.localCamTrackId = track.id
      } else {
        self.botCamTrackId = track.id
      }
    }
  }
}
```

**Android**

Enable the camera via `PipecatClientOptions` and toggle it with `enableCam()`:

```kotlin theme={null}
val options = PipecatClientOptions(callbacks = callbacks, enableCam = true)

client.enableCam(true)
val isOn = client.isCamEnabled
```

Access the camera feed via `onTracksUpdated`:

```kotlin theme={null}
override fun onTracksUpdated(tracks: Tracks) {
    this@MyManager.tracks.value = tracks
    // tracks.local?.video — local camera track
    // tracks.bot?.video — bot video track
}
```

Switch cameras with `getAllCams()` / `updateCam()`:

```kotlin theme={null}
client.getAllCams().withCallback { result ->
    val cams = result.valueOrNull ?: return@withCallback
    client.updateCam(cams[1].id)
}
```

***

## Speakers

**React**

Enumerate and switch output devices via [`usePipecatClientMediaDevices`](https://docs.pipecat.ai/api-reference/client/react/hooks#usepipecatclientmediadevices):

```tsx theme={null}
const { availableSpeakers, selectedSpeaker, updateSpeaker } =
  usePipecatClientMediaDevices();
```

**JavaScript**

Enumerate and switch output devices with [`getAllSpeakers()`](https://docs.pipecat.ai/api-reference/client/js/client-methods#getallspeakers) / [`updateSpeaker()`](https://docs.pipecat.ai/api-reference/client/js/client-methods#updatespeaker):

```ts theme={null}
const speakers = await client.getAllSpeakers();
client.updateSpeaker(speakers[0].deviceId);
```

**React Native**

Audio routing (speaker vs. earpiece) is managed by the platform and `DailyMediaManager`. To switch between speaker and earpiece, use `updateSpeaker()` or `updateMic()` — on mobile, changing the audio input and output are linked, so either method has the same effect:

```tsx theme={null}
const speakers = await client.getAllSpeakers();
client.updateSpeaker(speakers[0].deviceId);
```

**iOS**

To switch between speaker and earpiece, use `updateSpeaker()` or `updateMic()` — on mobile, changing the audio input and output are linked, so either method has the same effect:

```swift theme={null}
const speakers = await self.client.getAllSpeakers();
self.client.updateSpeaker(speakers[0].deviceId);
```

**Android**

Audio routing (speakerphone vs. earpiece) is controlled through the mic device API — like on iOS, input and output are linked, so switching the "mic" switches the audio route. The SmallWebRTC, Gemini, and OpenAI transports expose static constants for the two routes:

```kotlin theme={null}
client.updateMic(SmallWebRTCTransport.AudioDevices.Speakerphone.id)
client.updateMic(SmallWebRTCTransport.AudioDevices.Earpiece.id)
```

The same `AudioDevices` constants are available on `GeminiLiveWebsocketTransport` and `OpenAIRealtimeWebRTCTransport`. With the Daily transport, enumerate the available audio routes (including Bluetooth and wired headsets) with `getAllMics()` and pass the chosen device id to `updateMic()`.

***

## Device initialization before connecting

By default, device access is requested when `connect()` is called. If you want to enumerate or test devices before the session starts — for example, to show a device picker pre-call — call [`initDevices()`](https://docs.pipecat.ai/api-reference/client/js/client-methods#initdevices) first:

```tsx theme={null}
await client.initDevices();
// devices are now available; user hasn't connected yet
const mics = await client.getAllMics();
```

***

## Media tracks

For advanced use cases — custom rendering, audio processing, recording — you can access the raw `MediaStreamTrack` objects directly.

**React**

Use [`usePipecatClientMediaTrack`](https://docs.pipecat.ai/api-reference/client/react/hooks#usepipecatclientmediatrack):

```tsx theme={null}
import { usePipecatClientMediaTrack } from "@pipecat-ai/client-react";

function CustomAudioViz() {
  const botAudio = usePipecatClientMediaTrack("audio", "bot");

  useEffect(() => {
    if (!botAudio) return;
    // attach to Web Audio API, recorder, etc.
  }, [botAudio]);
}
```

**JavaScript**

Use [`tracks()`](https://docs.pipecat.ai/api-reference/client/js/client-methods#tracks) to access tracks synchronously once the session is ready:

```ts theme={null}
const { local, bot } = client.tracks();
// local.audio, local.video, bot.audio, bot.video
```

Or listen for [`TrackStarted`](https://docs.pipecat.ai/api-reference/client/js/callbacks#media-events) to be notified as tracks become available:

```ts theme={null}
client.on(RTVIEvent.TrackStarted, (track, participant) => {
  // attach to Web Audio API, recorder, etc.
});
```

**React Native**

Use [`tracks()`](https://docs.pipecat.ai/api-reference/client/js/client-methods#tracks) to access tracks synchronously once the session is ready:

```tsx theme={null}
const { local, bot } = client.tracks();
// local.audio, local.video, bot.audio, bot.video
```

Or listen for `TrackStarted` to be notified as tracks become available:

```tsx theme={null}
useEffect(() => {
  const handler = (track, participant) => {
    // process track as needed
  };
  client.on(RTVIEvent.TrackStarted, handler);
  return () => client.off(RTVIEvent.TrackStarted, handler);
}, []);
```

**iOS**

Use `client.tracks()` to get the current tracks synchronously once the session is ready, or implement `onTrackStarted` in your delegate to be notified as they arrive:

```swift theme={null}
// Synchronous access once connected
let tracks = client.tracks
// tracks?.local.audio, tracks?.local.video, tracks?.bot?.audio, tracks?.bot?.video

// Or via delegate
func onTrackStarted(track: MediaStreamTrack, participant: Participant?) {
  Task { @MainActor in
    switch (track.kind, participant?.local) {
    case (.audio, false):
      // bot audio track — handled automatically
      break
    case (.video, true):
      self.localCamTrackId = track.id
    case (.video, _):
      self.botCamTrackId = track.id
    default:
      break
    }
  }
}
```

**Android**

Override `onTracksUpdated` to be notified when tracks change:

```kotlin theme={null}
override fun onTracksUpdated(tracks: Tracks) {
    this@MyManager.tracks.value = tracks
    // tracks.local?.audio — local mic track
    // tracks.local?.video — local camera track
    // tracks.bot?.audio — bot audio track
    // tracks.bot?.video — bot video track
}
```

***

## Audio visualization

**React**

The React SDK includes [`VoiceVisualizer`](https://docs.pipecat.ai/api-reference/client/react/components#voicevisualizer), a canvas-based component that renders audio level bars for any participant:

```tsx theme={null}
import { VoiceVisualizer } from "@pipecat-ai/client-react";

<VoiceVisualizer
  participantType="local"
  barColor="#3b82f6"
  barCount={5}
  barWidth={4}
  barMaxHeight={24}
/>;
```

Set `participantType="bot"` to visualize the bot's audio instead.

**JavaScript**

Listen for `ClientUserAudioLevel` and `ClientBotAudioLevel` events, which fire continuously with gain values between 0 and 1, and drive your own visualization:

```ts theme={null}
const canvas = document.getElementById("viz") as HTMLCanvasElement;
const ctx = canvas.getContext("2d")!;

client.on(RTVIEvent.ClientUserAudioLevel, (level) => {
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.fillStyle = "#3b82f6";
  ctx.fillRect(0, 0, canvas.width * level, canvas.height);
});
```

**React Native**

Listen for `LocalAudioLevel` and `RemoteAudioLevel` events and drive your own visualization with `Animated` or any drawing library:

```tsx theme={null}
import { RTVIEvent } from "@pipecat-ai/client-js";
import { useState, useEffect } from "react";
import { View } from "react-native";

function AudioViz() {
  const [level, setLevel] = useState(0);

  useEffect(() => {
    const handler = (l) => setLevel(l);
    client.on(RTVIEvent.LocalAudioLevel, handler);
    return () => client.off(RTVIEvent.LocalAudioLevel, handler);
  }, []);

  return (
    <View style={{ width: 200, height: 8, backgroundColor: "#eee" }}>
      <View
        style={{ width: 200 * level, height: 8, backgroundColor: "#3b82f6" }}
      />
    </View>
  );
}
```

**iOS**

Receive audio level callbacks via the delegate and drive your own SwiftUI visualization:

```swift theme={null}
@Published var localAudioLevel: Float = 0
@Published var remoteAudioLevel: Float = 0

func onLocalAudioLevel(level: Float) {
  Task { @MainActor in
    self.localAudioLevel = level
  }
}

func onRemoteAudioLevel(level: Float, participant: Participant) {
  Task { @MainActor in
    self.remoteAudioLevel = level
  }
}
```

```swift theme={null}
// In your SwiftUI view
GeometryReader { geo in
  Rectangle()
    .fill(Color.blue)
    .frame(width: geo.size.width * CGFloat(model.localAudioLevel))
}
.frame(height: 8)
```

**Android**

Override the audio level callbacks and drive your own Compose visualization:

```kotlin theme={null}
val localAudioLevel = mutableFloatStateOf(0f)
val remoteAudioLevel = mutableFloatStateOf(0f)

// In PipecatEventCallbacks:
override fun onUserAudioLevel(level: Float) {
    localAudioLevel.floatValue = level
}

override fun onRemoteAudioLevel(level: Float, participant: Participant) {
    remoteAudioLevel.floatValue = level
}
```

```kotlin theme={null}
// In your Composable:
@Composable
fun AudioViz(manager: MyManager) {
    val level = manager.localAudioLevel.floatValue
    Box(
        Modifier
            .fillMaxWidth()
            .height(8.dp)
            .background(Color.LightGray)
    ) {
        Box(
            Modifier
                .fillMaxWidth(level)
                .fillMaxHeight()
                .background(Color.Blue)
        )
    }
}
```

***

## API reference

**React**

> [card] [Client Methods — Devices](https://docs.pipecat.ai/api-reference/client/js/client-methods.md#devices)
>
> `initDevices`, `getAllMics`, `enableMic`, and more

> [card] [React Hooks](https://docs.pipecat.ai/api-reference/client/react/hooks.md)
>
> `usePipecatClientMediaDevices`, `usePipecatClientMicControl`,
> `usePipecatClientCamControl`, `usePipecatClientMediaTrack`

> [card] [React Components](https://docs.pipecat.ai/api-reference/client/react/components.md)
>
> `PipecatClientAudio`, `PipecatClientVideo`, `PipecatClientMicToggle`,
> `PipecatClientCamToggle`, `VoiceVisualizer`

**JavaScript**

> [card] [Client Methods — Devices](https://docs.pipecat.ai/api-reference/client/js/client-methods.md#devices)
>
> `initDevices`, `getAllMics`, `updateMic`, `enableMic`, `tracks`, and more

**React Native**

> [card] [Client Methods — Devices](https://docs.pipecat.ai/api-reference/client/js/client-methods.md#devices)
>
> `initDevices`, `getAllMics`, `updateMic`, `enableMic`, `tracks`, and more

**iOS**

> [card] [iOS SDK Reference](https://docs.pipecat.ai/api-reference/client/ios/overview.md)
>
> Full API reference including `PipecatClientDelegate` and device management

**Android**

> [card] [Android SDK Reference](https://docs.pipecat.ai/api-reference/client/android/overview.md)
>
> Full API reference including `PipecatEventCallbacks` and device management


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
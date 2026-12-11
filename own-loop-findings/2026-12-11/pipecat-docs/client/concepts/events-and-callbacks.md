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

# Events & Callbacks

> How to respond to bot and session events in Pipecat client applications.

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

The Pipecat client emits events throughout the session lifecycle — when the bot connects, when the user speaks, when a transcript arrives, and more.

## Subscribing to events

### Callbacks

**React**

Pass handlers in the `PipecatClient` constructor. Good for events you always want to handle, defined once at setup:

```tsx theme={null}
const client = new PipecatClient({
  transport: new DailyTransport(),
  callbacks: {
    onBotReady: () => console.log("Bot is ready"),
    onUserTranscript: (data) => console.log("User said:", data.text),
  },
});
```

**JavaScript**

Pass handlers in the `PipecatClient` constructor. Good for events you always want to handle, defined once at setup:

```tsx theme={null}
const client = new PipecatClient({
  transport: new DailyTransport(),
  callbacks: {
    onBotReady: () => console.log("Bot is ready"),
    onUserTranscript: (data) => console.log("User said:", data.text),
  },
});
```

**React Native**

Pass handlers in the `PipecatClient` constructor. Good for events you always want to handle, defined once at setup:

```tsx theme={null}
const client = new PipecatClient({
  transport: new DailyTransport(),
  callbacks: {
    onBotReady: () => console.log("Bot is ready"),
    onUserTranscript: (data) => console.log("User said:", data.text),
  },
});
```

**iOS**

iOS uses the delegate pattern rather than constructor callbacks — see [Event listeners](#event-listeners) below.

**Android**

Android uses `PipecatEventCallbacks` rather than a callbacks map — see [Event listeners](#event-listeners) below.

### Event listeners

**React**

In React, use the `useRTVIClientEvent` hook to subscribe within a component. It handles registration and cleanup automatically when the component mounts and unmounts:

```tsx theme={null}
import { RTVIEvent } from "@pipecat-ai/client-js";
import { useRTVIClientEvent } from "@pipecat-ai/client-react";

function TranscriptDisplay() {
  useRTVIClientEvent(
    RTVIEvent.UserTranscript,
    useCallback((data) => {
      if (data.final) setTranscript(data.text);
    }, []),
  );
}
```

You can also use `.on()` directly on the client instance, but `useRTVIClientEvent` is preferred in React since it avoids stale closure issues and cleans up automatically.

**JavaScript**

Add handlers with `.on()` at any point — useful for dynamic subscriptions or when you want to add and remove handlers at runtime:

```tsx theme={null}
client.on(RTVIEvent.BotReady, () => console.log("Bot is ready"));
client.on(RTVIEvent.UserTranscript, (data) =>
  console.log("User said:", data.text),
);
```

Callbacks and event listeners are equivalent — use whichever pattern fits your architecture.

**React Native**

Use `useEffect` with `.on()` and `.off()` to subscribe and clean up within a component:

```tsx theme={null}
import { RTVIEvent, TranscriptData } from "@pipecat-ai/client-js";
import { useEffect } from "react";

function TranscriptDisplay() {
  useEffect(() => {
    const handler = (data: TranscriptData) => {
      if (data.final) setTranscript(data.text);
    };
    client.on(RTVIEvent.UserTranscript, handler);
    return () => client.off(RTVIEvent.UserTranscript, handler);
  }, []);
}
```

Always return a cleanup function from `useEffect` to remove the listener when the component unmounts.

**iOS**

Conform your model to `PipecatClientDelegate` and assign it as the delegate after creating the client. `PipecatClient` is `@MainActor`, so create and use it from a `@MainActor` context. All delegate methods are optional — implement only what you need:

```swift theme={null}
// Inside a @MainActor function (e.g. your connect() method)
let options = PipecatClientOptions(transport: SmallWebRTCTransport(), enableMic: true)
let client = PipecatClient(options: options)
client.delegate = self
```

```swift theme={null}
extension MyModel: PipecatClientDelegate {
  func onBotReady(botReadyData: BotReadyData) {
    Task { @MainActor in
      print("Bot is ready")
    }
  }

  func onUserTranscript(data: Transcript) {
    Task { @MainActor in
      if data.final ?? false { setTranscript(data.text) }
    }
  }
}
```

Delegate callbacks may arrive off the main actor — always use `Task { @MainActor in }` before updating `@Published` properties or any UI state.

**Android**

Extend `PipecatEventCallbacks` and pass it via `PipecatClientOptions`. Override only the methods you need:

```kotlin theme={null}
val callbacks = object : PipecatEventCallbacks() {
    override fun onBackendError(message: String) {
        Log.e("Bot", "Backend error: $message")
    }

    override fun onBotReady(data: BotReadyData) {
        Log.d("Bot", "Bot is ready")
    }

    override fun onUserTranscript(data: Transcript) {
        if (data.final) setTranscript(data.text)
    }
}

val options = PipecatClientOptions(callbacks = callbacks, enableMic = true)
val client = PipecatClientSmallWebRTC(SmallWebRTCTransport(context), options)
```

Callbacks run on the main thread and can update Compose `mutableStateOf` directly.

***

## Event reference

### Session and connectivity

These events track the connection state of the client and bot. See [Session Lifecycle](https://docs.pipecat.ai/client/concepts/session-lifecycle.md) for the full state progression.

| Event | Callback | When it fires |
| - | - | - |
| `Connected` | `onConnected` | Client transport connection established |
| `Disconnected` | `onDisconnected` | Client disconnected (intentional or error) |
| `TransportStateChanged` | `onTransportStateChanged` | Any transport state change; receives the new `TransportState` string |
| `BotConnected` | `onBotConnected` | Bot joined the transport; pipeline may still be initializing |
| `BotReady` | `onBotReady` | Bot pipeline is ready; safe to send messages and expect audio |
| `BotDisconnected` | `onBotDisconnected` | Bot left the session; client will also disconnect unless `disconnectOnBotDisconnect: false` |
| `ParticipantConnected` | `onParticipantJoined` | Any participant joined (bot, local, or other) |
| `ParticipantLeft` | `onParticipantLeft` | Any participant left (bot, local, or other) |

> [!TIP]
>
> `BotReady` receives a `BotReadyData` object with a `version` field — the RTVI
> version the bot is running. You can use this to check compatibility if your
> client and server may be on different versions.

### Voice activity

These events are driven by the bot's VAD (voice activity detection) model. VAD is smarter than tracking raw audio levels — it understands turn-taking, so it can distinguish between a user who has finished speaking and one who has simply paused or is speaking slowly.

| Event | Callback | When it fires |
| - | - | - |
| `UserStartedSpeaking` | `onUserStartedSpeaking` | VAD detected the user started speaking |
| `UserStoppedSpeaking` | `onUserStoppedSpeaking` | VAD detected the user stopped speaking |
| `BotStartedSpeaking` | `onBotStartedSpeaking` | Bot started sending audio |
| `BotStoppedSpeaking` | `onBotStoppedSpeaking` | Bot stopped sending audio |
| `BotInterrupted` | `onBotInterrupted` | Bot's in-flight output was cut off (RTVI 2.0.0+) |
| `VadUserStartedSpeaking` | `onVadUserStartedSpeaking` | Bot's VAD heard the user start, before the turn starts (needs `vad_user_speaking_enabled`) |
| `VadUserStoppedSpeaking` | `onVadUserStoppedSpeaking` | Bot's VAD heard the user stop, before the turn ends (needs `vad_user_speaking_enabled`) |
| `ClientUserAudioLevel` | `onClientUserAudioLevel` | Microphone level (0–1) the transport measures; fires continuously |
| `ClientBotAudioLevel` | `onClientBotAudioLevel` | Bot audio level (0–1) the transport measures; fires continuously |
| `ServerUserAudioLevel` | `onServerUserAudioLevel` | User audio level (0–1) the bot measures (needs `user_audio_level_enabled`) |
| `ServerBotAudioLevel` | `onServerBotAudioLevel` | Bot audio level (0–1) the bot measures (needs `bot_audio_level_enabled`) |
| `UserMuteStarted` | `onUserMuteStarted` | Server started ignoring client audio (server-side mute) |
| `UserMuteStopped` | `onUserMuteStopped` | Server resumed processing client audio |

> [!TIP]
>
> `UserMuteStarted`/`UserMuteStopped` reflect server-side muting — the client
> continues sending audio, but the bot is ignoring it. Use these to update your
> UI (e.g., show a muted indicator) without actually stopping the local mic.

### Transcription and bot output

| Event | Callback | Data | When it fires |
| - | - | - | - |
| `UserTranscript` | `onUserTranscript` | `TranscriptData` | User speech transcribed; fires for both partial (`final: false`) and final results |
| `BotOutput` | `onBotOutput` | `BotOutputData` | Bot text output, typically aggregated by sentence or word during TTS synthesis |
| `BotLlmText` | `onBotLlmText` | `BotLLMTextData` | Raw LLM token stream |
| `BotLlmStarted` | `onBotLlmStarted` | — | LLM inference started |
| `BotLlmStopped` | `onBotLlmStopped` | — | LLM inference finished |
| `BotTtsText` | `onBotTtsText` | `BotTTSTextData` | Words from TTS as they are synthesized (streaming TTS only) |
| `BotTtsStarted` | `onBotTtsStarted` | — | TTS synthesis started |
| `BotTtsStopped` | `onBotTtsStopped` | — | TTS synthesis finished |

`UserTranscript` fires continuously as speech is recognized. Check `data.final` to distinguish committed transcripts from work-in-progress partials:

**React**

```tsx theme={null}
useRTVIClientEvent(
  RTVIEvent.UserTranscript,
  useCallback((data) => {
    if (data.final) {
      addMessage(data.text); // committed
    } else {
      updatePartial(data.text); // still in progress
    }
  }, []),
);
```

**JavaScript**

```tsx theme={null}
client.on(RTVIEvent.UserTranscript, (data) => {
  if (data.final) {
    addMessage(data.text); // committed
  } else {
    updatePartial(data.text); // still in progress
  }
});
```

**React Native**

```tsx theme={null}
useEffect(() => {
  const handler = (data: TranscriptData) => {
    if (data.final) {
      addMessage(data.text); // committed
    } else {
      updatePartial(data.text); // still in progress
    }
  };
  client.on(RTVIEvent.UserTranscript, handler);
  return () => client.off(RTVIEvent.UserTranscript, handler);
}, []);
```

**iOS**

```swift theme={null}
func onUserTranscript(data: Transcript) {
  Task { @MainActor in
    if data.final ?? false {
      addMessage(data.text) // committed
    } else {
      updatePartial(data.text) // still in progress
    }
  }
}
```

**Android**

```kotlin theme={null}
override fun onUserTranscript(data: Transcript) {
    if (data.final) {
        addMessage(data.text) // committed
    } else {
        updatePartial(data.text) // still in progress
    }
}
```

`BotOutput` is the recommended way to display the bot's response text. It provides the best possible representation of what the bot is saying — supporting interruptions and unspoken responses. By default, Pipecat aggregates output by sentences and words (assuming your TTS supports streaming), but custom aggregation strategies are supported too - like breaking out code snippets or other structured content:

**React**

```tsx theme={null}
useRTVIClientEvent(
  RTVIEvent.BotOutput,
  useCallback((data) => {
    if (data.output_type === "sentence") {
      appendSentence(data.text);
    }
  }, []),
);
```

**JavaScript**

```tsx theme={null}
client.on(RTVIEvent.BotOutput, (data) => {
  if (data.output_type === "sentence") {
    appendSentence(data.text);
  }
});
```

**React Native**

```tsx theme={null}
useEffect(() => {
  const handler = (data: BotOutputData) => {
    if (data.output_type === "sentence") {
      appendSentence(data.text);
    }
  };
  client.on(RTVIEvent.BotOutput, handler);
  return () => client.off(RTVIEvent.BotOutput, handler);
}, []);
```

**iOS**

The iOS SDK exposes `onBotOutput` for the bot's text output:

```swift theme={null}
func onBotOutput(data: BotOutputData) {
  Task { @MainActor in
    appendSentence(data.text)
  }
}
```

**Android**

`onBotOutput` receives the bot's text output:

```kotlin theme={null}
override fun onBotOutput(data: BotOutputData) {
    appendSentence(data.text)
}
```

### Errors

| Event | Callback | When it fires |
| - | - | - |
| `Error` | `onError` | Bot signalled an error; `data.fatal` is `true` if the session is unrecoverable |
| `MessageError` | `onMessageError` | A client message failed or got an error response |

Always handle `Error`. If `data.fatal` is `true`, the bot has already disconnected — update your UI accordingly:

**React**

```tsx theme={null}
useRTVIClientEvent(
  RTVIEvent.Error,
  useCallback(({ data }) => {
    if (data.fatal) {
      showReconnectPrompt(data.error);
    } else {
      showToast(data.error);
    }
  }, []),
);
```

**JavaScript**

```tsx theme={null}
client.on(RTVIEvent.Error, ({ data }) => {
  if (data.fatal) {
    showReconnectPrompt(data.error);
  } else {
    showToast(data.error);
  }
});
```

**React Native**

```tsx theme={null}
useEffect(() => {
  const handler = ({ data: ErrorData }) => {
    if (data.fatal) {
      showReconnectPrompt(data.error);
    } else {
      showToast(data.error);
    }
  };
  client.on(RTVIEvent.Error, handler);
  return () => client.off(RTVIEvent.Error, handler);
}, []);
```

**iOS**

```swift theme={null}
func onError(message: RTVIMessageInbound) {
  Task { @MainActor in
    // message.data contains the error description string
    showError(message.data ?? "Unknown error")
  }
}
```

**Android**

```kotlin theme={null}
override fun onBackendError(message: String) {
    showError(message)
}
```

### Devices and tracks

| Event | Callback | When it fires |
| - | - | - |
| `AvailableMicsUpdated` | `onAvailableMicsUpdated` | Mic list changed or `initDevices()` called |
| `AvailableCamsUpdated` | `onAvailableCamsUpdated` | Camera list changed or `initDevices()` called |
| `AvailableSpeakersUpdated` | `onAvailableSpeakersUpdated` | Speaker list changed or `initDevices()` called |
| `MicUpdated` | `onMicUpdated` | Active microphone changed |
| `CamUpdated` | `onCamUpdated` | Active camera changed |
| `SpeakerUpdated` | `onSpeakerUpdated` | Active speaker changed |
| `DeviceError` | `onDeviceError` | Mic, camera, or permission error |
| `TrackStarted` | `onTrackStarted` | A media track (audio or video) became playable |
| `TrackStopped` | `onTrackStopped` | A media track stopped |

### Function calling

**React**

These events fire when the bot's LLM makes a function call. Use them to track status and display relevant UI (e.g., a loading spinner while the call is in progress).

| Event | Callback | When it fires |
| - | - | - |
| `LLMFunctionCallStarted` | `onLLMFunctionCallStarted` | LLM initiated a function call |
| `LLMFunctionCallInProgress` | `onLLMFunctionCallInProgress` | Function call is executing; triggers registered `FunctionCallHandler`s |
| `LLMFunctionCallStopped` | `onLLMFunctionCallStopped` | Function call completed or was cancelled |

**JavaScript**

These events fire when the bot's LLM makes a function call. Use them to track status and display relevant UI (e.g., a loading spinner while the call is in progress).

| Event | Callback | When it fires |
| - | - | - |
| `LLMFunctionCallStarted` | `onLLMFunctionCallStarted` | LLM initiated a function call |
| `LLMFunctionCallInProgress` | `onLLMFunctionCallInProgress` | Function call is executing; triggers registered `FunctionCallHandler`s |
| `LLMFunctionCallStopped` | `onLLMFunctionCallStopped` | Function call completed or was cancelled |

**React Native**

These events fire when the bot's LLM makes a function call. Use them to track status and display relevant UI (e.g., a loading spinner while the call is in progress).

| Event | Callback | When it fires |
| - | - | - |
| `LLMFunctionCallStarted` | `onLLMFunctionCallStarted` | LLM initiated a function call |
| `LLMFunctionCallInProgress` | `onLLMFunctionCallInProgress` | Function call is executing; triggers registered `FunctionCallHandler`s |
| `LLMFunctionCallStopped` | `onLLMFunctionCallStopped` | Function call completed or was cancelled |

**iOS**

iOS uses a single `onLLMFunctionCall` delegate method for function calls. The SDK calls it with the function name, arguments, and an `onResult` closure you must invoke with the function's return value:

```swift theme={null}
func onLLMFunctionCall(
  functionCallData: LLMFunctionCallData,
  onResult: ((Value) async -> Void)
) async {
  if functionCallData.functionName == "get_weather" {
    let city = functionCallData.args.asObject["city"]?.asString ?? ""
    let weather = await fetchWeather(city: city)
    await onResult(.string(weather))
  }
}
```

For multiple functions, use `registerFunctionCallHandler` to register per-function handlers instead of a single dispatch block:

```swift theme={null}
client.registerFunctionCallHandler(functionName: "get_weather") { data, onResult in
  let city = data.args.asObject["city"]?.asString ?? ""
  let weather = await fetchWeather(city: city)
  await onResult(.string(weather))
}
```

**Android**

Register a per-function handler with `registerFunctionCallHandler`. Invoke `onResult` with the function's return value:

```kotlin theme={null}
client.registerFunctionCallHandler("get_weather") { data, onResult ->
    val city = data.args.jsonObject["city"]?.let {
        (it as? JsonPrimitive)?.content
    } ?: ""
    onResult(Value.Str(fetchWeather(city)))
}
```

The `onLLMFunctionCall` callback on `PipecatEventCallbacks` is also invoked for every function call, but it's a notification only — results can only be returned via a registered handler.

### Other

| Event | Callback | When it fires |
| - | - | - |
| `ServerMessage` | `onServerMessage` | Custom message sent from the bot to the client |
| `Metrics` | `onMetrics` | Pipeline performance metrics from Pipecat |

For custom server\<->client messaging, see [Custom Messaging](https://docs.pipecat.ai/client/guides/custom-messaging.md).

***

## API reference

**React**

> [card] [React Hooks](https://docs.pipecat.ai/api-reference/client/react/hooks.md)
>
> `useRTVIClientEvent` and other React-specific event utilities

> [card] [JavaScript SDK Callbacks](https://docs.pipecat.ai/api-reference/client/js/callbacks.md)
>
> Complete callback signatures, data types, and transport compatibility

**JavaScript**

> [card] [JavaScript SDK Callbacks](https://docs.pipecat.ai/api-reference/client/js/callbacks.md)
>
> Complete callback signatures, data types, and transport compatibility

**React Native**

> [card] [JavaScript SDK Callbacks](https://docs.pipecat.ai/api-reference/client/js/callbacks.md)
>
> Complete callback signatures, data types, and transport compatibility

**iOS**

> [card] [iOS SDK Reference](https://docs.pipecat.ai/api-reference/client/ios/overview.md)
>
> Full `PipecatClientDelegate` protocol and API reference

**Android**

> [card] [Android SDK Reference](https://docs.pipecat.ai/api-reference/client/android/overview.md)
>
> Full `PipecatEventCallbacks` class and API reference


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
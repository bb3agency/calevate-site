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

# Session Lifecycle

> How a Pipecat session starts, runs, and ends — and how to handle each phase.

**React**

You are currently viewing the React version of this page. Use the Dropdown
to the right to customize this page for your client framework.

**JavaScript**

You are currently viewing the JavaScript version of this page. Use the
Dropdown to the right to customize this page for your client framework.

**React Native**

You are currently viewing the React Native version of this page. Use the
Dropdown to the right to customize this page for your client framework.

**iOS**

You are currently viewing the iOS version of this page. Use the Dropdown to
the right to customize this page for your client framework.

**Android**

You are currently viewing the Android version of this page. Use the Dropdown
to the right to customize this page for your client framework.

A session is the span of time from when your client connects to a bot until it disconnects. Understanding the lifecycle helps you build correct connection flows, handle errors gracefully, and clean up reliably.

## Transport states

The client exposes a `state` string that tracks where you are in the lifecycle. States progress in order:

```
idle → authenticating → authenticated → connecting → connected → ready → disconnecting → disconnected
```

| State | What it means |
| - | - |
| `idle` | No connection attempt has started |
| `authenticating` | `startBot()` called; waiting for your server to start the bot |
| `authenticated` | Server responded; bot is starting |
| `connecting` | Transport is establishing the WebRTC/WebSocket connection |
| `connected` | Transport is connected; bot pipeline is initializing |
| `ready` | Bot pipeline is running and ready to receive audio/messages |
| `disconnecting` | Disconnect in progress |
| `disconnected` | Session has ended |

The `ready` state is the one that matters most — it's the gate before which you should not send messages or expect audio. The `connected` state means the transport is up but the bot's pipeline may still be warming up.

## Starting a session

There are three ways to start a session, depending on your architecture.

### Option 1: `startBotAndConnect()` (recommended)

The most common pattern. Calls your server endpoint to start the bot, then connects the transport with the credentials returned by your server.

**React**

```tsx theme={null}
await client.startBotAndConnect({
  endpoint: "/api/start",
  requestData: {
    // Optional data forwarded to your server
    initialPrompt: "You are a helpful assistant.",
  },
});
// Resolves when the bot reaches 'ready' state
```

**JavaScript**

```tsx theme={null}
await client.startBotAndConnect({
  endpoint: "/api/start",
  requestData: {
    // Optional data forwarded to your server
    initialPrompt: "You are a helpful assistant.",
  },
});
// Resolves when the bot reaches 'ready' state
```

**React Native**

```tsx theme={null}
await client.startBotAndConnect({
  endpoint: "/api/start",
  requestData: {
    // Optional data forwarded to your server
    initialPrompt: "You are a helpful assistant.",
  },
});
// Resolves when the bot reaches 'ready' state
```

**iOS**

```swift theme={null}
let startParams = APIRequest.init(
  endpoint: URL(string: "/api/start")!
)
await client?.startBotAndConnect(startBotParams: startParams)
```

**Android**

```kotlin theme={null}
client.startBotAndConnect(
    APIRequest(
        endpoint = "https://your-server.com/api/start",
        requestData = Value.Object(mapOf(
            // Optional data forwarded to your server
            "initialPrompt" to Value.Str("You are a helpful assistant.")
        ))
    )
).withCallback { result ->
    result.errorOrNull?.let { error ->
        Log.e("Bot", "Connection failed: ${error.description}")
    }
}
// Completes when the bot reaches 'ready' state
```

Use this when you control the server and need to create a session before connecting.

### Option 2: `connect()` with direct params

Pass connection parameters directly — useful when you've already obtained them out of band, or with SmallWebRTC where the transport URL is known at build time:

**React**

```tsx theme={null}
await client.connect({ webrtcUrl: "/api/offer" });
```

**JavaScript**

```tsx theme={null}
await client.connect({ webrtcUrl: "/api/offer" });
```

**React Native**

```tsx theme={null}
await client.connect({ webrtcUrl: "/api/offer" });
```

**iOS**

```swift theme={null}
let webrtcRequestParams = APIRequest.init(
  endpoint: URL(string: "/api/offer")!
)
let transportParams = SmallWebRTCTransportConnectionParams.init(
  webrtcRequestParams: webrtcRequestParams
)
await client.connect(transportParams: transportParams)
```

**Android**

With SmallWebRTC, pass the endpoint URL in `SmallWebRTCTransportConnectParams`:

```kotlin theme={null}
val options = PipecatClientOptions(callbacks = callbacks, enableMic = true)
val client = PipecatClientSmallWebRTC(SmallWebRTCTransport(context), options)

client.connect(SmallWebRTCTransportConnectParams(
    webrtcRequestParams = APIRequest(
        endpoint = "https://your-server.com/api/offer",
        requestData = Value.Object()
    )
))
```

### Option 3: `startBot()` + `connect()` separately

Gives you explicit control over each phase — useful if you need to inspect the server response before connecting:

**React**

```tsx theme={null}
const connectionParams = await client.startBot({ endpoint: "/api/start" });
// inspect or modify connectionParams here
await client.connect(connectionParams);
```

**JavaScript**

```tsx theme={null}
const connectionParams = await client.startBot({ endpoint: "/api/start" });
// inspect or modify connectionParams here
await client.connect(connectionParams);
```

**React Native**

```tsx theme={null}
const connectionParams = await client.startBot({ endpoint: "/api/start" });
// inspect or modify connectionParams here
await client.connect(connectionParams);
```

**iOS**

```swift theme={null}
let startParams = APIRequest.init(
  endpoint: URL(string: "/api/start")!
)
let connectionParams = await client.startBot(startBotParams: startParams)
// inspect or modify connectionParams here
await client.connect(connectionParams)
```

**Android**

```kotlin theme={null}
client.startBot(
    APIRequest(endpoint = "https://your-server.com/api/start", requestData = Value.Object())
).withCallback { result ->
    val connectionParams = result.valueOrNull ?: return@withCallback
    // inspect connectionParams here
    client.connect(connectionParams)
}
```

All three methods resolve when the bot signals it is `ready`. Wrap them in `try/catch` to handle startup errors.

## Waiting for ready

`await client.connect(...)` (and `startBotAndConnect`) resolves only once the bot sends its `BotReady` signal, meaning the pipeline is fully initialized. You don't need to poll or listen for a separate event — the promise resolves at the right time.

If you prefer event-driven code, or you call `connect()` without `await`:

**React**

Use `useRTVIClientEvent` so the handler is properly managed by React's lifecycle:

```tsx theme={null}
import { RTVIEvent } from "@pipecat-ai/client-js";
import { useRTVIClientEvent } from "@pipecat-ai/client-react";

function MyComponent() {
  useRTVIClientEvent(
    RTVIEvent.BotReady,
    useCallback((data) => {
      console.log("Bot ready, RTVI version:", data.version);
    }, []),
  );
}
```

**JavaScript**

Listen for the `BotReady` event on the client:

```tsx theme={null}
import { RTVIEvent } from "@pipecat-ai/client-js";

client.on(RTVIEvent.BotReady, (data) => {
  console.log("Bot ready, RTVI version:", data.version);
});
```

**React Native**

Listen for the `BotReady` event using `useEffect` with cleanup:

```tsx theme={null}
import { RTVIEvent } from "@pipecat-ai/client-js";
import { useEffect } from "react";

function MyComponent() {
  useEffect(() => {
    const handler = (data) => {
      console.log("Bot ready, RTVI version:", data.version);
    };
    client.on(RTVIEvent.BotReady, handler);
    return () => client.off(RTVIEvent.BotReady, handler);
  }, []);
}
```

**iOS**

Implement `onBotReady` in your `PipecatClientDelegate`. Delegate callbacks arrive on a background thread — always dispatch UI updates to the main actor:

```swift theme={null}
extension MyModel: PipecatClientDelegate {
  func onBotReady(botReadyData: BotReadyData) {
    Task { @MainActor in
      print("Bot ready")
    }
  }
}
```

**Android**

Override `onBotReady` in your `PipecatEventCallbacks`:

```kotlin theme={null}
val callbacks = object : PipecatEventCallbacks() {
    override fun onBotReady(data: BotReadyData) {
        Log.d("Bot", "Bot ready, RTVI version: ${data.version}")
    }

    override fun onBackendError(message: String) {
        Log.e("Bot", "Backend error: $message")
    }
}
```

## Ending a session

### Client-initiated disconnect

Call `disconnect()` to end the session from the client side. The bot will typically shut down when the client disconnects:

```tsx theme={null}
await client.disconnect();
// Transport state: disconnecting → disconnected
```

**React**

### Bot-initiated disconnect

The bot can end the session on its own — due to a pipeline error, session timeout, or intentional shutdown. By default, the client disconnects automatically when the bot disconnects.

To keep the client connected after the bot disconnects, set `disconnectOnBotDisconnect: false` in the constructor:

```tsx theme={null}
const client = new PipecatClient({
  transport: new DailyTransport(),
  disconnectOnBotDisconnect: false,
});
```

Listen for `BotDisconnected` to update your UI when this happens:

**JavaScript**

### Bot-initiated disconnect

The bot can end the session on its own — due to a pipeline error, session timeout, or intentional shutdown. By default, the client disconnects automatically when the bot disconnects.

To keep the client connected after the bot disconnects, set `disconnectOnBotDisconnect: false` in the constructor:

```tsx theme={null}
const client = new PipecatClient({
  transport: new DailyTransport(),
  disconnectOnBotDisconnect: false,
});
```

Listen for `BotDisconnected` to update your UI when this happens:

**React Native**

### Bot-initiated disconnect

The bot can end the session on its own — due to a pipeline error, session timeout, or intentional shutdown. By default, the client disconnects automatically when the bot disconnects.

To keep the client connected after the bot disconnects, set `disconnectOnBotDisconnect: false` in the constructor:

```tsx theme={null}
const client = new PipecatClient({
  transport: new DailyTransport(),
  disconnectOnBotDisconnect: false,
});
```

Listen for `BotDisconnected` to update your UI when this happens:

**React**

```tsx theme={null}
import { RTVIEvent } from "@pipecat-ai/client-js";
import { useRTVIClientEvent } from "@pipecat-ai/client-react";

function MyComponent() {
  useRTVIClientEvent(
    RTVIEvent.BotDisconnected,
    useCallback(() => {
      // Update UI to show the session has ended
    }, []),
  );
}
```

**JavaScript**

```tsx theme={null}
client.on(RTVIEvent.BotDisconnected, () => {
  // Update UI to show the session has ended
});
```

**React Native**

```tsx theme={null}
useEffect(() => {
  const handler = () => {
    // Update UI to show the session has ended
  };
  client.on(RTVIEvent.BotDisconnected, handler);
  return () => client.off(RTVIEvent.BotDisconnected, handler);
}, []);
```

**iOS**

```swift theme={null}
func onBotDisconnected(participant: Participant) {
  Task { @MainActor in
    // Update UI to show the session has ended
  }
}
```

After a bot disconnect, call `release()` on the client before creating a new one for the next session.

**Android**

Override `onBotDisconnected` in your `PipecatEventCallbacks`. Call `release()` in `onDisconnected` to free resources:

```kotlin theme={null}
val callbacks = object : PipecatEventCallbacks() {
    override fun onBotDisconnected(participant: Participant) {
        // Update UI to show the session has ended
    }

    override fun onDisconnected() {
        client?.release()
        client = null
    }

    override fun onBackendError(message: String) {
        Log.e("Bot", "Backend error: $message")
    }
}
```

After a bot disconnect, you can call `connect()` again to start a new session.

## Error handling

Two distinct error signals:

**Startup errors** — thrown by `connect()` / `startBotAndConnect()` if the server can't be reached, credentials are invalid, or the transport can't establish a connection:

```tsx theme={null}
try {
  await client.startBotAndConnect({ endpoint: "/api/start" });
} catch (error) {
  // Connection failed — update UI accordingly
  console.error("Failed to start session:", error);
}
```

**Runtime errors** — sent by the bot during an active session. The error includes a `fatal` boolean: if `true`, the bot has already disconnected and the client will clean up automatically:

**React**

```tsx theme={null}
import { RTVIEvent } from "@pipecat-ai/client-js";
import { useRTVIClientEvent } from "@pipecat-ai/client-react";

function MyComponent() {
  useRTVIClientEvent(
    RTVIEvent.Error,
    useCallback((message) => {
      const { error: text, fatal } = message.data;
      console.error("Bot error:", text);
      if (fatal) {
        // Session is over — show reconnect UI
      }
    }, []),
  );
}
```

**JavaScript**

```tsx theme={null}
client.on(RTVIEvent.Error, (message) => {
  const { error: text, fatal } = message.data;
  console.error("Bot error:", text);
  if (fatal) {
    // Session is over — show reconnect UI
  }
});
```

**React Native**

```tsx theme={null}
useEffect(() => {
  const handler = (message: RTVIMessage) => {
    const { error: text, fatal } = message.data;
    console.error("Bot error:", text);
    if (fatal) {
      // Session is over — show reconnect UI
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
    print("Bot error: \(message.data ?? "Unknown")")
    // Session may be over — show reconnect UI
  }
}
```

**Android**

Override `onBackendError` in your `PipecatEventCallbacks`. For startup errors, handle the `Future` result:

```kotlin theme={null}
val callbacks = object : PipecatEventCallbacks() {
    override fun onBackendError(message: String) {
        Log.e("Bot", "Backend error: $message")
        // Update UI to show the error
    }
}

// Startup errors surface via the Future callback:
client.startBotAndConnect(APIRequest(endpoint = "https://your-server.com/api/start", requestData = Value.Object()))
    .withCallback { result ->
        result.errorOrNull?.let { error ->
            Log.e("Bot", "Connection failed: ${error.description}")
        }
    }
```

## Reconnecting

The client does not automatically reconnect. After a disconnect (whether client-initiated, bot-initiated, or due to a fatal error), you need to call `startBotAndConnect()` or `connect()` again to start a new session. The same `PipecatClient` instance can be reused.

```tsx theme={null}
async function reconnect() {
  await client.startBotAndConnect({ endpoint: "/api/start" });
}
```

## Tracking state

**React**

The `usePipecatClientTransportState` hook gives you the current state as a reactive value:

```tsx theme={null}
import { usePipecatClientTransportState } from "@pipecat-ai/client-react";

function StatusBar() {
  const transportState = usePipecatClientTransportState();

  const isReady = transportState === "ready";
  const isConnecting = ["authenticating", "connecting", "connected"].includes(
    transportState,
  );

  return (
    <span>
      {isReady ? "Connected" : isConnecting ? "Connecting…" : "Disconnected"}
    </span>
  );
}
```

**JavaScript**

Listen for `TransportStateChanged` to react to state changes:

```tsx theme={null}
import { RTVIEvent } from "@pipecat-ai/client-js";

client.on(RTVIEvent.TransportStateChanged, (state) => {
  console.log("State:", state);
  if (state === "ready") {
    // Session is active
  }
});
```

You can also read the current state synchronously at any time:

```tsx theme={null}
const state = client.state;
```

**React Native**

Track state with `useState` and `useEffect`:

```tsx theme={null}
import { RTVIEvent } from "@pipecat-ai/client-js";
import { useState, useEffect } from "react";
import { Text } from "react-native";

function StatusBar() {
  const [transportState, setTransportState] = useState(client.state);

  useEffect(() => {
    const handler = (state) => setTransportState(state);
    client.on(RTVIEvent.TransportStateChanged, handler);
    return () => client.off(RTVIEvent.TransportStateChanged, handler);
  }, []);

  const isReady = transportState === "ready";
  const isConnecting = ["authenticating", "connecting", "connected"].includes(
    transportState,
  );

  return (
    <Text>
      {isReady ? "Connected" : isConnecting ? "Connecting…" : "Disconnected"}
    </Text>
  );
}
```

You can also read the current state synchronously at any time:

```tsx theme={null}
const state = client.state;
```

**iOS**

Use `onTransportStateChanged` to drive your SwiftUI state:

```swift theme={null}
class MyModel: ObservableObject {
  @Published var transportState: TransportState = .disconnected

  // ...
}

extension MyModel: PipecatClientDelegate {
  func onTransportStateChanged(state: TransportState) {
    Task { @MainActor in
      self.transportState = state
    }
  }
}
```

Then in your view:

```swift theme={null}
var isReady: Bool { model.transportState == .ready }
var isConnecting: Bool { [.authenticating, .connecting, .connected].contains(model.transportState) }
```

**Android**

Hold state in a `mutableStateOf` that Compose can observe:

```kotlin theme={null}
import androidx.compose.runtime.mutableStateOf
import ai.pipecat.client.types.TransportState

class VoiceClientManager {
    val transportState = mutableStateOf<TransportState?>(null)

    private val callbacks = object : PipecatEventCallbacks() {
        override fun onTransportStateChanged(state: TransportState) {
            this@VoiceClientManager.transportState.value = state
        }

        override fun onBackendError(message: String) {
            Log.e("Bot", "Backend error: $message")
        }
    }
}
```

Read it in your Composable:

```kotlin theme={null}
@Composable
fun StatusBar(manager: VoiceClientManager) {
    val state = manager.transportState.value
    val stateStr = state?.toString()?.lowercase() ?: "disconnected"
    val isReady = stateStr == "ready"
    val isConnecting = state != null && !isReady

    Text(if (isReady) "Connected" else if (isConnecting) "Connecting…" else "Disconnected")
}
```

## Lifecycle summary

```
client.startBotAndConnect()
  │
  ├─ authenticating  ← hitting your /api/start endpoint
  ├─ authenticated   ← server responded, bot is starting
  ├─ connecting      ← transport handshake
  ├─ connected       ← transport up, pipeline initializing
  └─ ready           ← bot pipeline running ✓
       │
       │  (session active — audio flows, messages work)
       │
  client.disconnect() or bot disconnect
       │
  ├─ disconnecting
  └─ disconnected
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
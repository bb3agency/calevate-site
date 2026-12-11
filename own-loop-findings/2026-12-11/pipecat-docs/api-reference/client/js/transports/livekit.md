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

# LiveKit Transport

> LiveKitTransport for the Pipecat JavaScript SDK: WebRTC audio and video on LiveKit's infrastructure, wrapping a LiveKit client.

The LiveKitTransport class provides a WebRTC transport layer using [LiveKit's](https://livekit.io) infrastructure. It wraps a LiveKit client to handle audio/video device management, WebRTC connections, and real-time communication between clients and bots. For complete documentation on LiveKit's API, see the [LiveKit Client SDK Reference](https://docs.livekit.io/client-sdk-js/).

This transport is designed for production use cases, leveraging LiveKit's infrastructure for low-latency, high-quality audio and video streaming. It expects your Pipecat server to include the corresponding [`LiveKitTransport` server-side](https://docs.pipecat.ai/api-reference/server/services/transport/livekit) implementation.

## Installation

```bash theme={null}
npm install @pipecat-ai/client-js @pipecat-ai/livekit-transport
```

## Usage

### Basic Setup

```javascript theme={null}
import { PipecatClient } from "@pipecat-ai/client-js";
import { LiveKitTransport } from "@pipecat-ai/livekit-transport";

const pcClient = new PipecatClient({
  transport: new LiveKitTransport({
    // LiveKitTransport constructor options (RoomOptions)
  }),
  enableCam: false, // Default camera off
  enableMic: true, // Default microphone on
  callbacks: {
    // Event handlers
  },
  // ...
});

await pcClient.connect({
  url: "wss://your-livekit-server.com",
  token: "your-livekit-token",
});
```

## API Reference

### Constructor Options

```typescript theme={null}
type LiveKitTransportConstructorOptions = RoomOptions;
```

`LiveKitTransportConstructorOptions` is the `RoomOptions` type from the `livekit-client` library. These options are passed directly through to the LiveKit `Room` constructor. See the [LiveKit RoomOptions documentation](https://docs.livekit.io/client-sdk-js/interfaces/RoomOptions.html) for a complete list of options.

### TransportConnectionParams

On `connect()`, the `LiveKitTransport` requires a `url` and `token` to connect to a LiveKit room. This can be provided directly to the `PipecatClient`'s `connect()` method or via a starting endpoint passed to the `PipecatClient`'s `startBotAndConnect()` method. If using an endpoint, your endpoint should return a JSON object with `url`, `token`, and optional `roomConnectionOptions`. See the [client connect()](https://docs.pipecat.ai/api-reference/client/js/client-methods.md#connect) documentation for more information.

**url** `string` *required*

The WebSocket URL of your LiveKit server (e.g.,
`wss://your-server.livekit.cloud`).

**token** `string` *required*

Authentication token for the LiveKit room. Generate this on your server using
LiveKit's access token API.

**roomConnectionOptions** `RoomConnectOptions`

Optional LiveKit room connection options. See the [LiveKit RoomConnectOptions
documentation](https://docs.livekit.io/client-sdk-js/interfaces/RoomConnectOptions.html)
for available options.

```typescript client theme={null}
pcClient.connect({
  url: 'wss://your-server.livekit.cloud',
  token: 'your-livekit-token'
});
// OR...
pcClient.startBotAndConnect({
  endpoint: '/api/start', // Your server endpoint to start the bot
});
```

```python server theme={null}
import os
import subprocess

@app.post("/api/start")
async def start(request: Request) -> Dict[Any, Any]:
    print("Creating room and token for RTVI connection")
    room_url, token = await create_livekit_room_and_token()

    # Start the bot process
    print("Starting bot subprocess")
    try:
        subprocess.Popen(
            [f"python3 -m bot.py -u {room_url} -t {token}"],
            shell=True,
            bufsize=1,
            cwd=os.path.dirname(os.path.abspath(__file__)),
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to start subprocess: {e}")

    # Return the LiveKit connection params
    return {"url": room_url, "token": token}
```

## Media Support

`LiveKitTransport` carries the microphone, camera, screen share, bot audio, and bot video. `screenShare` is `true` only where the browser provides `getDisplayMedia`, which most mobile browsers, including iOS Safari, don't. See [`mediaSupport`](https://docs.pipecat.ai/api-reference/client/js/client-methods#mediasupport).

## Events

The transport implements the various [`PipecatClient` event handlers](https://docs.pipecat.ai/api-reference/client/js/callbacks). It does not expose the underlying LiveKit `Room`, so LiveKit-specific [room events](https://docs.livekit.io/client-sdk-js/enums/RoomEvent.html) are not available through it.

## More Information

> [card] [LiveKit Docs](https://docs.livekit.io)
>
> Official LiveKit Documentation

> [card] [Source](https://github.com/pipecat-ai/pipecat-client-web-transports/tree/main/transports/livekit-transport)
>
> `LiveKitTransport`

> [card] [Package](https://www.npmjs.com/package/@pipecat-ai/livekit-transport)
>
> `@pipecat-ai/livekit-transport`

> [card] [Choosing a Transport](https://docs.pipecat.ai/client/concepts/choosing-a-transport.md)
>
> Transport Selection Guide


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
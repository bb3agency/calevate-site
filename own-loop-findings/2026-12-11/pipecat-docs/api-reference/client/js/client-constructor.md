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

# PipecatClient Constructor

> Construct a PipecatClient from @pipecat-ai/client-js: transport selection, callbacks, and configuration options.

```javascript theme={null}
import { PipecatClient } from "@pipecat-ai/client-js";
```

`PipecatClient` is the primary component for building the client-side portion of a client-bot interaction. It is designed to work with various transport layers, such as WebRTC, WebSockets, or HTTP, allowing you to pick and choose the communication layer that best suits your application while maintaining a consistent API.

> [!NOTE]
>
> When initializing the `PipecatClient`, you must provide a transport instance
> to the constructor for your chosen protocol or provider. See
> [Transport](https://docs.pipecat.ai/api-reference/client/js/transports/transport.md) for more information. For the purpose of
> this guide, we'll demonstrate using the [Daily WebRTC
> transport](https://docs.pipecat.ai/api-reference/client/js/transports/daily.md).

## Example

```typescript theme={null}
import { RTVIEvent, RTVIMessage, PipecatClient } from "@pipecat-ai/client-js";
import { DailyTransport } from "@pipecat-ai/daily-transport";

const pcClient = new PipecatClient({
  transport: new DailyTransport(),
  enableMic: true,
  enableCam: false,
  enableScreenShare: false,
  callbacks: {
    onConnected: () => {
      console.log("[CALLBACK] User connected");
    },
    onDisconnected: () => {
      console.log("[CALLBACK] User disconnected");
    },
    onTransportStateChanged: (state: string) => {
      console.log("[CALLBACK] State change:", state);
    },
    onBotConnected: () => {
      console.log("[CALLBACK] Bot connected");
    },
    onBotDisconnected: () => {
      console.log("[CALLBACK] Bot disconnected");
    },
    onBotReady: () => {
      console.log("[CALLBACK] Bot ready to chat!");
    },
  },
});
```

***

## API Reference

### transport

**transport** `Transport` *required*

An instance of the `Transport` type you will use to connect to your bot service (`PipecatClient.connect()`). Transports implement the underlying device management, connectivity, media transmission, and state logic that manage the lifecycle of your session.

> [!NOTE]
>
> As a best practice, we recommend you construct the transport inline in the
> client constructor, as opposed to holding a reference to it. Access to the
> transport is typically unnecessary. For advanced use cases that do require
> access to the transport, we recommend doing so via the
> `PipecatClient.transport` property, which provides some additional safeguards.

```typescript theme={null}
import { PipecatClient } from "@pipecat-ai/client-js";
import { DailyTransport } from "@pipecat-ai/daily-transport";

const pcClient = new PipecatClient({
  transport: new DailyTransport(),
});
```

### callbacks

**callbacks** `RTVIEventCallbacks`

Map of callback functions. See [callbacks](https://docs.pipecat.ai/api-reference/client/js/callbacks.md).

### Media Initialization

**enableMic** `boolean` (default: true)

Enable user's local microphone device.

**enableCam** `boolean` (default: false)

Enable user's local webcam device. Note: Not all transports support video.
Setting this value in that case will have no effect.

**enableScreenShare** `boolean` (default: false)

Enable user's local screen share. Note: Not all transports support screen
sharing. Setting this value in that case will have no effect.

### Session Behavior

**disconnectOnBotDisconnect** `boolean` (default: true)

When `true` (default), the client will automatically disconnect when the bot
disconnects. Set to `false` to keep the client transport connected after the
bot leaves, for example to handle reconnection or show a waiting state without
tearing down the transport. Requires client-js 1.7.0 or later.

### File Uploads

**fileUploadEndpoint** `string | URL`

The endpoint to POST a file to when it is too large to send inline with
[`sendFile()`](https://docs.pipecat.ai/api-reference/client/js/client-methods#sendfile). A
`fileUploadUrl` returned by the `startBot()` response takes precedence over
this option. A relative URL is resolved against the `startBot()` endpoint.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
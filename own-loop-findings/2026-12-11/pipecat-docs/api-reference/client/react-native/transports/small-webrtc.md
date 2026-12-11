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

# Small WebRTC Transport

> SmallWebRTCTransport for the React Native SDK: peer-to-peer WebRTC to a Pipecat bot with no third-party WebRTC provider.

`SmallWebRTCTransport` enables peer-to-peer WebRTC connections between clients and your Pipecat application. It implements bidirectional audio and video streaming using WebRTC for real-time communication.

This transport is intended for lightweight implementations, particularly for local development and testing. It expects your Pipecat server to include the corresponding [`SmallWebRTCTransport` server-side](https://docs.pipecat.ai/api-reference/server/services/transport/small-webrtc) implementation.

## Usage

### Basic Setup

```javascript theme={null}
import { PipecatClient } from "@pipecat-ai/client-js";
import {
  RNSmallWebRTCTransport,
  SmallWebRTCTransportConstructorOptions,
} from '@pipecat-ai/react-native-small-webrtc-transport';
import { DailyMediaManager } from '@pipecat-ai/react-native-daily-media-manager/src';

const options: SmallWebRTCTransportConstructorOptions = {
  mediaManager: new DailyMediaManager()
};
const pcClient = new PipecatClient({
  transport: new RNSmallWebRTCTransport(options),
  enableCam: false, // Default camera off
  enableMic: true, // Default microphone on
  callbacks: {
    // Event handlers
  },
});

const connectParams: APIRequest = {
  endpoint: baseUrl + '/start'
};
await client?.startBotAndConnect(connectParams);
```

## API Reference

> [!NOTE]
>
> The Pipecat React Native SDK leverages the Pipecat JavaScript SDK for seamless integration with React Native applications.
> For detailed information, please reference to the [Javascript SDK docs](https://docs.pipecat.ai/api-reference/client/js/transports/small-webrtc.md).
>
> **Just ensure you use the appropriate transport layer for React Native.**

## More Information

> [card] [Video Transform Demo](https://github.com/pipecat-ai/pipecat-examples/tree/main/p2p-webrtc/video-transform)
>
> Real-time video transformation example

> [card] [Package](https://www.npmjs.com/package/@pipecat-ai/react-native-small-webrtc-transport)
>
> `@pipecat-ai/small-webrtc-transport`


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
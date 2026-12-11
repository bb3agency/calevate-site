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

# JavaScript SDK Overview

> The Pipecat JavaScript client SDK: device and media stream management, bot connectivity, and events for web voice AI apps.

The Pipecat JavaScript SDK provides a lightweight client implementation that handles:

* Device and media stream management
* Connecting to Pipecat bots
* Messaging with Pipecat bots and handling responses using the RTVI standard
* Managing session state and errors

## Installation

Install the SDK and a transport implementation (e.g. Daily for WebRTC):

```bash theme={null}
npm install @pipecat-ai/client-js
npm install @pipecat-ai/[daily-transport, small-webrtc-transport, etc.]
```

## Example

Here's a simple example using Daily as the transport layer:

```javascript theme={null}
import { PipecatClient } from "@pipecat-ai/client-js";
import { DailyTransport } from "@pipecat-ai/daily-transport";

// Handle incoming audio from the bot
function handleBotAudio(track, participant) {
  if (participant?.local || track.kind !== "audio") return;

  const audioElement = document.createElement("audio");
  audioElement.srcObject = new MediaStream([track]);
  document.body.appendChild(audioElement);
  audioElement.play();
}

// Create and configure the client
const pcClient = new PipecatClient({
  transport: new DailyTransport(),
  enableMic: true,
  callbacks: {
    onTrackStarted: handleBotAudio,
  },
});

// Connect to your bot
pcClient.connect({
  url: "https://your-daily-room-url",
  token: "your-daily-token",
});
```

## Explore the SDK

> [card] [Client Constructor](https://docs.pipecat.ai/api-reference/client/js/client-constructor.md)
>
> Configure your client instance with transport and callbacks

> [card] [Client Methods](https://docs.pipecat.ai/api-reference/client/js/client-methods.md)
>
> Core methods for interacting with your bot

> [card] [Callbacks & Events](https://docs.pipecat.ai/api-reference/client/js/callbacks.md)
>
> Handle bot events, messages, and state changes

> [card] [Transport Packages](https://docs.pipecat.ai/api-reference/client/js/transports/transport.md)
>
> Daily, SmallWebRTC, WebSocket, and other transports

The Pipecat JavaScript SDK implements the [RTVI standard](https://docs.pipecat.ai/api-reference/standards/rtvi-standard) for real-time AI inference, ensuring compatibility with any RTVI-compatible server and transport layer.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
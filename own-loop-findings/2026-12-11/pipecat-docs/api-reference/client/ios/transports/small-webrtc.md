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

> SmallWebRTCTransport for the iOS SDK: peer-to-peer WebRTC between Swift clients and a Pipecat bot, no third-party provider.

`SmallWebRTCTransport` enables peer-to-peer WebRTC connections between clients and your Pipecat application. It implements bidirectional audio and video streaming using WebRTC for real-time communication.

This transport is intended for lightweight implementations. It expects your Pipecat server to include the corresponding [`SmallWebRTCTransport` server-side](https://docs.pipecat.ai/api-reference/server/services/transport/small-webrtc) implementation.

## Installation

Add the `SmallWebRTCTransport` package to your project:

```swift theme={null}
.package(url: "https://github.com/pipecat-ai/pipecat-client-ios-small-webrtc.git", from: "0.0.1")

// Add to your target dependencies
.target(name: "YourApp", dependencies: [
    .product(name: "PipecatClientIOSSmallWebrtc", package: "pipecat-client-ios-small-webrtc")
])
```

## Usage

Create a client using the `SmallWebRTCTransport`:

```swift theme={null}
import PipecatClientIOS
import PipecatClientIOSSmallWebrtc

let rtviClientOptions = RTVIClientOptions.init(
    enableMic: currentSettings.enableMic,
    enableCam: currentSettings.enableCam,
    params: RTVIClientParams(
        config: [
            .init(
                service: SmallWebRTCTransport.SERVICE_NAME,
                options: [
                    .init(name: "server_url", value: .string($PIPECAT_SERVER_URL))
                ]
            )
        ]
    )
)
self.rtviClientIOS = RTVIClient.init(
    transport: SmallWebRTCTransport.init(options: rtviClientOptions),
    options: rtviClientOptions
)
self.rtviClientIOS?.start() { result in
    switch result {
    case .failure(let error):
        // handle error
    case .success(_):
        // handle success
    }
}
```

## API Reference

> [card] [Demo](https://github.com/pipecat-ai/pipecat-examples/tree/main/p2p-webrtc/video-transform/client/ios)
>
> Video transform Demo

> [card] [Source](https://github.com/pipecat-ai/pipecat-client-ios-small-webrtc/)
>
> Small WebRTC transport

> [card] [SmallWebRTCTransport Reference](https://docs-ios.pipecat.ai/PipecatClientIOSSmallWebrtc/documentation/pipecatclientiossmallwebrtc)
>
> Complete API documentation for the Small WebRTC transport implementation


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
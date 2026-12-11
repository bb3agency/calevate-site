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

# Android SDK Overview

> The Pipecat Android SDK: a Kotlin client library for building voice and multimodal AI applications on Android.

The Pipecat Android SDK provides a Kotlin implementation for building voice and multimodal AI applications on Android. It handles:

* Real-time audio and video streaming
* Bot communication and state management
* Media device handling
* Event handling

## Installation

Add the dependency for your chosen transport to your `app/build.gradle.kts` file. For example, to use the Daily transport:

```kotlin theme={null}
dependencies {
    implementation("ai.pipecat:daily-transport:1.2.0")
}
```

## Example

Here's a simple example using Daily as the transport layer.

```kotlin theme={null}
val callbacks = object : PipecatEventCallbacks() {

    override fun onBackendError(message: String) {
        Log.e(TAG, "Error from backend: $message")
    }

    // ...
}

val options = PipecatClientOptions(callbacks = callbacks)

val client = PipecatClientDaily(DailyTransport(context), options)

val startBotParams = APIRequest(
    endpoint = "https://your-server.com/start",
    requestData = Value.Object(
        "transport" to Value.Str("daily"),
        "createDailyRoom" to Value.Bool(true),
    )
)

// Kotlin coroutines:
client.startBotAndConnect(startBotParams).await()

// Or, callbacks:
client.startBotAndConnect(startBotParams).withCallback {
    // ...
}
```

## Documentation

> [card] [API Reference](https://docs.pipecat.ai/api-reference/client/android/api-reference.md)
>
> SDK API documentation

> [card] [Transport Packages](https://docs.pipecat.ai/api-reference/client/android/transports/daily.md)
>
> Daily, Gemini, OpenAI WebRTC, and SmallWebRTC transports


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
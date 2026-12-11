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

# Pipecat Client SDKs

> The Pipecat client SDK family connects users to your agents from web and mobile apps, handling the real-time media layer.

Pipecat Clients are a family of SDKs that connect users to your Pipecat agents through web and mobile applications. They handle real-time audio/video transport, session management, and provide messaging and events for building responsive voice AI interfaces.

## Supported Platforms

> [card] [JavaScript](https://docs.pipecat.ai/api-reference/client/js/overview.md)
>
> Web applications with vanilla JavaScript

> [card] [React](https://docs.pipecat.ai/api-reference/client/react/overview.md)
>
> React applications with hooks and components

> [card] [React Native](https://docs.pipecat.ai/api-reference/client/react-native/overview.md)
>
> Cross-platform mobile apps

> [card] [iOS (Swift)](https://docs.pipecat.ai/api-reference/client/ios/overview.md)
>
> Native iOS applications

> [card] [Android (Kotlin)](https://docs.pipecat.ai/api-reference/client/android/overview.md)
>
> Native Android applications

> [card] [C++](https://docs.pipecat.ai/api-reference/client/cpp/overview.md)
>
> High-performance native applications

## What the SDKs Provide

All Pipecat Client SDKs include:

* **Transport management** — WebRTC and WebSocket connections to your Pipecat pipeline
* **Media handling** — Microphone, camera, and speaker device management
* **Session lifecycle** — Connect, disconnect, reconnect, and error handling
* **Messaging** — Send custom messages to your bot and receive responses
* **Events** — Callbacks for bot state changes, transcriptions, and more

## Next Steps

> [card] [Get Started](https://docs.pipecat.ai/client/introduction.md)
>
> Introduction to client-side development with Pipecat.

> [card] [Pipecat UI](https://docs.pipecat.ai/client/pipecat-ui.md)
>
> Customizable React components for voice AI interfaces, installed as source.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
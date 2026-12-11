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

# Introduction to Pipecat Clients

> Build real-time voice and multimodal apps with Pipecat client SDKs: microphone, playback, and transport handling built in.

Pipecat's client SDKs connect your users to Pipecat agents running on the server. They handle the real-time media layer — microphone and camera access, audio playback, transport connections, and the event stream from your bot — so you can focus on building your application.

> [card] [Quickstart](https://docs.pipecat.ai/client/get-started/quickstart.md)
>
> Build and run your first Pipecat voice application

## Available SDKs

> [card] [JavaScript](https://docs.pipecat.ai/api-reference/client/js/overview.md)
>
> Core SDK for web applications

> [card] [React](https://docs.pipecat.ai/api-reference/client/react/overview.md)
>
> Hooks and components for React apps

> [card] [React Native](https://docs.pipecat.ai/api-reference/client/react-native/overview.md)
>
> iOS and Android via React Native

> [card] [iOS](https://docs.pipecat.ai/api-reference/client/ios/overview.md)
>
> Native Swift SDK for iOS

> [card] [Android](https://docs.pipecat.ai/api-reference/client/android/overview.md)
>
> Native Kotlin SDK for Android

> [card] [C++](https://docs.pipecat.ai/api-reference/client/cpp/overview.md)
>
> Native SDK for desktop and embedded

## How It Fits Together

Pipecat's architecture is split between server and client. The server runs your AI pipeline — speech recognition, LLM, text-to-speech — and the client connects your user to it over a real-time transport.

![](https://mintcdn.com/daily/v9a5HDZcmVbZAs6t/images/client-server-architecture.png?fit=max\&auto=format\&n=v9a5HDZcmVbZAs6t\&q=85\&s=c185f004136179447acc598ddf6c0091)

The client SDKs implement the [RTVI standard](https://docs.pipecat.ai/api-reference/standards/rtvi-standard) — an open protocol for real-time AI inference — which means they work with any RTVI-compatible server, not just Pipecat.

## What the SDKs Handle

* **Transport management** — establishing, maintaining, and tearing down connections
* **Media capture** — microphone and camera device access and streaming
* **Audio playback** — rendering bot audio output
* **Session state** — tracking connection state and bot readiness
* **Event stream** — callbacks and events for transcriptions, bot speaking, errors, and more
* **Messaging** — sending custom messages to your bot and handling responses

## Ready to Build?

> [card] [Quickstart](https://docs.pipecat.ai/client/get-started/quickstart.md)
>
> Get a voice conversation running in minutes

> [card] [Core Concepts](https://docs.pipecat.ai/client/concepts/choosing-a-transport.md)
>
> Understand transports, sessions, events, and media

> [card] [API Reference](https://docs.pipecat.ai/api-reference/client/js/overview.md)
>
> Full reference for all SDK methods, hooks, and callbacks

> [card] [Examples](https://github.com/pipecat-ai/pipecat-examples)
>
> Complete example applications across all platforms


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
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

# API Reference

> Reference documentation for every part of Pipecat: the Python server framework, client SDKs, Pipecat Flows, Pipecat Cloud, the CLI, etc.

## Standards

> [card] [Real-time Context Standard](https://docs.pipecat.ai/api-reference/standards/real-time-context-standard.md)
>
> The open standard for context passed between real-time models, such as how
> the user sounded and how the agent should speak.

> [card] [RTVI Standard](https://docs.pipecat.ai/api-reference/standards/rtvi-standard)
>
> The open protocol for messages between clients and servers.

## Pipecat Server

> [card] [Pipecat Server](https://docs.pipecat.ai/api-reference/server/introduction.md)
>
> The core Python framework: composable real-time pipelines that move audio,
> video, and data frames between transports, AI services, and your code.
>
> [View docs](https://docs.pipecat.ai/api-reference/server/introduction.md) · [GitHub ↗](https://github.com/pipecat-ai/pipecat)

## Client SDKs

> [card] [JavaScript](https://docs.pipecat.ai/api-reference/client/js/overview.md)
>
> `@pipecat-ai/client-js` for web applications.
>
> [View docs](https://docs.pipecat.ai/api-reference/client/js/overview.md) · [GitHub ↗](https://github.com/pipecat-ai/pipecat-client-web)

> [card] [React](https://docs.pipecat.ai/api-reference/client/react/overview.md)
>
> Components and hooks wrapping the JavaScript SDK.
>
> [View docs](https://docs.pipecat.ai/api-reference/client/react/overview.md) · [GitHub ↗](https://github.com/pipecat-ai/pipecat-client-web)

> [card] [React Native](https://docs.pipecat.ai/api-reference/client/react-native/overview.md)
>
> The JavaScript SDK with native mobile transports.
>
> [View docs](https://docs.pipecat.ai/api-reference/client/react-native/overview.md) · [GitHub ↗](https://github.com/pipecat-ai/pipecat-client-react-native-transports)

> [card] [iOS](https://docs.pipecat.ai/api-reference/client/ios/overview.md)
>
> Swift client library for iOS applications.
>
> [View docs](https://docs.pipecat.ai/api-reference/client/ios/overview.md) · [GitHub ↗](https://github.com/pipecat-ai/pipecat-client-ios)

> [card] [Android](https://docs.pipecat.ai/api-reference/client/android/overview.md)
>
> Kotlin client library for Android applications.
>
> [View docs](https://docs.pipecat.ai/api-reference/client/android/overview.md) · [GitHub ↗](https://github.com/pipecat-ai/pipecat-client-android)

> [card] [C++](https://docs.pipecat.ai/api-reference/client/cpp/overview.md)
>
> Native client library for Linux, macOS, and Windows.
>
> [View docs](https://docs.pipecat.ai/api-reference/client/cpp/overview.md) · [GitHub ↗](https://github.com/pipecat-ai/pipecat-client-cxx)

## Pipecat Flows

> [card] [Pipecat Flows](https://docs.pipecat.ai/api-reference/pipecat-flows/overview.md)
>
> FlowManager, node configuration, and types for structured conversations.
>
> [View docs](https://docs.pipecat.ai/api-reference/pipecat-flows/overview.md) · [GitHub ↗](https://github.com/pipecat-ai/pipecat-flows)

## Pipecat Cloud

> [card] [REST API](https://docs.pipecat.ai/api-reference/pipecat-cloud/rest-reference/overview.md)
>
> Agents, sessions, secrets, and builds.
>
> [View docs](https://docs.pipecat.ai/api-reference/pipecat-cloud/rest-reference/overview.md)

> [card] [Python SDK](https://docs.pipecat.ai/api-reference/pipecat-cloud/sdk-reference/overview.md)
>
> Programmatic deployment and session management.
>
> [View docs](https://docs.pipecat.ai/api-reference/pipecat-cloud/sdk-reference/overview.md)

## Pipecat CLI

> [card] [Pipecat CLI](https://docs.pipecat.ai/api-reference/cli/overview.md)
>
> `pipecat init`, `pipecat eval`, and the `pipecat cloud` commands.
>
> [View docs](https://docs.pipecat.ai/api-reference/cli/overview.md) · [GitHub ↗](https://github.com/pipecat-ai/pipecat-cli)

## Pipecat Context Hub

> [card] [Context Hub](https://docs.pipecat.ai/api-reference/context-hub/overview.md)
>
> A local index of docs, examples, and API source for AI coding tools.
>
> [View docs](https://docs.pipecat.ai/api-reference/context-hub/overview.md) · [GitHub ↗](https://github.com/pipecat-ai/pipecat-context-hub)


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
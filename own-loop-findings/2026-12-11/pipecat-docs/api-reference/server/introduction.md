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

# Pipecat Server API Overview

> API reference for the Pipecat Python framework: pipelines, services, transports, utilities, and the server runtime.

This is the API reference for the server-side Pipecat Python framework. It covers the services, utilities, pipeline components, and frame types you use to build voice and multimodal AI agents.

## What's in This Reference

* **Services**: Integrations for STT, LLM, TTS, speech-to-speech, image generation, video, transports, and more. Over 100 providers supported.
* **Utilities**: Frame processors, audio filters, observers, turn detection, context summarization, MCP, and other helpers.
* **Pipeline**: Configuration, asyncio task management, idle detection, and parallel pipelines.
* **Frames**: Data frames, control frames, system frames, and LLM frames that flow through the pipeline.
* **Events**: Frame processor and service events for hooking into the pipeline lifecycle.

## Explore

> [card] [Supported Services](https://docs.pipecat.ai/api-reference/server/services/supported-services.md)
>
> Browse the full list of AI service integrations and their install commands

> [card] [Frames](https://docs.pipecat.ai/api-reference/server/frames/overview.md)
>
> Understand the data, control, system, and LLM frames that flow through
> pipelines

> [card] [Events](https://docs.pipecat.ai/api-reference/server/events/overview.md)
>
> Hook into pipeline lifecycle with frame processor and service events

> [card] [Full Reference Docs](https://reference-server.pipecat.ai/)
>
> Auto-generated API reference with every class, method, and parameter


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
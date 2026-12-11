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

# Introduction to Pipecat

> Start here with the Pipecat framework: what it is, how pipelines orchestrate AI services, and where to go next.

Pipecat is an open source Python framework for building voice and multimodal AI agents. It orchestrates AI services, network transports, and audio processing to enable ultra-low latency conversations that feel natural and responsive. The framework is free to use under the BSD-2 license, and you choose your own stack: any speech-to-text, LLM, and text-to-speech provider, hosted on your own infrastructure or [Pipecat Cloud](https://www.daily.co/pricing/pipecat-cloud) — you pay only for the providers you choose.

> [card] [Quickstart](https://docs.pipecat.ai/pipecat/get-started/quickstart.md)
>
> Want to dive right in? Build and run your first Pipecat application

## What You Can Build

> [card] [Voice Assistants](https://github.com/pipecat-ai/pipecat-examples/tree/main/simple-chatbot)
>
> Natural, real-time conversations with AI using speech recognition and
> synthesis

> [card] [Phone Agents](https://github.com/pipecat-ai/pipecat-examples/tree/main/twilio-chatbot)
>
> Connect to your agent via phone for support, intake, and customer service
> interactions

> [card] [Multimodal Apps](https://github.com/pipecat-ai/pipecat/blob/main/examples/vision/vision-openai.py)
>
> Applications that combine voice, video, images, and text for rich interactions

> [card] [Creative Experiences](https://github.com/pipecat-ai/pipecat-examples/tree/main/storytelling-chatbot)
>
> Storytelling experiences and social companions that engage users

> [card] [Interactive Games](https://github.com/pipecat-ai/pipecat-examples/tree/main/word-wrangler-gemini-live)
>
> Voice-controlled games and interactive experiences with real-time AI responses

> [card] [Multi-Agent Systems](https://github.com/pipecat-ai/pipecat/tree/main/examples/multi-worker)
>
> Multiple agents working together on one conversation, driving a live UI as they go

## How It Works

Pipecat orchestrates AI services in a **pipeline**, which is a series of processors that handle real-time audio, text, and video frames with ultra-low latency.

Here's what happens in a typical voice conversation:

1. **Transport** receives audio from the user (browser, phone, etc.)
2. **Speech Recognition** converts speech to text in real-time
3. **LLM** generates intelligent responses based on context
4. **Speech Synthesis** converts responses back to natural speech
5. **Transport** streams audio back to the user

In most cases, the entire round-trip interaction happens between 500-800ms, creating a natural conversation experience for the user.

![Pipecat Overview](https://mintcdn.com/daily/2bYrACcmgvvzC075/images/pipecat-overview.png?fit=max\&auto=format\&n=2bYrACcmgvvzC075\&q=85\&s=662989d7a789021f9cd8742df91dc508)

## A Multi-Agent System

The bot above is a single agent. Pipecat is also a multi-agent system: the same `WorkerRunner` can coordinate many agents that communicate over a shared message **bus**. Most agents run their own pipeline (`PipelineWorker`, `LLMWorker`), while a coordinator can be a plain `BaseWorker` with no pipeline at all. A normal bot is just the one-agent case, so every Pipecat app is multi-agent ready.

> [card] [Agent Handoff](https://docs.pipecat.ai/pipecat/learn/agent-handoff.md)
>
> Specialized agents that transfer control seamlessly during a conversation.

> [card] [Job Coordination](https://docs.pipecat.ai/pipecat/learn/job-coordination.md)
>
> Dispatch work to multiple agents in parallel and collect their results.

> [card] [Distributed Agents](https://docs.pipecat.ai/pipecat/learn/distributed-agents.md)
>
> Run agents across separate processes or machines on a shared bus.

## Installation

Pipecat requires Python 3.11 to 3.14 and is published on PyPI as [`pipecat-ai`](https://pypi.org/project/pipecat-ai/). Install the base package with optional **extras** for each transport, AI service, and utility you need:

```bash theme={null}
uv add "pipecat-ai[daily,deepgram,openai,cartesia,silero]"
```

Each [service page](https://docs.pipecat.ai/api-reference/server/services/supported-services.md) lists the exact extra to install. To upgrade to the latest version:

```bash theme={null}
uv lock --upgrade-package pipecat-ai
uv sync
```

## Ready to Build?

> [card] [Quickstart](https://docs.pipecat.ai/pipecat/get-started/quickstart.md)
>
> Build and run your first Pipecat application

> [card] [Core Concepts](https://docs.pipecat.ai/pipecat/learn/overview.md)
>
> Learn about pipelines, processors, transports, and context management

> [card] [Supported Services](https://docs.pipecat.ai/api-reference/server/services/supported-services.md)
>
> Browse the complete list of 150+ AI service integrations

> [card] [Deploy](https://docs.pipecat.ai/pipecat/deployment/overview.md)
>
> Deploy to Pipecat Cloud or self-host on your own infrastructure


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
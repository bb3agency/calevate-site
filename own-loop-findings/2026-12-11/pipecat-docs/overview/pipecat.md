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

# Pipecat Open Source Framework

> Pipecat is an open source Python framework for voice and multimodal AI agents, orchestrating AI services and transports.

Pipecat is an open source Python framework for building voice and multimodal AI agents. It orchestrates AI services, network transports, and audio processing to enable ultra-low latency conversations that feel natural and responsive.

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

A typical bot is a single agent, but Pipecat is a multi-agent system: you can coordinate many agents that talk to each other over a shared message **bus**. The same `WorkerRunner` you use for one bot coordinates many agents, so any Pipecat app is multi-agent ready.

* The **`WorkerRunner`** owns the bus and manages every agent's lifecycle and discovery.
* Each agent is a **worker**. `BaseWorker` is the foundation and coordinates purely over the bus with no pipeline of its own; `PipelineWorker` and `LLMWorker` add a Pipecat pipeline.
* Any agent can **start other agents** at runtime: a worker adds child workers (or the runner does), and they immediately join the shared bus.
* Agents coordinate in more than one way. **Handoff** transfers control of the conversation to another agent, while **jobs** and **job groups** dispatch work to one or many agents in parallel and collect their results.

Agents can run together in one process over an in-process bus, or across separate processes and machines over a Redis or Postgres bus, without changing your agent code.

> [card] [Build a multi-agent system](https://docs.pipecat.ai/pipecat/learn/your-first-agent.md)
>
> Learn how agents, the runner, and the bus work together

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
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

# Pipecat Documentation

> Documentation for the Pipecat ecosystem: the open source framework, the client SDKs, and Pipecat Cloud managed hosting.

Pipecat is an open source ecosystem for building voice and multimodal AI agents. It provides everything you need to create, deploy, and scale real-time AI applications that can see, hear, and speak. The framework is free to use under the BSD-2 license, and works with any AI provider and any hosting environment — you pay only for the services you choose.

> [card] [Get Started](https://docs.pipecat.ai/pipecat/get-started/quickstart.md)
>
> New to Pipecat? Install the CLI and build your first agent

## The Pipecat Ecosystem

> [card] [Pipecat](https://docs.pipecat.ai/pipecat/get-started/introduction.md)
>
> Open source Python framework for building voice and multimodal AI pipelines.
> Orchestrate 150+ AI services with ultra-low latency.

> [card] [Pipecat Clients](https://docs.pipecat.ai/client/introduction.md)
>
> Client SDKs for JavaScript, React, React Native, iOS, Android, and C++.
> Connect users to your agents via web and mobile.

> [card] [Pipecat Cloud & Enterprise](https://docs.pipecat.ai/pipecat-cloud/introduction.md)
>
> Hosted infrastructure for deploying and scaling Pipecat agents, either fully
> managed in Daily-hosted regions or with agents running in your own VPC.

## How It All Fits Together

A typical Pipecat application has a **client** and a **server**. The client connects users via browser, mobile app, or phone. The server runs a Pipecat pipeline that processes audio, runs LLMs, and generates speech in real-time. Your hosting provider — Pipecat Cloud or self-hosted — manages deployment and scales instances to handle concurrent sessions.

![Pipecat architecture](https://mintcdn.com/daily/CImcmUmDs-Bldzqh/images/pipecat-architecture.png?fit=max\&auto=format\&n=CImcmUmDs-Bldzqh\&q=85\&s=8b2f72670d099a95bd1a720ae58b6ff2)

## Getting Started

**1. Build your first agent**

Follow the [Quickstart](https://docs.pipecat.ai/pipecat/get-started/quickstart.md) to create a voice
AI bot in 5 minutes.

**2. Learn core concepts**

Work through the [Learning Pipecat](https://docs.pipecat.ai/pipecat/learn/overview.md) guide to
understand pipelines, processors, and transports.

**3. Add a client**

Connect users to your agent with a [Client SDK](https://docs.pipecat.ai/client/introduction.md) for
web or mobile.

**4. Deploy**

Ship to production with [Pipecat Cloud](https://docs.pipecat.ai/pipecat-cloud/introduction.md) or
[self-host](https://docs.pipecat.ai/pipecat/deployment/overview.md) on your own infrastructure.

## Community

> [card] [Discord](https://discord.gg/pipecat)
>
> Connect with other developers, share projects, and get support.

> [card] [GitHub](https://github.com/pipecat-ai/pipecat)
>
> Explore the source code, open issues, and contribute.

## Enterprise Support

Pipecat is built and maintained by Daily. If your team is taking voice agents to production, we're here to help.

[Learn more about enterprise support](https://docs.pipecat.ai/pipecat-cloud/support.md)


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
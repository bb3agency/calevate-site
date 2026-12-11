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

# Building with Gemini Live

> Create real-time voice AI agents using Google's Gemini Live API and Pipecat

Gemini Live is Google's speech-to-speech API that enables natural, real-time voice conversations with AI. With Pipecat, you can build production-ready voice agents that leverage Gemini Live for telephony, web, and mobile applications.

> [card] [API Reference](https://docs.pipecat.ai/api-reference/server/services/s2s/gemini-live.md)
>
> Gemini Live service documentation

> [card] [Pipecat CLI](https://docs.pipecat.ai/api-reference/cli/overview.md)
>
> Scaffold and deploy projects

## Capabilities

Pipecat's Gemini Live integration supports multiple modalities and deployment targets:

> [card] Voice
>
> Real-time speech-to-speech conversations with natural turn-taking and voice
> activity detection

> [card] Vision
>
> Process video and screenshare alongside audio for multimodal interactions

> [card] Telephony
>
> Build phone-based voice agents with Twilio WebSocket integration

> [card] Tool Use
>
> Function calling support for external integrations and dynamic responses

### Architecture

Pipecat manages connections between your client and Gemini Live:

![Gemini Live Architecture](https://mintcdn.com/daily/jHf4uyQMOanEqe_B/images/gemini-live-architecture.png?fit=max\&auto=format\&n=jHf4uyQMOanEqe_B\&q=85\&s=af85a896b9d5d5d74b507492035ce543)

The Pipecat server handles media streaming with clients via WebRTC (web/mobile) or WebSockets (telephony), while maintaining a persistent connection to Gemini Live for real-time AI processing.

## Quick Start

The fastest way to start building is with the Pipecat CLI:

```bash theme={null}
# Install the CLI
uv tool install "pipecat-ai[cli]"

# Start a new project
pipecat init
```

When `init` asks how you want to build, choose **Scaffold a runnable bot now**. The wizard will guide you through selecting:

* **Bot type**: Gemini Live (speech-to-speech)
* **Transport**: Daily WebRTC, Twilio, or others
* **Deployment target**: Local development or Pipecat Cloud

> [!TIP]
>
> All CLI commands can use either `pipecat` or the shorter `pc` alias.

## Starter Projects

These complete examples demonstrate Gemini Live in production scenarios. Each includes local development setup and Pipecat Cloud deployment configuration.

### Phone Bot (Twilio)

A telephone-based voice agent using Gemini Live with Twilio WebSockets. The demo plays "Two Truths and a Lie" to showcase natural conversation flow.

> [card] [Phone Bot Starter](https://github.com/pipecat-ai/pipecat-examples/tree/main/gemini-live-starters/phone-bot)
>
> Build a production phone agent with Twilio integration

**Try it now**: Call **1-970-LIVE-API** (1-970-548-3274) to talk to a live demo.

**What you'll learn**:

* Twilio WebSocket transport configuration
* Google STT/TTS integration alongside Gemini Live
* TwiML setup for incoming calls
* Pipecat Cloud deployment with telephony

### Web Bot (Vision)

A browser-based agent with screensharing and vision capabilities, built with a Next.js client and Daily WebRTC transport.

> [!NOTE]
>
> This starter currently uses the legacy Voice UI Kit npm package. For new UI
> development, use [Pipecat UI](https://docs.pipecat.ai/client/pipecat-ui.md), its replacement with
> components installed as source through the shadcn CLI.

> [card] [Web Bot Starter](https://github.com/pipecat-ai/pipecat-examples/tree/main/gemini-live-starters/web-bot)
>
> Build a web agent with vision and screensharing

**What you'll learn**:

* Daily WebRTC transport for web clients
* Vision/screenshare processing with Gemini Live
* Next.js client with legacy Voice UI Kit components
* Resizable panels and event logging

## Deployment

Both starter projects include configuration for [Pipecat Cloud](https://docs.pipecat.ai/pipecat-cloud/introduction.md), which handles scaling, monitoring, and global deployment.

```bash theme={null}
# Authenticate with Pipecat Cloud
pipecat cloud auth login

# Deploy your agent
pipecat cloud deploy
```

Each starter includes a `pcc-deploy.toml` file with sensible defaults for agent configuration and scaling.

> [card] [Pipecat Cloud Deployment](https://docs.pipecat.ai/pipecat-cloud/fundamentals/deploy.md)
>
> Learn more about deploying to production

## Next Steps

> [card] [Function Calling](https://docs.pipecat.ai/pipecat/learn/function-calling.md)
>
> Add external integrations and dynamic responses

> [card] [React Client SDK](https://docs.pipecat.ai/api-reference/client/react/overview.md)
>
> Build custom web interfaces

> [card] [Telephony Guide](https://docs.pipecat.ai/pipecat-cloud/guides/telephony/twilio-websocket.md)
>
> Deep dive into phone integrations

> [card] [Core Concepts](https://docs.pipecat.ai/pipecat/learn/overview.md)
>
> Understand Pipecat pipelines and processors


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
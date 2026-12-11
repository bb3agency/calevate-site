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

# Pipecat Examples

> Complete Pipecat example applications and quickstart demos: single-agent and multi-agent apps to accelerate development.

## Single-agent examples

**Quickstart**

Get started with a basic voice bot using `pipecat init quickstart`.

[View Quickstart Guide →](https://docs.pipecat.ai/pipecat/get-started/quickstart.md)

**Simple Chatbot**

A full client-server example, showing how to connect different clients with a Pipecat bot. Client SDK examples include JavaScript, React, React Native, iOS, and Android.

[View Example →](https://github.com/pipecat-ai/pipecat-examples/tree/main/simple-chatbot)

**Twilio Chatbot**

Twilio websocket + Media streams. Inbound and outbound calling.

[View Example →](https://github.com/pipecat-ai/pipecat-examples/tree/main/twilio-chatbot)

**Telnyx Chatbot**

Telnyx websocket + Media streams. Inbound and outbound calling.

[View Example →](https://github.com/pipecat-ai/pipecat-examples/tree/main/telnyx-chatbot)

**Plivo Chatbot**

Plivo websocket + Media streams. Inbound and outbound calling.

[View Example →](https://github.com/pipecat-ai/pipecat-examples/tree/main/plivo-chatbot)

**Exotel Chatbot**

Exotel websocket + Media streams. Inbound and outbound calling.

[View Example →](https://github.com/pipecat-ai/pipecat-examples/tree/main/exotel-chatbot)

**Daily PSTN & SIP Calling**

Add PSTN & SIP calling to your Pipecat bot. Examples include Daily PSTN and Daily + Twilio SIP. Learn how to place inbound and outbound calls, as well as how to cold transfer a call.

[View Example →](https://github.com/pipecat-ai/pipecat-examples/tree/main/phone-chatbot)

**PSTN Warm Transfer**

Warm transfer a PSTN call to a human agent using Daily PSTN.

[View Example →](https://github.com/pipecat-ai/pipecat-examples/tree/main/phone-chatbot/daily-pstn-warm-transfer)

**WhatsApp Chatbot**

Add WhatsApp WebRTC calling to your Pipecat bot.

[View Example →](https://github.com/pipecat-ai/pipecat-examples/tree/main/whatsapp)

**OpenTelemetry**

Add OpenTelemetry to your Pipecat bot. Examples include Langfuse and Jaeger.

[View Example →](https://github.com/pipecat-ai/pipecat-examples/tree/main/open-telemetry)

**IVR Navigation**

Automatically navigate an IVR call tree by providing Pipecat with a goal.

[View Example →](https://github.com/pipecat-ai/pipecat-examples/tree/main/ivr-navigation)

**Voicemail Detection**

Detect voicemail in a phone call and leave a message.

[View Example →](https://github.com/pipecat-ai/pipecat/blob/main/examples/features/features-voicemail-detection.py)

**Tavus**

Use Tavus to create a video avatar for your Pipecat bot.

[View Example →](https://github.com/pipecat-ai/pipecat/blob/main/examples/video-avatar/video-avatar-tavus-video-service.py)

**HeyGen**

Use HeyGen to create a video avatar for your Pipecat bot.

[View Example →](https://github.com/pipecat-ai/pipecat/blob/main/examples/video-avatar/video-avatar-heygen-video-service.py)

**Simli**

Use Simli to create a video avatar for your Pipecat bot.

[View Example →](https://github.com/pipecat-ai/pipecat/blob/main/examples/video-avatar/video-avatar-simli-video-service.py)

**Push to Talk**

A push-to-talk client interface, allowing users to press a button to start talking to the bot.

[View Example →](https://github.com/pipecat-ai/pipecat-examples/tree/main/push-to-talk)

**SmallWebRTC + Docker**

Learn how to deploy the SmallWebRTCTransport in a Docker container.

[View Example →](https://github.com/pipecat-ai/pipecat-examples/tree/main/p2p-webrtc/docker)

**Structured Conversation**

Learn how to use Pipecat Flows to create a structured navigation flow. This example shows a simple restaurant reservation flow.

[View Example →](https://github.com/pipecat-ai/pipecat/tree/main/examples/flows/yaml/restaurant_reservation)

**Sentry Metrics**

Learn how to use Sentry to track metrics and errors in your Pipecat bot.

[View Example →](https://github.com/pipecat-ai/pipecat/blob/main/examples/observability/observability-sentry-metrics.py)

**Vonage Audio Connector**

Stream real-time audio from an active Vonage Video API session into a Pipecat pipeline using the Vonage Audio Connector.

[View Example →](https://github.com/pipecat-ai/pipecat-examples/tree/main/vonage-audio-bot)

**Instant Voice**

Have the bot talking the moment the user presses connect, using a warm pool of rooms on the server and client-side connection optimizations.

[View Example →](https://github.com/pipecat-ai/pipecat-examples/tree/main/instant-voice)

**SMS Verification**

Send a 6-digit code by SMS and confirm it back, spoken or entered on the keypad as DTMF.

[View Example →](https://github.com/pipecat-ai/pipecat-examples/tree/main/sms-verification)

**PhoneLLM**

Run Pipecat PhoneLLM, an open-weights 30B model fine-tuned for phone agents, on Modal with Deepgram Flux for STT and TTS.

[View Example →](https://github.com/pipecat-ai/pipecat-examples/tree/main/phonellm)

**AWS Strands Agents**

Delegate multi-step, tool-using tasks to an AWS Strands agent from inside a voice pipeline.

[View Example →](https://github.com/pipecat-ai/pipecat-examples/tree/main/aws-strands)

**Bedrock AgentCore**

Put an AgentCore-hosted agent in the LLM's place in the pipeline, streaming its responses back as speech.

[View Example →](https://github.com/pipecat-ai/pipecat-examples/tree/main/aws-agentcore)

**Multi-Language Translation**

Translate one incoming English stream into Spanish, French, and German simultaneously, each on its own Daily custom track.

[View Example →](https://github.com/pipecat-ai/pipecat-examples/tree/main/daily-multi-translation)

**Record Audio to S3**

Upload recordings to S3 with `AudioBufferProcessor` and multipart uploads, so long calls don't grow the buffer until the process runs out of memory.

[View Example →](https://github.com/pipecat-ai/pipecat-examples/tree/main/audio-recording-s3-multipart-upload)

## Multi-agent examples

These build coordinated multi-agent systems. All of them live in the [pipecat repository](https://github.com/pipecat-ai/pipecat/tree/main/examples/multi-worker).

**Two LLM Agents**

A greeter and a support agent that transfer control between each other. Demonstrates agent handoff with `activate_worker()` and the `@tool` decorator.

[View Example →](https://github.com/pipecat-ai/pipecat/tree/main/examples/multi-worker/local-handoff/local-handoff-two-agents.py)

**Two LLM Agents with TTS**

Same as above, but each agent has its own TTS with a distinct voice. The main agent has no TTS -- audio comes from the active LLM agent through the bus.

[View Example →](https://github.com/pipecat-ai/pipecat/tree/main/examples/multi-worker/local-handoff/local-handoff-two-agents-tts.py)

**Parallel Debate**

A moderator dispatches a topic to three agents in parallel using `job_group()`. Each one argues from a different perspective. Demonstrates job coordination.

[View Example →](https://github.com/pipecat-ai/pipecat/tree/main/examples/multi-worker/parallel-debate/parallel-debate.py)

**Voice Code Assistant**

A voice agent backed by a code agent that uses Claude Agent SDK with tools (Read, Bash, Glob, Grep) to answer coding questions. Demonstrates job-based agent integration.

[View Example →](https://github.com/pipecat-ai/pipecat/tree/main/examples/multi-worker/code-assistant)

**Sensor Controller**

A voice agent forwards questions to a sidecar `PipelineWorker` that owns a simulated sensor, keeping hardware state out of the conversation.

[View Example →](https://github.com/pipecat-ai/pipecat/tree/main/examples/multi-worker/sensor-controller)

**OpenClaw Agent**

The voice loop stays responsive while an OpenClaw agent works in the background, so the user can steer or stop it mid-task.

[View Example →](https://github.com/pipecat-ai/pipecat/tree/main/examples/multi-worker/openclaw-agent)

**Redis Handoff**

The two-agent handoff split across separate processes using `RedisBus`. The main transport agent runs independently from the LLM agents.

[View Example →](https://github.com/pipecat-ai/pipecat/tree/main/examples/multi-worker/distributed-handoff/redis-handoff)

**PGMQ Handoff**

The same distributed handoff on a `PgmqBus` (Postgres / Supabase), for ops-friendly infrastructure.

[View Example →](https://github.com/pipecat-ai/pipecat/tree/main/examples/multi-worker/distributed-handoff/pgmq-handoff)

**Remote Proxy Assistant**

A main agent connects to a remote LLM server over WebSocket using proxy agents. Demonstrates point-to-point distributed deployment.

[View Example →](https://github.com/pipecat-ai/pipecat/tree/main/examples/multi-worker/remote-proxy-assistant)

### UI workers

A [`UIWorker`](https://docs.pipecat.ai/pipecat/learn/ui-worker) bridges the bus to a web client: page snapshots, state updates, job progress, and user actions all flow through it.

**Hello Snapshot**

The smallest UIWorker example: a plain `UIWorker` with a system prompt answers the voice agent's questions about whatever is currently on the page.

[View Example →](https://github.com/pipecat-ai/pipecat/tree/main/examples/multi-worker/ui-worker/hello-snapshot)

**Shopping List**

The voice agent changes and reads a list on screen through custom `UIWorker` jobs, which find each item with a classifier. The screen is the source of truth.

[View Example →](https://github.com/pipecat-ai/pipecat/tree/main/examples/multi-worker/ui-worker/shopping-list)

**Form Fill**

An accessibility-first, voice-guided walkthrough of a web form, driven entirely through the `screen` tool.

[View Example →](https://github.com/pipecat-ai/pipecat/tree/main/examples/multi-worker/ui-worker/form-fill)

**Deixis**

The voice agent asks the `screen` tool for the user's current selection, so "explain this" resolves to what they have highlighted.

[View Example →](https://github.com/pipecat-ai/pipecat/tree/main/examples/multi-worker/ui-worker/deixis)

**Async Tasks**

A `UIWorker` job fans long-running research out to peer agents, and the client shows each one's progress as a cancellable card.

[View Example →](https://github.com/pipecat-ai/pipecat/tree/main/examples/multi-worker/ui-worker/async-tasks)

**Document Review**

A synthesis demo: snapshots, deixis, form-fill actions, and async job groups in one application.

[View Example →](https://github.com/pipecat-ai/pipecat/tree/main/examples/multi-worker/ui-worker/document-review)

***

## 💡 Need Help Getting Started?

> [card] [More Examples](https://github.com/pipecat-ai/pipecat-examples)
>
> Browse all examples on GitHub

> [card] [Recipes](https://docs.pipecat.ai/pipecat/examples/recipes.md)
>
> Browse code snippets & techniques

> [card] [Discord Community](https://discord.gg/pipecat)
>
> Get help from the community


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
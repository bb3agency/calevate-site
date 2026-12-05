> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Voice agents: build, deploy and monitor

> Learn how to build, deploy, and monitor Bolna Voice AI agents that hold natural phone and web conversations in 20+ languages.

A Bolna voice agent listens to a caller, decides what to say, and answers in a natural voice — on inbound calls, outbound calls, batch campaigns, or in the browser. Every agent follows the same lifecycle: **build** it, **deploy** it to a phone number or app, then **monitor** what happens on each call. When it works in testing, **go live** with the launch checklist.

> [card] [Build](https://www.bolna.ai/docs/agent-setup/overview)
>
> Set the prompt, LLM, voice, languages, tools and knowledge base in Agent Studio, or design a multi-step flow with graph agents.

> [card] [Deploy](https://www.bolna.ai/docs/agents/deploy.md)
>
> Buy or connect phone numbers, place outbound, batch and workflow calls, receive inbound calls, or bring your own SIP trunk.

> [card] [Monitor](https://www.bolna.ai/docs/agents/monitor.md)
>
> Review call history, receive webhooks, pull executions over the API, and extract structured data from every call.

> [card] [Go live](https://www.bolna.ai/docs/production/readiness-checklist)
>
> Test before calling real customers, control cost per call, handle failures at scale, and troubleshoot common problems.

## Featured

> [card] [Graph agents](https://www.bolna.ai/docs/graph-agent/introduction)
>
> Part of **Build**. Design a multi-step conversation as typed nodes and routing rules instead of one long prompt.

> [card] [Workflows (beta)](https://www.bolna.ai/docs/workflows/introduction)
>
> Part of **Deploy**. Chain calls, WhatsApp messages, conditions and retries into one sequence per contact, and run it over contact lists as campaigns.

Not sure which one you need? See [graph agents vs workflows](https://www.bolna.ai/docs/graph-agent/graph-agents-vs-workflows.md).

## Build your first agent

> [card] [Quickstart](https://www.bolna.ai/docs/agent-setup/studio.md)
>
> Describe your use case and get a call-ready agent from Agent Studio in 5 to 8 minutes.

> [card] [API quickstart](https://www.bolna.ai/docs/quickstarts/api.md)
>
> Place an outbound call and fetch the result over the API.

> [card] [Inbound quickstart](https://www.bolna.ai/docs/quickstarts/inbound.md)
>
> Link a phone number to an agent and answer incoming calls.

> [card] [Browse templates](https://www.bolna.ai/docs/agent-templates)
>
> Start from a ready-made agent for support, sales, reminders, bookings and more.

## Platform capabilities

### Build

| Capability | What it does |
| - | - |
| [Prompting](https://www.bolna.ai/docs/prompting/introduction) | Write the agent's instructions and personalize them per call with [dynamic variables](https://www.bolna.ai/docs/prompting/using-context.md) |
| [LLM](https://www.bolna.ai/docs/agent-setup/llm-tab.md) | Pick the model that reasons for your agent, or [bring your own](https://www.bolna.ai/docs/custom-llm-inference) |
| [Voices](https://www.bolna.ai/docs/agent-setup/audio-tab.md) | Choose the voice for each language, or [clone](https://www.bolna.ai/docs/clone-voices.md) and [import](https://www.bolna.ai/docs/import-voices.md) your own |
| [Languages & transcription](https://www.bolna.ai/docs/customizations/multilingual-languages-support) | Switch languages mid-call, write [prompts in other languages](https://www.bolna.ai/docs/writing-prompts-in-non-english-languages.md), and improve recognition with [keywords](https://www.bolna.ai/docs/customizations/asr-keywords-and-context.md) |
| [Engine](https://www.bolna.ai/docs/agent-setup/engine-tab.md) | Tune response latency and how the agent handles interruptions |
| [Knowledge base](https://www.bolna.ai/docs/knowledge-base) | Ground answers in your PDFs and URLs |
| [Tools](https://www.bolna.ai/docs/tool-calling/introduction) | Transfer calls, book calendar slots, and call your own APIs mid-conversation |
| [Graph agents](https://www.bolna.ai/docs/graph-agent/introduction) | Design multi-step conversations with typed nodes and routing |
| [Templates](https://www.bolna.ai/docs/agent-templates) | Start from a ready-made agent for your industry |

### Deploy

| Capability | What it does |
| - | - |
| [Phone numbers](https://www.bolna.ai/docs/buying-phone-numbers) | Buy numbers from Bolna, including [140 & 160-series numbers](https://www.bolna.ai/docs/obtaining-regulated-phone-numbers.md) in India |
| [Outbound calls](https://www.bolna.ai/docs/outbound/making-calls) | Call one person, or thousands with [batch calls](https://www.bolna.ai/docs/outbound/batch-calling.md), [auto-retry](https://www.bolna.ai/docs/outbound/auto-retry.md) and [calling guardrails](https://www.bolna.ai/docs/outbound/calling-guardrails.md) |
| [Workflows](https://www.bolna.ai/docs/workflows/introduction) (beta) | Chain calls, conditions, retries and WhatsApp messages into one sequence per contact, run them as [campaigns](https://www.bolna.ai/docs/workflows/campaigns.md), and get a [webhook](https://www.bolna.ai/docs/workflows/execution-webhook) when each finishes |
| [Inbound calls](https://www.bolna.ai/docs/inbound/receiving-calls) | Answer calls, [identify callers](https://www.bolna.ai/docs/customizations/identify-incoming-callers.md) and route them through an [IVR](https://www.bolna.ai/docs/inbound/ivr.md) |
| [Telephony](https://www.bolna.ai/docs/supported-telephony-providers) | Connect Twilio, Plivo, Exotel or Vobiz, or [bring your own SIP trunk](https://www.bolna.ai/docs/sip-trunking/overview) |
| [Web calls](https://www.bolna.ai/docs/developer-resources/sdks/web-call) | Talk to your agent from the browser with the Web Call SDK |

### Monitor

| Capability | What it does |
| - | - |
| [Call history](https://www.bolna.ai/docs/agent-setup/call-history) | Listen to recordings and read transcripts, costs and latency for every call |
| [Call analytics](https://www.bolna.ai/docs/agent-setup/call-analytics.md) | See how many calls complete and become conversations, and the best time to call |
| [Latency](https://www.bolna.ai/docs/concepts/latency) | Understand and [measure](https://www.bolna.ai/docs/concepts/call-latencies.md) where response time goes |
| [Webhooks](https://www.bolna.ai/docs/post-call/polling-call-status-webhooks) | Receive call updates on your server as they happen |
| [Extractions](https://www.bolna.ai/docs/prompting/using-extractions) | Pull structured data such as outcomes, dates and intents out of each conversation |
| [Call statuses](https://www.bolna.ai/docs/post-call/list-phone-call-status.md) | Understand every state a call moves through and why it ended |

### Go live

| Capability | What it does |
| - | - |
| [Launch checklist](https://www.bolna.ai/docs/production/readiness-checklist) | Verify telephony, compliance, quality, observability, concurrency and cost before real calls |
| [Test before calling customers](https://www.bolna.ai/docs/production/test-before-calling-customers.md) | Check your agent end to end before it reaches real people |
| [Control cost per call](https://www.bolna.ai/docs/production/control-cost-per-call.md) | Reduce spend without hurting quality |
| [Failures & retries at scale](https://www.bolna.ai/docs/production/failures-and-retries-at-scale.md) | Classify failures, set retry policy and monitor large campaigns |
| [Troubleshooting](https://www.bolna.ai/docs/troubleshooting/calls-fail-or-drop-early.md) | Fix dropped calls, audio problems, interruptions, failed transfers and missing webhooks |

## How a call works

A standard agent chains three services: a **transcriber** turns the caller's audio into text, an **LLM** decides what to say, and a **synthesizer** turns the reply back into audio. A [speech-to-speech](https://www.bolna.ai/docs/speech-to-speech) agent replaces all three with a single realtime model. See [how a call flows through Bolna](https://www.bolna.ai/docs/concepts/call-flow.md) for the full lifecycle, from dialing to the finished execution record.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
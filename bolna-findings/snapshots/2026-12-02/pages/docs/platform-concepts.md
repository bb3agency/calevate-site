> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# How Bolna works: Voice AI platform architecture

> Understand how Bolna Voice AI works including voice pipeline, agent configuration, real-time capabilities, and multilingual conversational AI agents.

New to Bolna? Start with [What Bolna does](https://www.bolna.ai/docs/introduction.md). This page explains what happens under the hood: the voice pipeline, the terms you will see across the docs, what an agent can do, and how an agent is configured. For a shorter overview, see the [AI voice agent platform](https://www.bolna.ai/ai-voice-agent-platform) page.

***

## How voice AI works

Every conversation flows through a **three-step pipeline** that happens in real-time:

**1. Listen**

**Speech-to-Text (ASR)** converts the caller's voice into text that your AI can understand.

Bolna supports [Deepgram](https://www.bolna.ai/docs/deepgram-transcriber.md), [Azure](https://www.bolna.ai/docs/azure-transcriber.md), [ElevenLabs](https://www.bolna.ai/docs/elevenlabs-transcriber.md), and more.

**2. Think**

**Large Language Model (LLM)** processes the text, understands context, and generates an intelligent response.

Connect [OpenAI](https://www.bolna.ai/docs/openai-llm.md), [Anthropic](https://www.bolna.ai/docs/anthropic.md), [Azure OpenAI](https://www.bolna.ai/docs/azure-openai.md), or your own LLM.

**3. Speak**

**Text-to-Speech (TTS)** converts the response into natural-sounding speech played back to the caller.

Choose voices from [ElevenLabs](https://www.bolna.ai/docs/elevenlabs-voice.md), [Cartesia](https://www.bolna.ai/docs/cartesia.md), [Azure](https://www.bolna.ai/docs/azure-voice.md), and more.

> [!NOTE]
>
> Bolna orchestrates this entire pipeline in **under 600ms**, enabling natural, real-time conversations with minimal latency.

> [!NOTE]
>
> Agents can also run on a single **speech-to-speech** model that hears and speaks directly, without the separate transcribe and synthesize steps. See [speech-to-speech agents](https://www.bolna.ai/docs/speech-to-speech).

***

## Key terms

New to voice AI? The [Glossary](https://www.bolna.ai/docs/concepts/glossary.md) explains every term used across these docs in plain English, including LLM, transcriber (ASR), synthesizer (TTS), telephony provider, prompt, latency and knowledge base (RAG).

***

## What can Bolna agents do?

### Handle phone calls

> [card] [Inbound calls](https://www.bolna.ai/docs/inbound/receiving-calls)
>
> Answer customer calls 24/7 with AI-powered responses

> [card] [Outbound calls](https://www.bolna.ai/docs/outbound/making-calls)
>
> Proactively reach customers for sales, reminders, and follow-ups

> [card] [Batch calling](https://www.bolna.ai/docs/outbound/batch-calling.md)
>
> Launch campaigns with thousands of concurrent calls

> [card] [Call transfer](https://www.bolna.ai/docs/tool-calling/transfer-calls.md)
>
> Route to human agents when AI assistance isn't enough

***

### Execute actions during calls

Agents can perform **real-time actions** by calling external APIs and tools:

> [accordion] Built-in Function Tools
>
> | Tool | What It Does |
> | - | - |
> | **Check Calendar Slots** | Query available appointment slots via Cal.com |
> | **Book Appointments** | Schedule meetings directly during the call |
> | **Transfer Calls** | Route to human agents or other numbers |
> | **Custom Functions** | Call any API endpoint based on conversation |

> [!TIP]
>
> Configure function tools in the [Tools Tab](https://www.bolna.ai/docs/agent-setup/tools-tab.md). Your agent can access CRMs, databases, payment systems, and more, all while on the call.

***

### Extract insights after calls

Every conversation generates valuable data:

> [card] Transcripts
>
> Full conversation text with speaker labels

> [card] Recordings
>
> Audio recordings for review and training

> [card] Summaries
>
> AI-generated call summaries

Configure **post-call extractions** in the [Extractions Tab](https://www.bolna.ai/docs/agent-setup/analytics-tab.md) to automatically extract:

* Customer intent and sentiment
* Key data points (name, email, order ID)
* Custom fields you define

***

## Agent configuration

Every Bolna agent is customized through **7 configuration tabs**:

> [tab] Core Settings
>
> > [card] [Agent tab](https://www.bolna.ai/docs/agent-setup/agent-tab.md)
> >
> > **Prompts & Personality**
> >
> > Define your agent's welcome message, instructions, and conversation behavior.
>
> > [card] [Intelligence tab](https://www.bolna.ai/docs/agent-setup/llm-tab.md)
> >
> > **Intelligence & Knowledge**
> >
> > Choose your language model and connect knowledge bases for context-aware responses.
>
> > [card] [Languages tab](https://www.bolna.ai/docs/agent-setup/audio-tab.md)
> >
> > **Voice & Transcription**
> >
> > Select voice provider, language, and transcription settings.
>
> > [card] [Engine tab](https://www.bolna.ai/docs/agent-setup/engine-tab.md)
> >
> > **Latency, Behavior & Hangup**
> >
> > Fine-tune response timing, interruption handling, user detection, the final call message, and call timeouts.

> [tab] Call Settings
>
> > [card] [Calling tab](https://www.bolna.ai/docs/agent-setup/call-tab.md)
> >
> > **Telephony, Inbound & Features**
> >
> > Configure voicemail detection, DTMF input, inbound calling, and outbound call timing.
>
> > [card] [Tools tab](https://www.bolna.ai/docs/agent-setup/tools-tab.md)
> >
> > **API Integrations**
> >
> > Connect Cal.com, CRMs, and custom function tools.
>
> > [card] [Extractions tab](https://www.bolna.ai/docs/agent-setup/analytics-tab.md)
> >
> > **Webhooks & Extraction**
> >
> > Set up post-call summaries, data extraction, and webhooks.

> [!NOTE]
>
> The former **Inbound** tab has been merged into **Calling**. Toggle on **Inbound Calling** there to pick an inbound number, match callers to a database and set spam limits — see [Inbound Calling settings](https://www.bolna.ai/docs/agent-setup/inbound-tab.md).

***

## Next steps

> [card] [What happens during a call](https://www.bolna.ai/docs/concepts/call-flow.md)
>
> Follow one call from dial to webhook, with every status it passes through

> [card] [Agent types](https://www.bolna.ai/docs/concepts/agent-types.md)
>
> Choose between the agent types Bolna supports

> [card] [Glossary](https://www.bolna.ai/docs/concepts/glossary.md)
>
> Look up any term used in the docs

> [card] [Build your first agent](https://www.bolna.ai/docs/agent-setup/studio.md)
>
> Generate a call-ready agent from a short description


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Bolna AI Updates for September, 2026

> September 2026 Bolna changelog: start calls in a chosen language, Eleven v4 Turbo, AssemblyAI Universal-3, Soniox TTS and workflow webhooks.

**30th September, 2026**

## Start a multilingual call in a chosen language

A multilingual agent no longer has to open every call in its default language. When you know the customer's likely language, start that call in any language the agent has configured. The starting transcriber, voice and per-language prompt switch together, the welcome message is spoken in that language's voice, and mid-call switching works as before.

* On the API, pass `"agent_data": { "language": "hi" }` to `POST /call` or the web-call session mint
* Everywhere else, set an `agent_language` variable: a batch CSV column, inbound caller data, a SIP header mapping, a workflow variable, or `user_data` on `/call`
* Invalid languages are rejected with a `400` on `/call` and web calls, and mark only that row as `error` in a batch; inbound calls and workflows fall back to the default language
* On single-language agents, `agent_language` stays an ordinary prompt variable, so existing calls are unaffected

[Start a call in a chosen language](https://www.bolna.ai/docs/customizations/start-call-in-language.md)

**29th September, 2026**

## Eleven v4 Turbo is available for voice agents

ElevenLabs' newest model, **Eleven v4 Turbo**, can now be selected as a synthesizer. It is built for real-time conversation, at a median inference latency of about 100 ms, and supports **74 languages**, including Hindi, Tamil, Bengali, Marathi, Gujarati, Kannada, Malayalam, Telugu and Punjabi.

* Pick **Eleven v4 Turbo (Beta)** from the ElevenLabs model dropdown in your agent's Languages tab, or pass `eleven_v4_turbo` as the model over the API
* Almost every ElevenLabs voice in Bolna works with it; the few that do not render on v4 are left out of its voice list
* Like Eleven v3, it ignores `speed`, `style` and `similarity_boost`, and `temperature` maps to three stability presets (`0.0` creative, `0.5` natural, `1.0` robust)

Turbo v2.5 remains the default and the lower-latency option.

[ElevenLabs voice synthesis](https://www.bolna.ai/docs/elevenlabs-voice.md)

**29th September, 2026**

## AssemblyAI Universal-3 models

`universal-3-6-pro` and `universal-3-5-pro` replace the English-only engine Bolna was pinned to, and both accept `keywords` and `context` together. Use `universal-3-6-pro`: against `universal-3-5-pro` it makes 45% fewer errors on short answers like "yes" or "no thanks", leaks 22% less background speech into the transcript, and covers 32 languages rather than 19, at the same latency and the same price.

The legacy `universal` model is deprecated and no longer selectable on new agents. Existing agents keep running on it; move them to `universal-3-6-pro` when you next edit them.

[AssemblyAI transcriber](https://www.bolna.ai/docs/assemblyai.md) · [Keywords and context](https://www.bolna.ai/docs/customizations/asr-keywords-and-context.md)

**26th September, 2026**

## Extra request params for custom LLMs

Agents running on a [custom LLM](https://www.bolna.ai/docs/custom-llm-inference) can now send your server parameters beyond the OpenAI standard. The most common use is turning a reasoning model's thinking off, which removes the silence it adds before every reply:

```json theme={"system"}
"extra_body": { "chat_template_kwargs": { "enable_thinking": false } }
```

![Model Parameters card with the Extra request params toggle switched on, a JSON box containing chat\_template\_kwargs with enable\_thinking set to false, and example buttons for Thinking off (vLLM / SGLang) and Reasoning off (OpenRouter)](https://mintcdn.com/bolna-54a2d4fe/JNheqYsqZS7qzqpS/images/getting-started/agent-setup/llm-extra-request-params.png?fit=max\&auto=format\&n=JNheqYsqZS7qzqpS\&q=85\&s=83ad05d113c58bf091c8615f0fbd498f)

Extra request params under Model Parameters, shown when a custom model is selected

* Set per agent under **Intelligence → Extra request params**, with one-click examples for vLLM/SGLang and OpenRouter, or as `llm_config.extra_body` over the API
* Sent on every request to your endpoint, including graph agent routing and the end-of-call and voicemail checks
* Saving is refused for non-custom providers and for keys Bolna controls, such as `model`, `messages` or `tools`
* Bolna no longer sends `service_tier` to custom endpoints, so strict OpenAI-compatible servers that rejected it now work

[Extra request params](https://www.bolna.ai/docs/custom-llm-inference#extra-request-params)

**23rd September, 2026**

## Callers can interrupt the goodbye

When your agent decides a conversation is over, callers often cut in with one last question just as it says goodbye. Until now the agent ignored them, finished its goodbye and hung up. Turn on **Allow interruption** under **Engine → Final Call Message** and the agent stops, cancels the hangup, and answers instead.

![Final Call Message card with the Allow interruption toggle highlighted and switched on](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/getting-started/agent-setup/allow-interruption.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=1ef3f617f5ebd2604a0f750041e33978)

Allow interruption under Final Call Message

* Off by default, so existing agents behave exactly as before
* Applies when the agent ends the call through the hangup prompt; silence, call-timeout, transfer and voicemail hangups still end the call
* Available through the API as `interruptible_hangup_message` in the agent's `task_config`

[Final Call Message & Call Management](https://www.bolna.ai/docs/agent-setup/engine-tab.md#final-call-message-%26-call-management)

**23rd September, 2026**

## Soniox joins Bolna as a new voice synthesizer

[Soniox](https://soniox.com/) is now available as a text-to-speech provider. Its real-time `tts-rt-v2` model speaks 63 languages — including ten Indian languages — from a single model, with 200 named voices. Soniox is also available as a [transcriber](https://www.bolna.ai/docs/soniox.md), and one `SONIOX` key serves both.

* Runs over a persistent WebSocket, so model output is spoken as it streams in rather than in fixed chunks
* 200 named voices addressed by name or by a cloned voice id, with `speed` and `reduce_silence` to tune delivery

[Soniox voice provider docs](https://www.bolna.ai/docs/soniox-voice.md)

**22nd September, 2026**

## 🔔 Workflow execution webhooks

A workflow can now POST to your server every time an execution finishes, so you no longer have to poll for outcomes. One request per contact, sent the moment that contact's journey ends.

* Set the webhook URL and headers in the workflow's `settings` through the [Update Workflow API](https://www.bolna.ai/docs/api-reference/workflows/update.md). Updates are merged, so you can add or remove a single header without resending the others
* The payload carries `status`, `outcome`, `termination_reason` and a `trail` of every node the contact passed through, with the branch each one took
* Executions that end without reaching an end node — cancelled, aborted, or failed — report too
* Missed a delivery? The [Resend Webhook API](https://www.bolna.ai/docs/api-reference/workflow-webhooks/resend.md) sends it again with the original payload

[Test the destination](https://www.bolna.ai/docs/api-reference/workflow-webhooks/test.md) before running anything. The sample is walked from your own published graph, so it carries your node ids and your extraction field names rather than placeholder data, and the response tells you whether your server was reached and what it replied.

Return a 2xx as soon as you have accepted the payload. See [Execution webhook](https://www.bolna.ai/docs/workflows/execution-webhook) for the full contract.

**20th September, 2026**

## 🎯 Keyword and context biasing for speech-to-text

Voice agents mishear the words that matter most: brand names, SKUs, the name of your own company. Two transcriber fields bias recognition towards your vocabulary, in the agent's **Audio** tab and through the API.

* `keywords`, the comma-separated term list, is now honoured by seven providers rather than two: [Deepgram](https://www.bolna.ai/docs/deepgram-transcriber.md), [AssemblyAI](https://www.bolna.ai/docs/assemblyai.md), [Soniox](https://www.bolna.ai/docs/soniox.md), [Azure](https://www.bolna.ai/docs/azure-transcriber.md), [Smallest](https://www.bolna.ai/docs/smallest-transcriber.md), [ElevenLabs](https://www.bolna.ai/docs/elevenlabs-transcriber.md) and [Gladia](https://www.bolna.ai/docs/gladia.md)
* `context` is new. A sentence or two describing the call, supported by [AssemblyAI](https://www.bolna.ai/docs/assemblyai.md), [Soniox](https://www.bolna.ai/docs/soniox.md) and [Sarvam](https://www.bolna.ai/docs/sarvam-transcriber.md)

"I am calling about my Plivo and Exotel setup on Bolna" transcribes as "clivo and exodel setup on valna" unbiased, and correctly with those three names in `keywords`.

Per-term weights (`Bolna:5`) reach the engines that support them and are stripped for the rest. Fields a provider cannot use are shown disabled rather than hidden.

[Keywords and context](https://www.bolna.ai/docs/customizations/asr-keywords-and-context.md) · [Audio tab](https://www.bolna.ai/docs/agent-setup/audio-tab.md) · [Create Agent API](https://www.bolna.ai/docs/api-reference/agent/v2/create.md)

**14th September, 2026**

## 📘 Create Agent API reference now covers every provider

The [Create Agent API](https://www.bolna.ai/docs/api-reference/agent/v2/create.md) reference documented a fraction of what the API actually accepts — two transcribers and four synthesizers. It now lists the full set, with the exact `provider` and `model` values each one takes:

* **11 transcribers** — Deepgram (including Flux), Sarvam, OpenAI, Azure, ElevenLabs, AssemblyAI, Gladia, Smallest, Soniox, Gemini and Google
* **12 synthesizers** — ElevenLabs, Cartesia, Sarvam, Smallest, Deepgram, Polly, Azure, Rime, Maya, Kalpa, OpenAI and Gemini
* **18 accepted LLM provider values**, including the LiteLLM-routed ones that have no reference page

Several corrections are worth knowing if you build agents through the API:

* Sarvam transcription takes a plain language code — send `"language": "hi"`, not `"hi-IN"`, which is rejected
* `cartesia`, `sarvam`, `smallest`, `rime`, `openai` and `polly` require a `language` key inside `provider_config`
* Two provider values don't match their product names: the AssemblyAI transcriber is `assembly`, and the Azure synthesizer is `azuretts`
* `keywords` is read by Deepgram and ElevenLabs only, and a `word:boost` suffix is stripped before storage — send plain terms
* `POST /v2/agent` returns a `version_id` alongside `agent_id` and `state`

The ElevenLabs voice used throughout the API examples had been retired and failed agent creation; every example now uses a voice from the live catalogue.

[Create Agent API](https://www.bolna.ai/docs/api-reference/agent/v2/create.md) · [Audio tab](https://www.bolna.ai/docs/agent-setup/audio-tab.md) · [Choosing providers](https://www.bolna.ai/docs/concepts/choosing-providers.md)

**9th September, 2026**

## ✨ Edit your prompt by chatting with AI

The Agent Tab has a new **AI edit** button above the prompt. Describe the change you want — "ask for the order number first", "shorten the closing script" — and you get a proposed rewrite as a diff to read before anything touches your prompt.

* **Approve edit** or **Discard** each proposal, then keep the conversation going for the next change
* Reopening the panel resumes the conversation for that agent and language
* **Revert AI edit change** puts the prompt back to how it was when the session started
* Free during beta

Approving saves the prompt; click **Save agent** for it to be used on calls.

📘 [AI Edit in the Agent Tab](https://www.bolna.ai/docs/agent-setup/agent-tab.md#ai-edit)

**4th September, 2026**

## Extraction categories API

Extraction categories are now first-class API objects. A category is the set of dispositions evaluated together in a single LLM pass — one category means one LLM call per conversation — and the category owns the model used for that pass.

New endpoints:

* `POST /agent/{agent_id}/extraction-categories` — create a category (name + model) and attach it to an agent
* `GET /agent/{agent_id}/extraction-categories` — list an agent's categories with their dispositions
* `PATCH /extraction-categories/{category_id}` — rename a category or change its model; renames propagate to all its dispositions
* `DELETE /extraction-categories/{category_id}` — delete a category and all of its dispositions

The disposition endpoints accept `category_id` (preferred) alongside the existing `category` name — a name that does not match one of the agent's categories creates a fresh category — and every disposition response includes `category_id`. Move a disposition between categories by updating it with a new `category_id`; a category emptied by a move or delete is removed automatically.

## Call summary toggle

* Call summaries are an agent-level toggle: `call_summary_enabled` (boolean, off by default) on the agent create and update APIs and in agent responses. When on, a platform summary pass runs after each call and writes the summary to the execution's `summary` field and to `extracted_data` under `General > Call Summary` with only a `subjective` value; agents with the toggle off produce no call summary.

[Extraction Categories API](https://www.bolna.ai/docs/api-reference/extraction-categories/overview) · [Dispositions API](https://www.bolna.ai/docs/api-reference/dispositions/overview) · [Using Extractions](https://www.bolna.ai/docs/prompting/using-extractions)

**3rd September, 2026**

## Kalpa Labs joins Bolna as a new voice synthesizer

[Kalpa Labs](https://www.kalpalabs.ai/) is now available as a text-to-speech provider. Its `kalpa-tts-multilingual-beta-v0.1` model speaks English, Hindi, and code-switched Hinglish from a single model, with no language parameter to set. An English-only `kalpa-tts-beta-v0.1` model is also available.

* Runs over a persistent WebSocket, so model output is spoken as it streams in rather than in fixed chunks
* Named voices from Kalpa's catalog, addressed by name or voice id
* Supports both telephony (mu-law) and web (native 24 kHz) audio

[Kalpa Labs voice provider docs](https://www.bolna.ai/docs/kalpa.md)

**3rd September, 2026**

## 📦 Migration guide: moving off legacy extraction fields

Custom Analytics (`custom_extractions`), Agent Extraction (`agent_extraction`), and flat `extracted_data` keys are being retired on **18th September, 2026** in favor of Extractions. A new guide walks through what changes in the payload, how to rebuild each legacy feature, and how to verify a migration against real transcripts before switching off the old read path.

📘 [Migrating to Extractions](https://www.bolna.ai/docs/migrating-to-extractions/overview)

**2nd September, 2026**

## 🛒 Bolna is now on AWS Marketplace

You can now buy Bolna directly through [AWS Marketplace](https://aws.amazon.com/marketplace/pp/prodview-b2zrltwmqdxey), with Pilot and Enterprise contract tiers available as monthly or annual terms. Procuring this way lets you draw down your existing AWS committed spend and consolidate billing onto your AWS invoice.

An "AWS Marketplace" tile is also now available on the [Integrations page](https://platform.bolna.ai/providers) in your dashboard, linking straight to the listing.

📘 [Buy Bolna on AWS Marketplace](https://www.bolna.ai/docs/enterprise/aws-marketplace.md)

**1st September, 2026**

## 🌐 More accurate language switching for multilingual agents

If your voice agent speaks more than one language, it's now much better at telling when a caller has *actually* switched languages, instead of reacting to a single stray word.

**Before:** one borrowed word — like an English word inside a Hindi sentence — could make the agent switch languages by mistake.

**Now:**

* The agent only switches when the caller speaks a full sentence in another language, or clearly asks for one by name.
* Everyday things like "okay," a phone number, or an OTP no longer count as a language change, even mid-sentence.
* If the agent misreads a word, it recovers on the caller's next turn instead of staying stuck in the wrong language.

This works automatically for every multilingual agent — no setup changes needed.

📘 [How Language Switching Works](https://www.bolna.ai/docs/customizations/language-switching-behavior.md)


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
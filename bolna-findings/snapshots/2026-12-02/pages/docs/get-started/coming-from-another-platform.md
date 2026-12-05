> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Moving to Bolna from another voice AI platform

> Map assistants, phone numbers, tools, call logs and webhooks from another platform onto Bolna's agents, executions and extractions, and port an agent.

If you have already built a voice agent elsewhere, most of what you know transfers. The vocabulary changes and a few things sit in different places.

> [!TIP]
>
> Moving from **ElevenLabs**, **Vapi**, **LiveKit**, or **Pipecat**? Use the automated [Migration Kit](https://www.bolna.ai/docs/migrate/overview.md) (`npx @bolna/migrate`), coding agent skill, or MCP tools to preview and migrate your agents, workflows, tools, knowledge bases, dispositions, and SIP trunks. See the platform guides for [ElevenLabs](https://www.bolna.ai/docs/migrate/elevenlabs.md), [Vapi](https://www.bolna.ai/docs/migrate/vapi.md), [LiveKit](https://www.bolna.ai/docs/migrate/livekit.md), and [Pipecat](https://www.bolna.ai/docs/migrate/pipecat.md).

## Terminology mapping

| What you probably call it | On Bolna | Where |
| - | - | - |
| Assistant / bot | **Agent** | [Agent builder overview](https://www.bolna.ai/docs/agent-setup/overview) |
| System prompt | **Prompt** on the Agent tab | [Write the prompt and greeting](https://www.bolna.ai/docs/agent-setup/agent-tab.md) |
| First message | **Welcome message** | [Write the prompt and greeting](https://www.bolna.ai/docs/agent-setup/agent-tab.md) |
| STT / LLM / TTS provider selection | **Transcription, Intelligence, Voice** settings | [Choose an LLM](https://www.bolna.ai/docs/agent-setup/llm-tab.md), [Choose voice and language](https://www.bolna.ai/docs/agent-setup/audio-tab.md) |
| Function / tool | **Tool** | [How tool calling works](https://www.bolna.ai/docs/tool-calling/introduction) |
| Call log / call record | **Execution** | [Call history](https://www.bolna.ai/docs/agent-setup/call-history), [Get execution API](https://www.bolna.ai/docs/api-reference/executions/get_execution.md) |
| Structured data / post-call analysis | **Extractions** | [Extract data from conversations](https://www.bolna.ai/docs/prompting/using-extractions) |
| End-of-call report webhook | **Webhook on the Extractions tab** | [Get results with webhooks](https://www.bolna.ai/docs/post-call/polling-call-status-webhooks) |
| Campaign / broadcast | **Batch** | [Call a contact list in bulk](https://www.bolna.ai/docs/outbound/batch-calling.md) |
| Squad / multi-agent flow | **Graph agent** | [Graph agents overview](https://www.bolna.ai/docs/graph-agent/introduction) |
| Bring-your-own-carrier / BYOC | **BYOT — bring your own telephony or SIP trunk** | [Choose a telephony setup](https://www.bolna.ai/docs/supported-telephony-providers), [SIP trunks](https://www.bolna.ai/docs/sip-trunking/overview) |

***

## Differences worth knowing before you port anything

> [card] Wait for `completed`, not the disconnect event
>
> `call-disconnected` fires the moment the line drops, before duration, cost, recording and extracted data are populated. The `completed` status arrives a few seconds later with everything filled in. See [Call statuses](https://www.bolna.ai/docs/post-call/list-phone-call-status.md).

> [card] Keys are per workspace, not per agent
>
> Provider credentials are added once under [Connect provider credentials](https://www.bolna.ai/docs/providers.md) and reused across agents.

> [card] Telephony is a choice, not a default
>
> You can buy a number from Bolna, connect Twilio, Plivo, Exotel or Vobiz, or connect your own carrier over a [SIP trunk](https://www.bolna.ai/docs/sip-trunking/overview). India-specific paths (140/160-series numbers, DLT) are documented separately.

> [card] Indian languages are first-class
>
> Per-language transcription and voice providers are configurable on one agent — see [Set up a multilingual agent](https://www.bolna.ai/docs/customizations/multilingual-languages-support).

***

## Porting an agent

**1. Recreate the agent**

Paste your existing system prompt into the Agent tab, or send it to [`POST /v2/agent`](https://www.bolna.ai/docs/api-reference/agent/v2/create). Start with the [preferred models](https://www.bolna.ai/docs/pricing/preferred-models.md) rather than matching your old provider exactly — swap later if quality demands it.

**2. Re-declare your tools**

Tools are declared per agent on the [Tools tab](https://www.bolna.ai/docs/agent-setup/tools-tab.md). Call transfer and calendar actions are built in; anything else is a [custom API call](https://www.bolna.ai/docs/tool-calling/custom-function-calls).

**3. Point your number at Bolna**

Either [buy a number](https://www.bolna.ai/docs/buying-phone-numbers) or connect the account or trunk your number already lives on.

**4. Re-point your webhook**

Set the webhook URL on the [Extractions tab](https://www.bolna.ai/docs/agent-setup/analytics-tab.md) and whitelist Bolna's three source IPs — see [Get results with webhooks](https://www.bolna.ai/docs/post-call/polling-call-status-webhooks).

**5. Compare on real calls**

Run the same 20 calls through both systems before switching traffic. [Test before you call real customers](https://www.bolna.ai/docs/production/test-before-calling-customers.md) covers what to check.

> [!TIP]
>
> Migrating a large agent estate? Write it once against the [API](https://www.bolna.ai/docs/api-reference/introduction.md) or drive it from the [CLI](https://www.bolna.ai/docs/cli/introduction.md) rather than rebuilding by hand in the dashboard.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
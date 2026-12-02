> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Bolna AI Updates for November, 2026

> November 2026 Bolna changelog: graph agents that route on decision models (Jev, GPT-6 Luna Decisions, Gemini Decision 1), pay for any top-up or pilot in INR with UPI, Indian cards or netbanking, top up any amount up to $5,000, and see your preferred models from the Add Funds dialog. Also API key authentication for recording URLs from the week of 30 November, agent versions you can save, test on real calls and make live, with A/B tests across versions on batches and workflow agent nodes, and executions filtered by version. New models: Chinese (Mandarin) agents, gpt-5.6-luna on AWS Bedrock in India, Sarvam 105B Chat and the Soniox v6 transcriber. Plus extra request params for custom TTS voices, clone strength for ElevenLabs v4 Turbo voice clones, Call History by workflow campaign, a voicemail filter, and extraction results on the Debugging page.

**28th November, 2026**

## Route graph agents on decision models

A graph agent can now pick its transitions with a decision model instead of a routing LLM. In one call it scores every edge against the conversation and returns the chosen edge with a confidence.

* **Models:** Jev, GPT-6 Luna Decisions and Gemini Decision 1, under **Routing model & provider** in the graph editor's LLM settings, or `routing_provider` `typesafe`, `openai-decisions` or `gemini-decisions` in the API
* **Edge parameters:** filled by the platform routing LLM once the decision model has picked the edge
* **Pricing:** per input token, from \$0.042 per 1M for Jev; no output charge
* **Reasoning routers:** routers on GPT-5.1 and later through OpenAI now reason at `low` by default, so they weigh the conversation before they commit to an edge
* **Bolna-hosted models:** routing writes its reasoning before it picks the transition

[Decision-model routing](https://www.bolna.ai/docs/graph-agent/decision-models.md) · [Graph agent settings](https://www.bolna.ai/docs/graph-agent/settings.md#routing)

**27th November, 2026**

## Pay in INR, top up any amount

Every payment on Bolna can now be made in rupees. Click the **+** next to your wallet balance, switch **Add Funds** to **INR** and pay for a top-up or a pilot with UPI, Indian cards or netbanking. The same dialog also lets you add exactly the amount you need, pick a pilot, or talk to us about enterprise pricing.

* **Pay in INR:** prices show in ₹ at the day's exchange rate plus 18% GST, and checkout runs on Razorpay. Your wallet is credited the dollar amount you picked
* **GST invoices:** choose your billing state, or tick **Add GSTIN to claim input tax credit** and add your GSTIN, legal company name and billing address
* **Pay as you go:** top up any whole-dollar amount from \$10 to \$5,000 with the slider or by typing it
* **Pilot plan:** for new users. **Starter pilot** is \$300 for 6,500 min and **Support pilot** is \$500 for 12,000 min, both with a month of guided support
* **Enterprise:** custom pricing for volume, support and SLAs, one click from **Book a meeting**
* **Preferred models:** the inline **Preferred models** link shows which models the per-minute rate covers
* **Direct link:** [platform.bolna.ai/checkout/pilot](https://platform.bolna.ai/checkout/pilot) opens Add Funds straight on the Pilot plan

[Pay in INR](https://www.bolna.ai/docs/pricing/call-pricing.md#pay-in-inr) · [Pilot plan](https://www.bolna.ai/docs/pricing/pilot-plan.md) · [Preferred models](https://www.bolna.ai/docs/pricing/preferred-models.md)

**24th November, 2026**

## API key authentication for recording URLs

Starting early in the week of **30 November, 2026**, API key authentication will be mandatory for `/recordings/{recording_type}/{execution_id}`.

* All requests to this endpoint will require a valid API key
* The endpoint URL will remain unchanged
* Unauthenticated requests will be rejected once enforcement begins

**What to do:** if you fetch call recordings from this endpoint, include your Bolna API key with each request. Make the change now to avoid any disruption when enforcement begins.

**17th November, 2026**

## Clone strength for ElevenLabs v4 Turbo

Tune how closely a professional voice clone on `eleven_v4_turbo` follows its recordings.

* **Advanced settings** in the **Languages** tab shows a **Clone Strength** slider for v4 Turbo voices, from 0 to 1. ElevenLabs recommends 0
* Through the API, set `clone_strength` in the ElevenLabs `provider_config`
* Until you set it, calls use the strength saved on the voice in ElevenLabs, so existing agents sound the same
* It only affects professional voice clones fine-tuned for v4. Other voices ignore it

[ElevenLabs](https://www.bolna.ai/docs/elevenlabs-voice.md#eleven-v3-and-v4-turbo-settings) · [Voice & language](https://www.bolna.ai/docs/agent-setup/audio-tab.md#voice-tuning-parameters)

**16th November, 2026**

## A/B test agent versions in workflows

A workflow agent node can split its calls across saved versions of its agent, so you can try a new version on real calls and compare it with the one you run today.

* Turn on **A/B test versions** in the agent node's **A/B test** section, pick two or more versions of the agent and give each a whole-number weight, totalling 100. Through the API, set `config.version_split` on the agent node
* **Keep each contact on one version**, on by default, gives a contact the same version on retries and repeat visits
* Every agent node records the version a call ran on as `call.agent_version_id` and `call.agent_version_name`, so later nodes can branch on it, and the execution webhook's trail carries both
* The campaign page compares the versions: calls, completed calls, average call length and journey outcomes. `GET /workflow-campaigns/{campaign_id}/ab-tests` returns the same numbers
* Edits saved into a version reach the test right away. Deleting a version returns `409` while a workflow call that has been accepted but hasn't connected yet is waiting on it. After a version is deleted, new calls on its arm run the live version, and publish is blocked with `unknown_agent_version` until the node is fixed
* **MCP server:** `list_agent_versions` lists the version ids an A/B test takes, and `get_workflow_campaign_ab_tests` returns the comparison

[A/B test agent versions](https://www.bolna.ai/docs/workflows/ab-testing.md) · [Campaign A/B tests API](https://www.bolna.ai/docs/api-reference/workflow-campaigns/ab-tests.md)

**16th November, 2026**

## Extraction tab on the Debugging page

The **Extraction** tab on the [Debugging](https://www.bolna.ai/docs/troubleshooting/debugging-runbook.md) page now shows your extraction results for every call, field by field, so you can see why a field got its value.

* **Grouped by category,** with the model that ran each one
* **For each field:** the value, the model's confidence, and a message when the value doesn't match the format you set
* **Expand a field** to read the model's reasoning, the allowed values with the one it chose, and the prompt it used
* **Scoped to your account:** you see results for your own calls and your organization's, within the sub-account you're in

[Read the Extraction tab](https://www.bolna.ai/docs/troubleshooting/debugging-runbook.md#extraction-tab) · [Extractions](https://www.bolna.ai/docs/prompting/using-extractions)

**14th November, 2026**

## A/B test agent versions on a batch

Split a batch's calls across two to four [agent versions](https://www.bolna.ai/docs/agent-setup/agent-versions.md) to compare them on real calls.

* `POST /batches` takes an optional `version_split`, such as `{"arms": [{"agent_version_id": "...", "weight": 50}, ...]}`, with weights adding up to 100
* Each contact is assigned a version when the batch is created, and retries keep it. Calls outside the batch keep using the live version
* Batches return their split as `version_split`
* In the dashboard, turn on **A/B test versions** when you upload a batch

[Create batch](https://www.bolna.ai/docs/api-reference/batches/create.md#split-a-batch-across-agent-versions) · [Test agent versions against each other](https://www.bolna.ai/docs/outbound/batch-calling.md#test-agent-versions-against-each-other) · [A/B test agent versions](https://www.bolna.ai/docs/agents/ab-testing.md)

**14th November, 2026**

## Filter agent executions by version

See which calls each [agent version](https://www.bolna.ai/docs/api-reference/agent/v2/versions/overview) handled.

* `GET /v2/agent/{agent_id}/executions` takes an optional `agent_version_id` to return only the calls that ran on that version
* Each execution returns the `agent_version_id` it ran on

[Get agent executions](https://www.bolna.ai/docs/api-reference/executions/get_executions.md#filter-by-agent-version) · [A/B test agent versions](https://www.bolna.ai/docs/agents/ab-testing.md)

**5th November, 2026**

## Agent versions API

Save changes to an agent as a new version, test it on real calls, and make it live when it's ready. Live calls don't change until you do.

* `POST /v2/agent/{agent_id}/versions` saves a configuration as a new version without making it live, with the same body as `PUT /v2/agent/{agent_id}`
* `PUT /v2/agent/{agent_id}/versions/{agent_version_id}` saves edits into a version that isn't live
* `PATCH` renames a version, `DELETE` deletes one that isn't live, and `POST .../set_current` makes one live or rolls back
* `GET /v2/agent/{agent_id}/versions` lists the versions, with the live one marked `is_current`
* `POST /call` takes an optional `agent_version_id` to run the call on that version instead of the live one
* Saving the agent with `PUT /v2/agent/{agent_id}` keeps the live version's name, so routine edits don't add versions

[Agent versions](https://www.bolna.ai/docs/api-reference/agent/v2/versions/overview) · [Call a specific agent version](https://www.bolna.ai/docs/api-reference/calls/make.md#call-a-specific-agent-version) · [A/B test agent versions](https://www.bolna.ai/docs/agents/ab-testing.md)

**5th November, 2026**

## Chinese (Mandarin) agents

Agents can now run in Chinese (Mandarin), language code `zh`.

* Pick **Chinese** as the agent's language, or set `"language": "zh"` on the transcriber through the API
* Transcribers: Deepgram `nova-3`, ElevenLabs Scribe v2 Realtime, Soniox v6, Azure, and AssemblyAI `universal-3-5-pro` and `universal-3-6-pro`
* Voices: ElevenLabs, Cartesia and Soniox

[Supported languages](https://www.bolna.ai/docs/customizations/supported-languages#chinese-mandarin)

**5th November, 2026**

## gpt-5.6-luna on AWS Bedrock, in India

**AWS Bedrock** is now an LLM provider, starting with OpenAI's **gpt-5.6-luna** served from AWS's India region. LLM requests and their data stay in India.

* Pick **bedrock** on the agent's Intelligence tab, or set `provider: "bedrock"` and `model: "bedrock/gpt-5.6-luna"` in `llm_config`
* Runs on Bolna's AWS account, so there is no key to connect
* Counts toward [Indian server routing](https://www.bolna.ai/docs/enterprise/indian-server-configuration.md), and graph nodes can switch to it

[AWS Bedrock](https://www.bolna.ai/docs/bedrock-llm.md)

**5th November, 2026**

## Sarvam LLM

Sarvam is now an LLM provider, with **Sarvam 105B Chat** (`sarvam-105b-conversations`), Sarvam's conversational model for Indian-language voice agents.

* Pick **Sarvam** on the agent's Intelligence tab, or set `provider: "sarvam"` and `model: "sarvam-105b-conversations"` in `llm_config`
* 10 Indian languages and English, in native script, romanized or code-mixed
* 32K context window, covering the prompt, history, tools and reply

[Sarvam LLM](https://www.bolna.ai/docs/sarvam-llm.md)

**3rd November, 2026**

## Extra request params for custom TTS

Agents using a [custom TTS](https://www.bolna.ai/docs/custom-tts.md) voice can now send your server any extra request fields it supports on every speech request, such as a speaking speed, a language or delivery instructions:

```json theme={"system"}
"extra_body": {
  "speed": 1.2,
  "language": "English",
  "instructions": "Speak calmly and warmly."
}
```

* Set per agent under the voice's **Advanced settings → Extra request params**, with an example button, or as `provider_config.extra_body` over the API
* Sent on every speech request to your server, including the welcome message, which is rendered again when the params change
* Picking a different voice clears them, since another voice can point to another server
* Saving is refused for fields Bolna controls: `model`, `voice`, `input`, `response_format` and `stream_format`

[Extra request params](https://www.bolna.ai/docs/custom-tts.md#extra-request-params)

## Soniox v6 transcriber

Soniox's newest real-time model, `stt-rt-v6`, is now available as a transcriber.

* Pick **Soniox v6** as the transcriber in the agent's **Languages** tab, or set `"provider": "soniox"` and `"model": "stt-rt-v6"` through the API
* The same 11 languages as Soniox v5 (English, English (India), Hindi, Bengali, Tamil, Telugu, Gujarati, Kannada, Malayalam, Marathi and Punjabi), plus the multilingual option
* Keywords and context work as they do on Soniox v5
* Agents on Soniox v5 are unchanged

[Soniox](https://www.bolna.ai/docs/soniox.md)

**2nd November, 2026**

## Call History by workflow campaign

Call History can now show every call a workflow campaign placed, across all of the campaign's agents, and download them as one report.

* Pick a campaign from the **Campaign** picker beside the agent picker. The table adds an **Agent** column, and the agent picker narrows the view to one agent
* The view opens on the whole campaign. A date range narrows it, and clearing the range shows the whole campaign again
* **Download Records** exports the campaign's calls in the same CSV format as an agent's. Large exports are built in the background and emailed to you, as they are for an agent
* The metric cards are hidden for a campaign, and the batch picker and **Stop Queued Calls** are disabled

## Voicemail filter

* `answered_by_voice_mail=false` on [Get agent executions](https://www.bolna.ai/docs/api-reference/executions/get_executions.md) now returns every call that voicemail didn't answer, including calls where voicemail detection recorded no result, as Call History already does. Before, it returned only calls explicitly marked `false`, which left out most calls
* **Download Records** now works with the **Voice mail** filter applied, and follows the same rule

[Call history](https://www.bolna.ai/docs/agent-setup/call-history) · [Workflow campaigns](https://www.bolna.ai/docs/workflows/campaigns.md) · [Get agent executions](https://www.bolna.ai/docs/api-reference/executions/get_executions.md)


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
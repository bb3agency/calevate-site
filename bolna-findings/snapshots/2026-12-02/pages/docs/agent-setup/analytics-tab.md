> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Set up webhooks and post-call extractions

> Configure webhooks, call summaries, and extractions for Bolna Voice AI. Push data to your CRM from every call.

## What is the Extractions tab?

The Extractions Tab is where you configure webhooks for real-time data and post-call processing tasks. Automatically summarize conversations, extract structured data, and push execution data to your systems.

![Extractions Tab in Agent Studio showing a Webhook Configuration card with a Webhook URL field, an Add headers toggle, a Trigger on statuses selector and a Send test button, above an Extractions card with Extraction Library and Test buttons, a Call Summary toggle, a Lead Qualification category running GPT 4.1 Mini and a New Category button](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/extractions/extractions-tab.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=588754bdd259b0f7353643c7a9cee08e)

Extractions Tab with the Webhook Configuration and Extractions cards

***

## Configuration options

### Push execution data to webhook

> [!WARNING]
>
> **Don't miss real-time updates!** Configure a webhook to receive all execution data as calls happen — essential for CRM integrations and live dashboards.

Enter your webhook URL to automatically receive all execution data for this agent.

Use **Trigger on statuses** to choose which execution statuses send the webhook. Leave it empty to receive every status.

Turn on **Add headers** to send custom headers (for example an auth token) with every webhook request, and click **Send test** to post a sample `completed` payload to your endpoint before going live.

![Webhook Configuration card with a Webhook URL field, a See all events link, an Add headers toggle, a Trigger on statuses selector set to All statuses (default) and a Send test button](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/extractions/webhook-configuration.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=498c2b6195cd784d4d608c75c61dad0c)

Webhook Configuration card with Add headers and Send test

> [!TIP]
>
> Click **[See all events](https://www.bolna.ai/docs/post-call/polling-call-status-webhooks)** to view the complete list of webhook event types you can receive.

***

### Call summary

> [!NOTE]
>
> Automatically generate a summary of every conversation. Great for quick review and logging.

Toggle on to populate the top-level `summary` field on every execution.

***

### Extractions

Create custom extraction templates organized by categories to automatically capture structured data from call transcripts.

![Extractions card with Extraction Library and Test buttons, a Call Summary toggle switched on, a Lead Qualification category with a GPT 4.1 Mini model selector and an Add Extraction button, a Lead Quality extraction row with edit and delete icons, and a New Category button](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/extractions/analytics-tab-extractions.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=e43972221efa0be18c2aafa2b16f476f)

Extractions card with a category and one extraction template

![New Extraction in Lead Qualification modal with Name and Extraction Prompt fields, Free Text and Pre-defined answer type checkboxes, and two Possible Answers rows hot\_lead and not\_qualified each with a condition, plus Cancel and Save Extraction buttons](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/extractions/new-extraction.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=536be758d4edaae709f51588478d4165)

New extraction form with pre-defined answers

**Extractions** allow you to automatically capture structured data from call transcripts. Organize extractions into categories and define custom questions to extract specific information like lead quality, appointment details, customer sentiment, and more.

#### Key features

**Categories** - Organize related extractions together (e.g., "Agent Handover", "Visit Details", "Lead Qualification")

**Extraction Templates** - Define what data to capture with:

* **Name** - Descriptive identifier (e.g., "Call Outcome", "Customer Sentiment")
* **Extraction Prompt** - Instructions guiding the LLM on what to extract
* **Answer Type** - Free Text (open-ended), Pre-defined (categorical options), or both

**Model** - Set per category, not per extraction: every extraction in a category runs in one LLM pass on the model you pick (default: GPT 4.1 Mini)

**Extraction Library** - Reuse an extraction you already built in another agent (**My Extractions**) or start from a ready-made template (**Library**)

**Testing** - Validate extractions against sample or real transcripts before production deployment

![Test Extractions side panel with Sales Call, Support Call and Appointment sample transcript buttons, Paste and Import tabs above a transcript text area, an Override LLM model for test run checkbox and a Run Test button](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/extractions/test-extractions.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=94e3684f0306df322009588f8020a0d7)

Test Extractions panel with a sample transcript loaded

#### Common extraction categories

> [card] Agent handover
>
> Detect when calls need human intervention

> [card] Lead qualification
>
> Extract budget, timeline, decision-maker info

> [card] Visit details
>
> Capture appointment times, dates, confirmation status

> [card] Customer sentiment
>
> Analyze satisfaction levels and feedback

> [!NOTE]
>
> Learn how to create and manage extraction templates, configure answer types, and test extractions in the [Using Extractions](https://www.bolna.ai/docs/prompting/using-extractions) guide.

***

## Use cases

> [card] CRM updates
>
> Automatically update customer records after calls

> [card] Lead scoring
>
> Extract qualification data from sales calls

> [card] Compliance logging
>
> Capture required data points for regulations

> [card] Performance tracking
>
> Analyze conversation outcomes and metrics

***

## Next steps

> [card] [Inbound calling](https://www.bolna.ai/docs/agent-setup/inbound-tab.md)
>
> Configure inbound call settings

> [card] [Tools tab](https://www.bolna.ai/docs/agent-setup/tools-tab.md)
>
> Add function tools and APIs

> [card] [Call history](https://www.bolna.ai/docs/agent-setup/call-history)
>
> View call logs and transcripts

> [card] [Webhooks guide](https://www.bolna.ai/docs/post-call/polling-call-status-webhooks)
>
> Learn about webhook events


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
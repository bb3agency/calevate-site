> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Receive Bolna voice AI call updates

> Receive real-time call status updates from Bolna Voice AI using webhooks. Automate workflows, update CRM, and sync data with your systems.

## What are webhooks?

Webhooks allow you to receive real-time call data from Bolna as call status updates happen. When a call status changes, Bolna sends an HTTP POST request to your server with the execution data.

![Webhook Configuration card with a Webhook URL field, a See all events link, an Add headers toggle, a Trigger on statuses selector set to All statuses (default) and a Send test button](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/extractions/webhook-configuration.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=498c2b6195cd784d4d608c75c61dad0c)

Webhook Configuration card in the Extractions Tab

***

## Setting up webhooks

**1. Go to Extractions Tab**

Open your agent and navigate to the **[Extractions Tab](https://www.bolna.ai/docs/agent-setup/analytics-tab.md)**.

**2. Enter Webhook URL**

In the **Webhook Configuration** card, enter your endpoint URL in the **Webhook URL** field. Optionally use **Trigger on statuses** to limit which statuses are sent, turn on **Add headers** to attach custom headers, and click **Send test** to post a sample `completed` payload.

**3. Save Agent**

Click **Save agent** to activate the webhook.

> [!WARNING]
>
> **Your webhook endpoint must be publicly accessible** and able to receive HTTP POST requests. Bolna will POST data to this URL as call status updates.

***

## IP whitelist

> [!NOTE]
>
> Webhooks are sent from the following IP addresses. **Whitelist all three** on your server to ensure you receive all webhook events.

```
13.203.39.153
13.126.9.249
13.202.133.53
```

***

## Webhook payload

> [!WARNING]
>
> The webhook payload is the **same structure as the Raw Call Data** you see in [Call History](https://www.bolna.ai/docs/agent-setup/call-history). It matches the [Get Execution API](https://www.bolna.ai/docs/api-reference/executions/get_execution.md) response format. See the [execution payload reference](https://www.bolna.ai/docs/post-call/execution-payload.md) for what each field means.

As call status updates (scheduled → queued → in-progress → completed), Bolna sends POST requests to your webhook with the current execution data.

> [!TIP]
>
> Test your webhook integration using [webhook.site](https://webhook.site) before implementing a production server.

***

## Check delivery health

Bolna records whether each delivery reached your endpoint. Open **Analytics** under **Monitor** and switch the view to **Webhook delivery** to see the delivered and failed counts for the last 14 days across all agents, or click **Delivery health** on an agent's Webhook Configuration card for that agent. Failed deliveries download as a CSV.

> [card] [Webhook delivery health](https://www.bolna.ai/docs/post-call/webhook-delivery-health.md)
>
> See which webhook deliveries failed and why

***

## Pre-call webhooks

The same payload shape is reused for **pre-call webhooks** — notifications fired by a [custom function tool](https://www.bolna.ai/docs/tool-calling/pre-call-webhooks.md) or the [Transfer Call tool](https://www.bolna.ai/docs/tool-calling/transfer-calls.md#pre-call-webhook) *before* the tool runs (for example, to send a transfer reason before a call is transferred).

> [!WARNING]
>
> If a tool sets a `pre_call_webhook_param` without its own `pre_call_webhook_url`, the pre-call webhook is sent to **this agent-level Webhook URL**. The endpoint you configure here may therefore receive in-progress pre-call webhooks in addition to your post-call execution webhooks. Distinguish them by the `in-progress` `status` and the extra fields from the tool's `pre_call_webhook_param`.

Learn more in the [Pre-call Webhooks](https://www.bolna.ai/docs/tool-calling/pre-call-webhooks.md) guide, or the [Transfer Call](https://www.bolna.ai/docs/tool-calling/transfer-calls.md#pre-call-webhook) guide.

***

## Use cases

> [card] CRM integration
>
> Automatically update customer records after each call

> [card] Real-time dashboards
>
> Build live dashboards with call metrics and analytics

> [card] Workflow automation
>
> Trigger actions based on call outcomes

> [card] Data logging
>
> Log all call data to your preferred storage system

***

## Call statuses

> [card] [View all call statuses](https://www.bolna.ai/docs/post-call/list-phone-call-status.md)
>
> Learn about all valid call status types in Bolna Voice AI

***

## Next steps

> [card] [Extractions tab](https://www.bolna.ai/docs/agent-setup/analytics-tab.md)
>
> Configure extractions and the call summary

> [card] [Call history](https://www.bolna.ai/docs/agent-setup/call-history)
>
> View raw call data and recordings

> [card] [Get execution API](https://www.bolna.ai/docs/api-reference/executions/get_execution.md)
>
> Understand the execution data structure

> [card] [Batch calling](https://www.bolna.ai/docs/outbound/batch-calling.md)
>
> Automate outbound calling campaigns


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
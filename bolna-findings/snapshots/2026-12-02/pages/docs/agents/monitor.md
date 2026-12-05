> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Monitor your voice agent

> See what happened on every Bolna Voice AI call: call history, webhooks, the executions API, extractions, call and hangup statuses, and latency metrics.

Every call your agent handles produces an **execution** — a record with the transcript, recording, cost, duration, status and any data extracted from the conversation. Read it in the dashboard, receive it on your server, or pull it over the API.

> [card] [Call history](https://www.bolna.ai/docs/agent-setup/call-history)
>
> Review conversations, recordings, metrics and logs in the dashboard.

> [card] [Webhooks](https://www.bolna.ai/docs/post-call/polling-call-status-webhooks)
>
> Receive call status updates on your server as they happen.

> [card] [Webhook delivery health](https://www.bolna.ai/docs/post-call/webhook-delivery-health.md)
>
> See how many webhook deliveries reached your server, and download the ones that failed.

> [card] [Execution payload](https://www.bolna.ai/docs/post-call/execution-payload.md)
>
> What every field in a call record means: status, transcript, extracted data, cost, usage and latency.

> [card] [Executions API](https://www.bolna.ai/docs/fetch-agent-executions.md)
>
> Fetch one call or every call for an agent over the API.

> [card] [Extractions](https://www.bolna.ai/docs/prompting/using-extractions)
>
> Turn each conversation into structured fields you can act on. [Test them](https://www.bolna.ai/docs/prompting/testing-extractions.md) and read the [output format](https://www.bolna.ai/docs/prompting/extraction-output.md).

> [card] [Reports](https://www.bolna.ai/docs/agent-setup/reports.md)
>
> Export calls as CSV by agent, batch or campaign, and download large exports when they are ready.

> [card] [Call analytics](https://www.bolna.ai/docs/agent-setup/call-analytics.md)
>
> See how many calls complete, how many become conversations, and the best day and hour to call.

> [card] [Latency](https://www.bolna.ai/docs/concepts/latency)
>
> Understand what drives response time and what you can tune.

> [!WARNING]
>
> Wait for the `completed` status before reading cost, duration, recording or extracted data. At `call-disconnected` those fields are still empty.

## Reference

| Page | Use it to |
| - | - |
| [Call statuses](https://www.bolna.ai/docs/post-call/list-phone-call-status.md) | Understand each state a call moves through |
| [Hangup statuses](https://www.bolna.ai/docs/post-call/list-phone-call-hangup-status.md) | Find out why and by whom a call was ended |
| [Latency metrics](https://www.bolna.ai/docs/concepts/call-latencies.md) | Break down where response time is spent on a call |

Workflow runs report separately through the [workflow execution webhook](https://www.bolna.ai/docs/workflows/execution-webhook).

When something looks wrong, start with [troubleshooting](https://www.bolna.ai/docs/troubleshooting/calls-fail-or-drop-early.md).


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
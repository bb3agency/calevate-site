> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Workflow execution APIs overview

> Track and control individual contacts moving through a workflow: node-by-node history, timeline events, and cancellation.

## What are workflow executions?

An execution is one contact's journey through a published workflow version. It is created by the [Run Workflow API](https://www.bolna.ai/docs/api-reference/workflows/run.md) or by starting a [campaign](https://www.bolna.ai/docs/api-reference/workflow-campaigns/overview), and moves through `pending` → `running` → a terminal status (`completed`, `failed`, `cancelled` or `aborted`).

On completion, `termination_reason` carries the label of the end node the contact reached and `outcome` its declared `success` / `failure` / `neutral`.

## Endpoints

```
GET    /workflow-executions/{execution_id}                  Get an execution (poll)
POST   /workflow-executions/{execution_id}:cancel           Cancel an execution
POST   /workflow-executions/{execution_id}/webhook:resend   Resend the execution webhook
```

Every execution also sends one webhook when it finishes — see [Workflow webhooks](https://www.bolna.ai/docs/workflows/execution-webhook).

> [!NOTE]
>
> These are workflow executions, distinct from [call executions](https://www.bolna.ai/docs/api-reference/executions/overview). Each agent node inside a workflow execution produces a regular call execution with its own transcript and recording.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
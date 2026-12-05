> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Batch APIs overview

> Create, schedule, stop and track batches of Bolna voice AI calls with the Batch APIs, or upload a CSV under Deploy → Batches in the dashboard.

> [!NOTE]
>
> Looking for how to **run batches from the platform**? You don't need the API — upload a CSV under **Deploy → Batches** in the dashboard. See [Batch Calling from the dashboard](https://www.bolna.ai/docs/outbound/batch-calling.md#how-to-run-batches-from-the-dashboard).

The pages below cover the Batch API. For the end-to-end walkthrough of both routes — dashboard and API — see the [Batch Calling guide](https://www.bolna.ai/docs/outbound/batch-calling.md).

## Endpoints

```
POST /batches
POST /batches/:batch_id/schedule
POST /batches/:batch_id/stop
GET /batches/:batch_id
GET /batches/:batch_id/executions
GET /batches/:agent_id/all
DELETE /batches/:batch_id
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
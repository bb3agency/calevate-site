> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Auto-retry for failed calls

> Automatically retry Bolna calls that end with statuses like no-answer or busy after a configurable delay, using retry_config, to improve contact rates.

## What is Auto-retry?

Auto-retry automatically reschedules calls that fail to connect. When a call ends with statuses like `no-answer` or `busy`, Bolna retries the call after a configurable delay, improving your overall contact rates without manual intervention.

***

## How to enable Auto-retry

Add the `retry_config` object when making a call via the [Make Call API](https://www.bolna.ai/docs/api-reference/calls/make.md) or [Create Batch API](https://www.bolna.ai/docs/api-reference/batches/create.md).

```bash Single Call theme={"system"}
curl -X POST 'https://api.bolna.ai/call' \
-H 'Authorization: Bearer <api_key>' \
-H 'Content-Type: application/json' \
-d '{
  "agent_id": "your-agent-id",
  "recipient_phone_number": "+1234567890",
  "retry_config": {
    "enabled": true,
    "max_retries": 3,
    "retry_on_statuses": ["no-answer", "busy", "failed"],
    "retry_intervals_minutes": [30, 60, 120]
  }
}'
```

```bash Batch Call theme={"system"}
curl -X POST 'https://api.bolna.ai/batches' \
-H 'Authorization: Bearer <api_key>' \
-F 'agent_id=your-agent-id' \
-F 'file=@contacts.csv' \
-F 'retry_config={"enabled":true,"max_retries":2,"retry_intervals_minutes":[15,30],"prioritize_retries":true}'
```

***

## Configuration options

| Parameter | Type | Default | Description |
| - | - | - | - |
| `enabled` | boolean | `false` | Enable auto-retry |
| `max_retries` | integer | `3` | Maximum retry attempts (1–3) |
| `retry_on_statuses` | array | `["no-answer", "busy", "failed"]` | Statuses that trigger a retry |
| `retry_on_voicemail` | boolean | `false` | Retry if voicemail is detected |
| `retry_intervals_minutes` | array | `[30, 60, 120]` | Delay (in minutes) before each retry attempt |
| `prioritize_retries` | boolean | `false` | Place retries at the front of the dispatch queue once their delay elapses |

### Retry queue priority

By default a retry is queued behind the calls still waiting in its batch, so with a large batch the retry may only dial well after the configured delay has passed.

Set `prioritize_retries: true` to push the retry to the front of the queue as soon as its delay elapses, so it dials ahead of the remaining pending calls:

```json theme={"system"}
{
  "enabled": true,
  "max_retries": 3,
  "retry_intervals_minutes": [15, 30],
  "prioritize_retries": true
}
```

### Supported retry statuses

| Status | Description |
| - | - |
| `no-answer` | Call rang but was not answered |
| `busy` | Line was busy |
| `failed` | Call failed to connect |
| `error` | Technical error occurred |

***

## Monitoring retries via webhook

When auto-retry is configured, your webhook receives retry information with each status update:

```json theme={"system"}
{
  "id": "execution-id",
  "status": "scheduled",
  "retry_count": 1,
  "retry_config": {
    "enabled": true,
    "max_retries": 3
  },
  "retry_history": [
    {
      "attempt": 1,
      "status": "no-answer",
      "termination_reason": "no_answer",
      "hangup_reason": "Call unanswered",
      "hangup_by": "Carrier",
      "hangup_provider_code": 3000,
      "at": "2026-01-26T10:00:00Z"
    }
  ],
  "scheduled_at": "2026-01-26T10:30:00Z"
}
```

Each `retry_history` entry records how that attempt ended: its `status`, its [`termination_reason`](https://www.bolna.ai/docs/post-call/termination-reasons), and the `hangup_reason`, `hangup_by` and `hangup_provider_code` it ended with. A retry reuses the same execution and starts with those hangup fields cleared, so the execution's own `telephony_data` always describes the current attempt.

***

## Best practices

> [card] Conservative intervals
>
> Start with 30+ minute intervals to avoid annoying contacts with rapid retries

> [card] Skip voicemail retries
>
> Keep `retry_on_voicemail: false` (default) to avoid repeated voicemail deposits

> [card] Monitor retry counts
>
> Track `retry_count` in webhooks to measure retry effectiveness over time

> [card] Match urgency
>
> Use 1–2 retries for time-sensitive calls, 3 for lead outreach campaigns

***

## Related features

> [card] [Batch calling](https://www.bolna.ai/docs/outbound/batch-calling.md)
>
> Run campaigns with thousands of contacts

> [card] [Webhooks](https://www.bolna.ai/docs/post-call/polling-call-status-webhooks)
>
> Get real-time call status updates

> [card] [Call details](https://www.bolna.ai/docs/agent-setup/call-history)
>
> View execution history and outcomes


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
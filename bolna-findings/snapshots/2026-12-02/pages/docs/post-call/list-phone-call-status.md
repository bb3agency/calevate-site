> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# List of call statuses in Bolna voice AI

> Understand every call status in Bolna Voice AI, from queued to completed. Track successful, unanswered, and failed call states.

## Introduction

Every Bolna Voice AI conversation carries two key fields throughout its lifecycle:

| Field | Purpose |
| - | - |
| `status` | Real-time status of the conversation |
| `error_message` | Explanatory message for errors or failed calls |

`status` is the call's lifecycle state. To know what happened to the call (answered and how it ended, not answered
and why, or never dialed and why), read `termination_reason`. See [Termination reasons](https://www.bolna.ai/docs/post-call/termination-reasons.md).

***

## Anatomy of a call

The following diagram shows how a call progresses from initiation to completion:

```mermaid theme={"system"}
  flowchart LR
      ringing --> no-answer
      scheduled --> queued --> initiated --> ringing --> in-progress --> call-disconnected --> completed
      ringing --> busy

    style scheduled fill:#e0f8e0,stroke:#2e8b57,stroke-width:2px
    style queued fill:#e0f8e0,stroke:#2e8b57,stroke-width:2px
    style initiated fill:#e0f8e0,stroke:#2e8b57,stroke-width:2px
    style ringing fill:#e0f8e0,stroke:#2e8b57,stroke-width:2px
    style in-progress fill:#e0f8e0,stroke:#2e8b57,stroke-width:2px
    style call-disconnected fill:#e0f8e0,stroke:#2e8b57,stroke-width:2px
    style completed fill:#e0f8e0,stroke:#2e8b57,stroke-width:2px
```

> [!NOTE]
>
> `completed` is the **final** status of every conversation, indicating all post-call processing (recordings, data extraction) is finished.

***

## Call status reference

> [tab] Successful
>
> These statuses appear in chronological order during a normal call flow:
>
> | Status | Description |
> | - | - |
> | `scheduled` | Waiting for its `scheduled_at` time to elapse before being queued |
> | `queued` | Call received by Bolna and queued for processing |
> | `rescheduled` | Call triggered outside allowed hours and automatically rescheduled (requires [call guardrails](https://www.bolna.ai/docs/agent-setup/call-tab.md) configuration) |
> | `initiated` | Call initiated from Bolna's servers |
> | `ringing` | Call is ringing at the destination |
> | `in-progress` | Call answered and conversation is active |
> | `call-disconnected` | Call has been disconnected |
> | `completed` | All post-call processing finished (recordings, data extraction; may take \~2-3 minutes after disconnect) |

> [tab] Unanswered
>
> | Status | Description |
> | - | - |
> | `balance-low` | Insufficient Bolna balance to initiate the call |
> | `busy` | Callee was busy |
> | `no-answer` | Phone rang but callee did not answer |

> [tab] Unsuccessful
>
> | Status | Description |
> | - | - |
> | `canceled` | Call was canceled |
> | `failed` | Call failed to connect |
> | `stopped` | Call stopped by user or due to no telephony provider response |
> | `error` | An error occurred while placing the call |

> [!NOTE]
>
> The payloads for all status events follow the same structure as the [Get Execution API](https://www.bolna.ai/docs/api-reference/executions/get_execution.md) response.

***

## Example payload

> [accordion] Completed call payload with "status", "termination\_reason" and "error\_message"
>
> ```json {7, 8, 9} theme={"system"}
> {
>   "id": 7432382142914,
>   "agent_id": "3c90c3cc-0d44-4b50-8888-8dd25736052a",
>   "batch_id": "d12abbbe-d16d-4c51-b18c-c7d5c3807962",
>   "conversation_duration": 123,
>   "total_cost": 123,
>   "status": "completed",
>   "termination_reason": "call_transferred",
>   "error_message": null,
>   "answered_by_voice_mail": false,
>   "transcript": "<string>",
>   "created_at": "2024-01-23T01:14:37Z",
>   "updated_at": "2024-01-29T18:31:22Z",
>   "usage_breakdown": {
>     "synthesizer_characters": 123,
>     "synthesizer_model": "polly",
>     "transcriber_duration": 123,
>     "transcriber_model": "deepgram",
>     "llm_tokens": 123,
>     "llm_model": {
>       "gpt-3.5-turbo-16k": {
>         "output": 28,
>         "input": 1826
>       },
>       "gpt-3.5-standard-8k": {
>         "output": 20,
>         "input": 1234
>       }
>     }
>   },
>   "telephony_data": {
>     "duration": 42,
>     "to_number": "+10123456789",
>     "from_number": "+1987654007",
>     "recording_url": "https://bolna-call-recordings.s3.us-east-1.amazonaws.com/...",
>     "hosted_telephony": true,
>     "provider_call_id": "CA42fb13614bfcfeccd94cf33befe14s2f",
>     "call_type": "outbound",
>     "provider": "twilio",
>     "ring_duration": 17,
>     "post_dial_delay": 1,
>     "to_number_carrier": "Reliance Jio Infocomm Ltd (RJIL)"
>   },
>   "transfer_call_data": {
>     "provider_call_id": "CA42fb13614bfcfeccd94cf33befe14s2f",
>     "status": "completed",
>     "duration": 42,
>     "cost": 123,
>     "to_number": "+10123456789",
>     "from_number": "+1987654007",
>     "recording_url": "https://bolna-call-recordings.s3.us-east-1.amazonaws.com/...",
>     "hangup_by": "Caller",
>     "hangup_reason": "Normal Hangup",
>     "termination_reason": "user_hung_up"
>   },
>   "batch_run_details": {
>     "status": "completed",
>     "created_at": "2024-01-23T01:14:37Z",
>     "updated_at": "2024-01-29T18:31:22Z",
>     "retried": 0
>   },
>   "extracted_data": {
>     "user_interested": true,
>     "callback_user": false,
>     "address": "42 world lane",
>     "salary_expected": "42 bitcoins"
>   },
>   "context_details": {},
>   "extraction_webhook_status": true
> }
> ```

***

## Related pages

> [card] [Termination reasons](https://www.bolna.ai/docs/post-call/termination-reasons.md)
>
> What happened to the call, in one value

> [card] [Hangup status codes](https://www.bolna.ai/docs/post-call/list-phone-call-hangup-status.md)
>
> Understand who ended the call and why

> [card] [Call latency metrics](https://www.bolna.ai/docs/concepts/call-latencies.md)
>
> Analyze performance across the voice pipeline

> [card] [Get execution API](https://www.bolna.ai/docs/api-reference/executions/get_execution.md)
>
> Retrieve full execution details programmatically


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
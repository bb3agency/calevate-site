> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Calls fail to connect or drop early

> Diagnose Bolna calls that never connect or end too soon using call statuses, termination reasons, balance and guardrail checks, and silence-based termination.

Start from the call's own record. Every execution carries a `status`, and every finished call carries a `termination_reason` — together they identify the cause faster than any amount of re-testing.

**1. Read the status**

Open the call in [Call history](https://www.bolna.ai/docs/agent-setup/call-history), or fetch it with [`GET /executions/{id}`](https://www.bolna.ai/docs/api-reference/executions/get_execution). Match the value against [Call statuses](https://www.bolna.ai/docs/post-call/list-phone-call-status.md).

**2. Read the termination reason**

`termination_reason` says whether the call was answered, not answered, or never dialed, and why. Look the value up in [Termination reasons](https://www.bolna.ai/docs/post-call/termination-reasons.md), which also says what to do about it. For who hung up and the provider's hangup code, see [Hangup codes](https://www.bolna.ai/docs/post-call/list-phone-call-hangup-status.md).

***

## The call never connects

| Status | What it means | What to do |
| - | - | - |
| `balance-low` | Not enough wallet balance to place the call | Top up. Monitor balance before large batches — see [Handle failures and retries at scale](https://www.bolna.ai/docs/production/failures-and-retries-at-scale.md). |
| `rescheduled` | Triggered outside your allowed calling window | Expected behavior if [calling guardrails](https://www.bolna.ai/docs/outbound/calling-guardrails.md) are on. The window is evaluated in the **recipient's** timezone. |
| `no-answer` / `busy` | The far end did not pick up | Not a fault. Enable [auto-retry](https://www.bolna.ai/docs/outbound/auto-retry.md) rather than re-triggering manually. |
| `failed` / `error` | The call could not be placed | Check `error_message`, then the number format (E.164, with country code) and the telephony provider connection. |
| `stopped` | Stopped by a user, or no response from the telephony provider | If you did not stop it, treat it as a provider-side failure and check the provider's own logs. |

> [!NOTE]
>
> A call scheduled through the API must be at least **two minutes** in the future and use a numeric UTC offset such as `+00:00`. A `Z` suffix is rejected. See [Schedule a batch](https://www.bolna.ai/docs/api-reference/batches/schedule.md).

***

## The call connects, then ends too soon

> [card] Silence-based hangup
>
> The agent hangs up after a configured period of silence. If callers are being cut off while thinking, raise that limit — see [End a call automatically](https://www.bolna.ai/docs/outbound/hangup-calls.md).

> [card] Maximum call duration
>
> `call_terminate` caps total call length. Long support calls hitting a short cap look exactly like a drop.

> [card] Voicemail detection
>
> With detection on, a call answered by voicemail is ended deliberately. Check the [Call tab](https://www.bolna.ai/docs/agent-setup/call-tab.md) if legitimate answers are being dropped.

> [card] Carrier disconnect
>
> `termination_reason` of `network_error`, especially in one region, is a routing problem, not an agent problem.

***

## When it is only some calls

Pull a batch of executions with [`GET /v2/agent/{agent_id}/executions`](https://www.bolna.ai/docs/api-reference/executions/get_executions) and group failures by status, destination country and telephony provider. A failure concentrated in one country or one provider is a telephony issue; a failure spread evenly is a configuration issue.

***

## Next steps

> [card] [Call statuses](https://www.bolna.ai/docs/post-call/list-phone-call-status.md)
>
> Every status, explained

> [card] [Hangup codes](https://www.bolna.ai/docs/post-call/list-phone-call-hangup-status.md)
>
> Why the call ended

> [card] [Retry failed calls](https://www.bolna.ai/docs/outbound/auto-retry.md)
>
> Automatic retries


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
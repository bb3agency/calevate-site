> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Test a voice AI agent before calling real customers

> A test plan for Bolna voice AI agents: browser tests, real phone calls, awkward cases, batch dry runs, and what to check in transcripts before launch.

Voice agents fail in ways text agents do not: a prompt that reads perfectly can produce an agent that talks over people, mishears digits, or refuses to hang up. Test on audio, not on paper.

## The four stages

**1. Test in the browser**

Fastest loop for prompt changes — no telephony, no cost per attempt. Use the [Web Call SDK](https://www.bolna.ai/docs/developer-resources/sdks/web-call) or the test call in the dashboard. Good for wording; useless for audio quality.

**2. Call yourself on a real phone**

Everything that matters — carrier audio, endpointing under real latency, background noise, DTMF — only appears on a real call. Do this on the same telephony provider you will use in production.

**3. Run the awkward-case list**

See below. These are the cases that generate support tickets in week one.

**4. Dry-run a small batch**

Send a [batch](https://www.bolna.ai/docs/outbound/batch-calling.md) of 20–50 calls to internal numbers or consenting testers. Batch behavior — scheduling, guardrails, retries, concurrency — is not exercised by single calls.

***

## The awkward-case list

| Case | What you are checking |
| - | - |
| Caller interrupts mid-sentence | Agent stops promptly — [The agent interrupts people](https://www.bolna.ai/docs/troubleshooting/agent-interrupts-users.md) |
| Caller goes silent for 15 seconds | Re-engagement message fires, call does not hang up too early |
| Caller dictates a 12-digit number | Transcription accuracy — [The agent mishears words](https://www.bolna.ai/docs/troubleshooting/agent-mishears-words.md) |
| Caller switches language mid-call | [Language switching](https://www.bolna.ai/docs/customizations/language-switching-behavior.md) behaves as configured |
| Caller asks for a human | [Transfer](https://www.bolna.ai/docs/tool-calling/transfer-calls.md) fires and connects |
| Voicemail answers | Voicemail detection ends the call cleanly |
| Caller asks something off-script | Agent declines gracefully instead of inventing an answer |
| Caller says "stop" or "hold on" | Agent pauses immediately |
| Background noise: TV, traffic, speakerphone | Noise cancellation, no false interruptions |

> [!TIP]
>
> Keep the list as a fixed script and re-run it after every prompt or model change. Regression, not first-run behavior, is what breaks live agents.

***

## What to read after each test call

Open the execution in [Call history](https://www.bolna.ai/docs/agent-setup/call-history) and check four things:

1. **Transcript** — did the transcriber hear correctly? Mistakes here explain most odd replies.
2. **Recording** — how did the pacing actually feel? Read time is not talk time.
3. **Latency metrics** — where did the time go, per turn — [Read latency metrics for a call](https://www.bolna.ai/docs/concepts/call-latencies.md).
4. **Extracted data** — did the fields your business depends on come out populated and correctly typed?

***

## Testing graph agents and workflows

Graph agents have their own [testing](https://www.bolna.ai/docs/graph-agent/testing.md), [validation](https://www.bolna.ai/docs/graph-agent/validation.md) and [debugging](https://www.bolna.ai/docs/graph-agent/debugging.md) tools — use them to verify every transition is reachable before making any calls. Validation catches structural faults; only real calls catch conversational ones.

***

## Next steps

> [card] [Production readiness checklist](https://www.bolna.ai/docs/production/readiness-checklist)
>
> Everything else before launch

> [card] [Failures and retries at scale](https://www.bolna.ai/docs/production/failures-and-retries-at-scale.md)
>
> What happens when calls fail

> [card] [Plan concurrency](https://www.bolna.ai/docs/enterprise/concurrency-management.md)
>
> Before the first big campaign


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
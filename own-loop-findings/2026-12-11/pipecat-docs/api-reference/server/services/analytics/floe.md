---
agent:
  instructions: Use this search API to find relevant content across this site with keywords or natural-language queries, instead of crawling individual pages. Results are returned in Markdown.
  endpoint: https://docs.pipecat.ai/.well-known/search?q={query}
  method: GET
  documentation: https://developers.cloudflare.com/ai-search/how-to/search-for-agents/
---

> ## Documentation Index
> Fetch the complete documentation index at: https://docs.pipecat.ai/llms.txt
> Use this file to discover all available pages before exploring further.

# floe-guard

> A local budget guardrail for Pipecat voice agents — prices every leg (STT, LLM, TTS, telephony) and hard-stops the next turn before it crosses a spend ceiling. No account, no network.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [Floe Labs](https://github.com/Floe-Labs)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/Floe-Labs/floe-guard)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`FloeBudgetGuardProcessor` is a [floe-guard](https://github.com/Floe-Labs/floe-guard)
budget processor for Pipecat. Drop one processor after your LLM service and it
enforces a spend ceiling **one turn at a time** — it reserves before a turn,
settles on the real usage the pipeline reports, and hard-stops a turn that would
cross your budget (so a runaway agent dies at $0.10, not on the invoice). It
prices every leg of the call — STT ($/sec), LLM ($/token), TTS ($/1k chars), and
telephony (\$/min) — from a cost map bundled with the package, so you get a
per-call receipt with **no account, no API key, and no network calls**.

Want the **hosted** counterpart — a unified server-side ledger, enforced spend
caps, and per-call cost receipts on a Floe account (BYOK or keyless)? That's the
`pipecat-floe` services, documented under
[LLM](https://docs.pipecat.ai/api-reference/server/services/llm/floe.md),
[STT](https://docs.pipecat.ai/api-reference/server/services/stt/floe.md), and
[TTS](https://docs.pipecat.ai/api-reference/server/services/tts/floe.md). `floe-guard` here is the free,
local, no-account guardrail; `pipecat-floe` is its metered, hosted counterpart.

> [card] [Source Repository](https://github.com/Floe-Labs/floe-guard)
>
> Source code, examples, and issues for floe-guard

> [card] [PyPI Package](https://pypi.org/project/floe-guard/)
>
> The `floe-guard` package on PyPI

> [card] [Runnable demo](https://github.com/Floe-Labs/floe-guard/blob/main/examples/voice_call_cost_pipecat.py)
>
> A no-network, no-key example that prints a per-leg call receipt

> [card] [Documentation](https://github.com/Floe-Labs/floe-guard#pipecat-voice)
>
> floe-guard's Pipecat setup notes

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add "floe-guard[pipecat]"
```

## Prerequisites

**None.** floe-guard runs entirely in your process — no account, no API key, no
environment variables, and no network calls. Prices come from a cost map that
ships with the package.

## Configuration

`FloeBudgetGuardProcessor` takes a `BudgetGuard` (your ceiling) and, optionally,
the voice-map vendor for each leg so STT / TTS / telephony are priced
automatically:

| Parameter | Description |
| - | - |
| `guard` | The `BudgetGuard` instance to enforce, e.g. `BudgetGuard(limit_usd=1.00)`. |
| `stt_model` | Voice-map vendor key for the STT leg, e.g. `"deepgram-nova-3"` (\$/sec). |
| `tts_model` | Voice-map vendor key for the TTS leg, e.g. `"elevenlabs-flash-v2.5"` (\$/1k chars). |
| `telephony` | Voice-map vendor key for the telephony leg, e.g. `"twilio-us-inbound-local"` (\$/min). |
| `on_budget_exceeded` | Optional async callback to speak a graceful "wrapping up" line before the pipeline stops. Omit for the default hard stop. |

A leg with no vendor and no per-unit override is left un-metered; an unpriceable
vendor **fails closed** rather than metering at a silent \$0. Pass a per-unit
override for a negotiated rate.

## Usage

Place the processor **directly after the LLM service**, and create the
`PipelineWorker` with usage metrics enabled (Pipecat only emits usage frames when
they are on):

```python theme={null}
from floe_guard import BudgetGuard
from floe_guard.integrations.pipecat import FloeBudgetGuardProcessor
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker

guard = BudgetGuard(limit_usd=1.00)                  # your ceiling
budget = FloeBudgetGuardProcessor(
    guard,
    stt_model="deepgram-nova-3",                     # $/sec
    tts_model="elevenlabs-flash-v2.5",               # $/1k chars
    telephony="twilio-us-inbound-local",             # $/min
)

pipeline = Pipeline([transport.input(), stt, llm, budget, tts, transport.output()])
worker = PipelineWorker(
    pipeline,
    params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
)
```

LLM and TTS auto-meter from the frames Pipecat emits. STT and telephony have no
native usage frame, so meter them explicitly (e.g. `budget.meter_telephony(1.5)`
for a 1.5-minute call). A blocked turn pushes a fatal `ErrorFrame` by default, or
invokes your `on_budget_exceeded` callback. See the
[runnable example](https://github.com/Floe-Labs/floe-guard/blob/main/examples/voice_call_cost_pipecat.py)
— it runs with no API key and no network and prints a per-leg receipt.

## Compatibility

Tested with Pipecat 1.x. `floe-guard[pipecat]` requires `pipecat-ai>=1.0`.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
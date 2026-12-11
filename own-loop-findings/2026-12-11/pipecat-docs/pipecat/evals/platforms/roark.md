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

# Roark Eval Platform

> Test and monitor Pipecat voice agents with Roark: automated simulations with personas, plus observability, tracing, and metrics.

## Overview

[Roark](https://roark.ai) is an end-to-end platform for testing and monitoring voice AI agents. It runs automated simulations against your [Pipecat Cloud](https://docs.pipecat.ai/pipecat-cloud/introduction.md) agent over the Daily transport, captures every production call, traces each turn end to end, and scores everything with the same library of metrics — so the behavior you test before shipping is the behavior you measure in production.

![Roark dashboard — Customer flows](https://mintcdn.com/daily/_bkc3Bk1lvM-m482/images/roark-overview.png?fit=max\&auto=format\&n=_bkc3Bk1lvM-m482\&q=85\&s=50bf7abd8ed79ab6e88b6dad472088f0)

With Roark, you can:

* Run automated simulations that call your agent over the Daily transport using lifelike **personas** and branching **flows**
* Score every call — simulated or live — against **built-in metrics** plus your own LLM-graded custom metrics
* **Trace** each turn (STT → LLM → TTS, tool calls, latency) via OpenTelemetry and inspect it on the call
* Monitor production traffic continuously and turn any real call into a repeatable regression test

## How the integration works

Roark connects to Pipecat through a single observer, then layers testing and monitoring on top:

1. **Sync and capture with the observer.** The [`pipecat-roark`](https://pypi.org/project/pipecat-roark/) package adds a `RoarkObserver` to your pipeline. It registers ("syncs") your agent to Roark the first time it runs, then streams every call's transcript, tool calls, and a stereo recording to Roark. See the [Roark analytics observer](https://docs.pipecat.ai/api-reference/server/services/analytics/roark.md) reference for full setup.

2. **Simulate over the Daily transport.** Once your Pipecat Cloud credentials are connected, Roark starts your agent on Pipecat Cloud, joins the Daily room as a simulated caller, drives your flow with a chosen persona, and collects the transcript, recording, traces, and metrics automatically — no code changes beyond the observer.

## Getting started

**1. Create a Roark account and API key**

Sign up at [roark.ai](https://roark.ai) and create an API key on the **API
keys** page in your project. You'll pass it as `api_key` in the steps below.

**2. Install the observer and sync your agent**

Add the [`pipecat-roark`](https://pypi.org/project/pipecat-roark/) package and
drop `RoarkObserver` into your pipeline. The first call registers your agent
with Roark automatically, so it appears under the Pipecat source filter and
becomes available for simulations and reports.

```bash theme={null}
pip install pipecat-roark
```

```python theme={null}
import os

from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineWorker
from pipecat_roark import RoarkObserver

roark = RoarkObserver(
    api_key=os.environ["ROARK_API_KEY"],
    agent_id="support-bot-v3",
    agent_name="Support Bot v3",
    agent_prompt=SYSTEM_PROMPT,
)

pipeline = Pipeline([
    transport.input(), stt, context_aggregator.user(), llm, tts,
    transport.output(),
    roark.audio_processor,  # after transport.output() — L=user, R=bot
    context_aggregator.assistant(),
])

worker = PipelineWorker(pipeline, observers=[roark])
```

> [!TIP]
>
> See the [Roark analytics observer](https://docs.pipecat.ai/api-reference/server/services/analytics/roark.md)
> reference for the full configuration, including audio capture and the
> OpenTelemetry correlation used by [Tracing](#tracing).

**3. Connect your Pipecat Cloud credentials**

In the Roark dashboard, create a Pipecat integration and enter your
**Pipecat Cloud API key** and the **Pipecat agent name** (the name of your
deployed Pipecat Cloud agent — this is what Roark starts for each run,
distinct from the Roark agent name you set on the observer). Roark uses
these to start your agent and target it for simulation runs.

<video autoPlay muted loop playsInline>
  <source src="https://mintcdn.com/daily/_bkc3Bk1lvM-m482/videos/roark-pipecat-integration.mp4?fit=max&auto=format&n=_bkc3Bk1lvM-m482&q=85&s=1a84b0c1c3c0e2e155aada07aa7c66aa" type="video/mp4" />
</video>

**4. Build a run plan and simulate**

Assemble a run plan — a test matrix of flows, personas, and metrics — then
run it from the dashboard or on a schedule. Roark provisions each simulation
automatically and handles session creation, execution, and cleanup for every
run.

## Simulations

When you start a run, Roark starts your agent on Pipecat Cloud, which boots it into a Daily room, and Roark joins that room as a simulated caller over the Daily transport. Because Pipecat Cloud returns the room URL and token up front, Roark connects without any SDP handshake and manages the full session lifecycle for you.

A run is defined by a **run plan** — a test matrix of flows × personas × metrics. You can run 1–100 iterations per test case, run on a schedule, and compare runs over time to catch regressions.

<video autoPlay muted loop playsInline>
  <source src="https://mintcdn.com/daily/_bkc3Bk1lvM-m482/videos/roark-create-simulation.mp4?fit=max&auto=format&n=_bkc3Bk1lvM-m482&q=85&s=40932e4a09d8d27636938d69a09025e1" type="video/mp4" />
</video>

### Personas

Personas are the simulated callers that drive each conversation — configurable characters that let you test how your agent handles a realistic range of real-world callers, not just the happy path:

* **Voice**: language and accent (US, British, Indian, and more), gender, and optional background noise (e.g. office)
* **Speech**: pace, clarity (clear, vague, rambling), and natural disfluencies like "um" and "uh"
* **Behavior**: base emotion (neutral, cheerful, confused, frustrated, skeptical, rushed), intent clarity, confirmation style, and memory reliability
* **Context**: an optional backstory and custom key-value properties (account number, membership status, and so on)

Start with 3–5 core personas that mirror your most common callers, then reuse them across flows.

### Flows

A flow defines the conversation path a simulation follows — what the caller says, how the agent is expected to respond, and where the conversation can branch. Flows come in two modes:

* **Scripted** — a visual graph of nodes and edges that lays out an exact path. Nodes cover customer turns, agent turns, silence, DTMF keypad input, and voicemail; edges let the conversation branch or loop back, so one flow can cover many outcomes.
* **Improv** — a plain-language brief the simulated caller improvises from, for open-ended conversations you don't want to script turn by turn.

Build a flow three ways:

* **Generate from your agent prompt** — Roark drafts flows from a description of what your agent does
* **Generate from a real call** — turn a production conversation into a repeatable flow
* **Build it yourself** — lay out the graph (scripted) or write the brief (improv) in the visual editor

Each flow can carry **variants** — edge-case variations like an interrupting, confused, or hostile caller — that reuse the flow while swapping in a different persona.

## Metrics

Every call — simulated or live — is scored against the same metric library, so a fix you verify in simulation is measured the same way in production.

* **Built-in metrics** are collected automatically with no configuration, spanning latency and response time, interruptions and overlap, sentiment and emotion, speech quality (DNSMOS), and compliance checks like PII handling and prompt-injection resistance.
* **Custom metrics** are defined in natural language and graded by Roark Prism, Roark's model built for scoring voice conversations — for example identity verification (boolean), empathy (scale), call reason (classification), or upsell attempts (count).
* **Thresholds** turn any metric into a pass/fail outcome (e.g. `Response Time < 1000ms`), applied per call or aggregated across a run.

> [!NOTE]
>
> Because simulations use the same `RoarkObserver` capture path as production
> calls, the two are scored identically — making it straightforward to reproduce
> a production issue as a repeatable, metric-gated test.

## Tracing

Roark ingests [OpenTelemetry](https://opentelemetry.io/docs/what-is-opentelemetry/) traces from Pipecat's built-in tracing, so each call's full turn tree — STT, LLM, TTS, and tool calls, with latency at every span — shows up on the **Tracing** tab of the call.

Configure the tracer provider **before** constructing `PipelineWorker` (Pipecat grabs the provider at task-init time), and pass the **same** call ID to both `RoarkObserver(pipecat_call_id=...)` and `PipelineWorker(conversation_id=...)` so Roark can link the trace to the call.

```python theme={null}
import os
import uuid

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from pipecat.pipeline.worker import PipelineWorker
from pipecat_roark import RoarkObserver


def setup_roark_tracing() -> None:
    """Must run BEFORE constructing PipelineWorker."""
    resource = Resource.create({
        "deployment.environment": os.getenv("ENVIRONMENT", "production"),
        # Optional: tag spans for the trace explorer.
        "roark.project.tag.env": os.getenv("ENVIRONMENT", "production"),
    })
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(
        BatchSpanProcessor(
            OTLPSpanExporter(
                endpoint="https://api.roark.ai/v1/traces",
                headers={"Authorization": f"Bearer {os.environ['ROARK_API_KEY']}"},
                timeout=30,
            )
        )
    )
    trace.set_tracer_provider(provider)


setup_roark_tracing()

# Generate ONE id and pass it to both sides so Roark can correlate.
call_id = str(uuid.uuid4())

roark = RoarkObserver(
    api_key=os.environ["ROARK_API_KEY"],
    agent_id="support-bot-v3",
    pipecat_call_id=call_id,  # appears on the Roark record as pipecatCallId
)

worker = PipelineWorker(
    pipeline,
    observers=[roark],
    enable_tracing=True,
    conversation_id=call_id,  # set as the conversation.id span attribute
)
```

> [!WARNING]
>
> If the two IDs don't match, the call still records — but its **Tracing** tab
> will be empty because Roark can't link the trace to the call.

## Observability

Simulations cover pre-deployment testing; the `RoarkObserver` keeps that coverage running against real traffic. Because the observer is already in your pipeline, every production call flows to Roark automatically — transcript, tool calls, stereo recording, traces, and metrics — with no extra wiring. Watch calls live, track metrics over time on dashboards, and turn any interesting production call into a new flow so the same case is covered in your next run.

See the [Roark analytics observer](https://docs.pipecat.ai/api-reference/server/services/analytics/roark.md) reference for capture details and configuration.

## Next steps

> [card] [Roark Documentation](https://docs.roark.ai)
>
> Full setup guides, API reference, and configuration options.

> [card] [Pipecat Integration Guide](https://docs.roark.ai/documentation/integrations/pipecat)
>
> Step-by-step guide for connecting Roark to your Pipecat agent.

> [card] [Simulation Testing](https://docs.roark.ai/documentation/simulation-testing/running-simulations)
>
> Personas, flows, run plans, and how simulations execute.

> [card] [Roark Analytics Observer](https://docs.pipecat.ai/api-reference/server/services/analytics/roark.md)
>
> The `RoarkObserver` reference for capturing production calls.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
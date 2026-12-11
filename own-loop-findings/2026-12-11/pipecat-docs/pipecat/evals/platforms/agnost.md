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

# Agnost AI

> Online evals for Pipecat voice agents: plain-English failure patterns and LLM-judge evaluators that score production conversations.

## Overview

[Agnost AI](https://agnost.ai) runs online evals on the production conversations of chat and voice agents. It groups Pipecat's [OpenTelemetry traces](https://docs.pipecat.ai/api-reference/server/utilities/opentelemetry.md) into users and conversations, then checks each finished conversation against the evals you define. It scores real calls rather than simulated ones, so it pairs with Pipecat Evals, which tests a change before it ships.

With Agnost AI, you can:

* Export Pipecat's built-in OpenTelemetry traces, with no extra instrumentation package
* Read each call as user and assistant turns, with function calls, their arguments and results, token usage, and time to first byte
* Describe a failure in plain English as a pattern, and find every conversation that matches it
* Score each conversation with your own LLM-judge evaluator, as a pass or fail, a number, or a label
* Alert on a pattern's match count in Slack, a webhook, or email

## Connect Your Pipecat Agent

Install Pipecat's tracing extra and the OTLP HTTP exporter:

```bash theme={null}
uv add "pipecat-ai[tracing]" opentelemetry-exporter-otlp-proto-http
```

Point the exporter at Agnost AI with your project ID, found in the [Agnost AI dashboard](https://app.agnost.ai):

```bash theme={null}
OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=https://otel.agnost.ai/v1/traces
OTEL_EXPORTER_OTLP_HEADERS="X-Agnost-Project-ID=your-project-id"
```

Call `setup_tracing` once, before you create the `PipelineWorker`, and turn on tracing for each conversation. The `conversation_id` becomes the Agnost AI conversation ID, `enduser.id` groups conversations into one user, and `user.*` and `conversation.*` attributes become metadata you can filter evals on:

```python theme={null}
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.utils.tracing.setup import setup_tracing

# The exporter reads the endpoint and project header from the environment.
setup_tracing(service_name="support-voice-bot", exporter=OTLPSpanExporter())

worker = PipelineWorker(
    pipeline,
    params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
    enable_tracing=True,
    conversation_id=call_id,
    additional_span_attributes={
        "enduser.id": customer_id,
        "user.plan": "enterprise",
        "conversation.channel": "phone",
    },
)
```

`setup_tracing` exports in batches, so a short-lived bot should call `trace.get_tracer_provider().force_flush()` before it exits. See the [Agnost AI Pipecat guide](https://docs.agnost.ai/pipecat) for the full setup.

## Online Evaluation

Agnost AI judges a conversation once it goes quiet, so a finding can account for later corrections and outcomes. There are two kinds of online eval:

* **Patterns**: a plain-English description of a condition, such as "The agent books a table without confirming the party size." An LLM judge reads both sides of each conversation and records the matching exchanges as evidence.
* **Live evaluators**: an LLM-as-a-judge prompt that scores each sampled conversation as a pass or fail, a number, or a label.

Both can be limited to conversations that match user, conversation, or event metadata. See the [online evals guide](https://docs.agnost.ai/online-evals) for how to define them.

This complements Pipecat Evals: use Pipecat Evals for scripted and simulated checks before a change ships, and Agnost AI to find where real callers' conversations go wrong. A pattern that keeps matching is a good candidate for a new scripted scenario.

## Next Steps

> [card] [Pipecat Guide](https://docs.agnost.ai/pipecat)
>
> Agnost AI's guide to exporting a Pipecat agent's traces, with
> troubleshooting.

> [card] [Online Evals](https://docs.agnost.ai/online-evals)
>
> Set up patterns and live evaluators, and choose which conversations they
> score.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
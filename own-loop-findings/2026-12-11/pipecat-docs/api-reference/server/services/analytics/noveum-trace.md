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

# Noveum Trace

> Community-maintained observability integration that maps Pipecat pipeline events into Noveum traces and spans

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [Noveum](https://github.com/Noveum)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/Noveum/noveum-trace)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`NoveumPipecatTracer` is an observability integration that maps Pipecat
pipeline events into [Noveum](https://noveum.ai) traces and spans —
conversation turns, STT, LLM, TTS, tool/function calls, metrics, errors, and
optional audio capture. Traces are viewable in the Noveum dashboard for
debugging, analytics, and evaluation of voice agents.

> [card] [Integration Docs](https://noveum.ai/en/docs/integration-examples/pipecat/overview)
>
> Noveum Trace documentation for the Pipecat integration

> [card] [Source Repository](https://github.com/Noveum/noveum-trace)
>
> Source code, examples, and issues for the Noveum Trace SDK

> [card] [PyPI Package](https://pypi.org/project/noveum-trace/)
>
> The `noveum-trace` package on PyPI

> [card] [Noveum Platform](https://noveum.ai)
>
> AI observability and evaluation platform for viewing traces

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add "noveum-trace[pipecat]"
```

## Prerequisites

You need a Noveum account and API key. Credentials are configured via
`noveum_trace.init()` — the tracer itself does not accept `api_key` or
`project` arguments. Set your API key in the `NOVEUM_API_KEY` environment
variable or pass it to `init()`.

## Usage

Initialize Noveum Trace, then attach the tracer to your pipeline and task
using the two-call API:

```python theme={null}
import os

import noveum_trace
from noveum_trace.integrations.pipecat import NoveumPipecatTracer
from pipecat.pipeline.pipeline import Pipeline

noveum_trace.init(
    project="my-voice-agent",
    api_key=os.environ["NOVEUM_API_KEY"],
)

tracer = NoveumPipecatTracer(record_audio=True)

pipeline = tracer.observe_pipeline(Pipeline([...]))
task = await tracer.register_task_handlers(task, transport=transport)
```

Once attached, conversation turns and per-service spans are exported to your
Noveum project as the pipeline runs.

> [!NOTE]
>
> Audio and transcript capture are configurable: `record_audio` controls audio
> upload and `capture_text` controls transcript/text capture. Review these
> settings before using the integration with sensitive data.

## Compatibility

Requires `pipecat-ai >= 0.0.108` and Python 3.11 to 3.14. See the
[source repository](https://github.com/Noveum/noveum-trace) for the latest
tested versions and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
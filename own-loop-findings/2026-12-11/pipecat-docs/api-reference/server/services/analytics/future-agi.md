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

# Future AGI Observability

> traceAI-pipecat adds OpenTelemetry tracing and evaluation instrumentation from Future AGI to Pipecat applications.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [future-agi](https://github.com/future-agi)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/future-agi/traceAI)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`traceAI-pipecat` adds OpenTelemetry observability to Pipecat applications,
enabling tracing and monitoring of voice agents with automatic attribute mapping
to [Future AGI](https://futureagi.com/) conventions. It works by mapping
Pipecat's OpenTelemetry spans (LLM, STT, TTS, tools, sessions) into Future AGI's
tracing and evaluation format so you can observe and evaluate your pipeline in
the Future AGI platform.

> [card] [Source Repository](https://github.com/future-agi/traceAI/tree/main/python/frameworks/pipecat)
>
> Source code, examples, and issues for the Pipecat integration

> [card] [PyPI Package](https://pypi.org/project/traceAI-pipecat/)
>
> The `traceAI-pipecat` package on PyPI

> [card] [Future AGI](https://futureagi.com/)
>
> Learn more about the Future AGI observability and evaluation platform

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add traceAI-pipecat
```

For gRPC transport, also install the gRPC extras:

```bash theme={null}
uv add "fi-instrumentation[grpc]"
```

## Prerequisites

### Future AGI Account Setup

Before using the integration, you need:

1. **Future AGI Account**: Sign up at [Future AGI](https://futureagi.com/)
2. **API Credentials**: An API key and secret key from your Future AGI account

### Required Environment Variables

* `FI_API_KEY`: Your Future AGI API key
* `FI_SECRET_KEY`: Your Future AGI secret key

```python theme={null}
import os

os.environ["FI_API_KEY"] = FI_API_KEY
os.environ["FI_SECRET_KEY"] = FI_SECRET_KEY
```

## Setup

Enable observability by registering a tracer provider and then installing the
Pipecat attribute mapping. The mapping updates your existing span exporters to
convert Pipecat attributes into Future AGI conventions.

```python theme={null}
from fi_instrumentation.otel import register, Transport, ProjectType
from traceai_pipecat import enable_http_attribute_mapping

# Register the tracer provider to establish the observability pipeline
trace_provider = register(
    project_type=ProjectType.OBSERVE,
    project_name="My Pipecat Voice App",
    transport=Transport.HTTP,
    set_global_tracer_provider=True,
)

# Install attribute mapping to convert Pipecat attributes to Future AGI conventions
enable_http_attribute_mapping()

# Your Pipecat application code here...
```

For gRPC transport, use `enable_grpc_attribute_mapping()` instead, or specify
the transport explicitly:

```python theme={null}
from traceai_pipecat import enable_fi_attribute_mapping
from fi_instrumentation.otel import Transport

enable_fi_attribute_mapping(transport=Transport.HTTP)  # or Transport.GRPC
```

> [!NOTE]
>
> Call `register()` before installing attribute mapping, and make sure the
> transport type matches your tracer provider configuration. See the [source
> repository](https://github.com/future-agi/traceAI/tree/main/python/frameworks/pipecat)
> for the full API reference, feature list, and troubleshooting.

## Compatibility

The integration targets Pipecat's OpenTelemetry tracing support. A specific
tested Pipecat version is not stated in the repository; check the [source
repository](https://github.com/future-agi/traceAI/tree/main/python/frameworks/pipecat)
for the latest compatibility details and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
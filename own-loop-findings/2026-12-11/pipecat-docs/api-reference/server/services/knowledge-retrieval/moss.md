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

# Moss Knowledge Retrieval

> MossRetrievalService injects low-latency semantic search results from Moss into your Pipecat agent's context.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [usemoss](https://github.com/usemoss)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/usemoss/pipecat-moss)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`MossRetrievalService` performs low-latency semantic retrieval against
[Moss](https://www.usemoss.dev/) vector indexes and injects the relevant
passages into your Pipecat agent's LLM context. Its `query()` method returns a
`MossIndexProcessor` that you place in the pipeline to augment each user turn
with context-aware search results.

> [card] [Source Repository](https://github.com/usemoss/pipecat-moss)
>
> Source code, examples, and issues for the Moss integration

> [card] [PyPI Package](https://pypi.org/project/pipecat-moss/)
>
> The `pipecat-moss` package on PyPI

> [card] [Moss](https://www.usemoss.dev/)
>
> Learn more about Moss semantic retrieval

> [card] [Moss Portal](https://portal.usemoss.dev)
>
> Create a project and get your project ID and key

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-moss
```

## Prerequisites

### Moss Project Setup

Before using the Moss retrieval service, you need:

1. **Moss Project**: Create a project in the [Moss Portal](https://portal.usemoss.dev)
2. **Project Credentials**: Get your project ID and project key from the portal
3. **A Moss Index**: Create and populate an index before running your pipeline
   (see the [source repository](https://github.com/usemoss/pipecat-moss) for the
   index-creation example)

### Required Environment Variables

* `MOSS_PROJECT_ID`: Your Moss project ID
* `MOSS_PROJECT_KEY`: Your Moss project key

## Configuration

### MossRetrievalService

**project\_id** `str` (default: None)

Moss project ID. Can be supplied via the `MOSS_PROJECT_ID` environment
variable.

**project\_key** `str` (default: None)

Moss project key. Can be supplied via the `MOSS_PROJECT_KEY` environment
variable.

**system\_prompt** `str` (default: Here is additional context retrieved from database:\n\n)

Prefix prepended to the retrieved documents before they are added to the LLM
context.

Load an index before the pipeline runs with the awaitable
`load_index(index_name)` method, then create a pipeline processor with
`query(index_name, *, top_k=5, alpha=0.8)`.

### query() parameters

**index\_name** `str` *required*

Name of the Moss index to retrieve from.

**top\_k** `int` (default: 5)

Number of documents to retrieve per query.

**alpha** `float` (default: 0.8)

Blends semantic vs. keyword scoring. `0.0` is keyword-only and `1.0` is
semantic-only.

## Usage

```python theme={null}
import os
import asyncio
from pipecat_moss import MossRetrievalService
from pipecat.pipeline.pipeline import Pipeline

moss_service = MossRetrievalService(
    project_id=os.getenv("MOSS_PROJECT_ID"),
    project_key=os.getenv("MOSS_PROJECT_KEY"),
    system_prompt="Relevant passages from the Moss knowledge base:\n\n",
)

async def setup_indexes():
    await moss_service.load_index(os.getenv("MOSS_INDEX_NAME"))

asyncio.run(setup_indexes())

pipeline = Pipeline([
    transport.input(),               # audio/user input
    stt,                             # speech to text
    context_aggregator.user(),       # add user text to context
    moss_service.query(os.getenv("MOSS_INDEX_NAME"), top_k=5, alpha=0.8),  # retrieve docs
    llm,                             # LLM generates response
    tts,                             # TTS synthesis
    transport.output(),              # stream audio back to user
    context_aggregator.assistant(),  # store assistant response
])
```

> [!NOTE]
>
> `setup_indexes()` must be awaited before the pipeline starts so the service
> can load the Moss index. See the [source
> repository](https://github.com/usemoss/pipecat-moss) for a complete working
> example.

## Compatibility

Tested with Pipecat v0.0.99. Check the [source
repository](https://github.com/usemoss/pipecat-moss) for the latest tested
version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
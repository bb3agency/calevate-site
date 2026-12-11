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

# MemorySync Memory

> The pipecat-memorysync integration gives Pipecat voice agents long-term, cross-session memory backed by MemorySync â€” budgeted recall that never stalls a reply.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [MemorySync](https://github.com/memorysyncio)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/memorysyncio/memorysync-pipecat)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

The `pipecat-memorysync` integration connects
[MemorySync](https://memorysync.io), a managed long-term memory layer, to
Pipecat voice pipelines. It ships one `FrameProcessor`:
`MemorySyncMemoryService` sits between the user context aggregator and the LLM
service, enriches every `LLMContextFrame` with relevant memories under a hard
time budget (default 1.2 s), and mines the same frames for new turns to
persist in the background â€” so the frame is always pushed on time, enriched or
not. Capture is delta-only with deterministic idempotency seeds, and the
injected memory block is excluded from capture, so recalled context never
re-enters storage.

> [card] [Source Repository](https://github.com/memorysyncio/memorysync-pipecat)
>
> Source code, foundational example, and issues for the Pipecat integration

> [card] [Documentation](https://docs.memorysync.io/guides/pipecat)
>
> Full MemorySync guide for Pipecat pipelines

> [card] [Website](https://memorysync.io)
>
> Learn more about MemorySync

> [card] [Dashboard](https://app.memorysync.io)
>
> Manage your MemorySync account and API keys

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-memorysync
```

Requires `pipecat-ai>=1.0.0` and Python 3.10+.

## Prerequisites

### MemorySync Account Setup

Before using the MemorySync integration, you need:

1. **MemorySync API Key**: Get one at
   [app.memorysync.io](https://app.memorysync.io)
2. Set it as the `MEMORYSYNC_API_KEY` environment variable, or pass it as the
   `api_key` constructor argument.

## Configuration

### `MemorySyncMemoryService`

Inserted **after** the user context aggregator and **before** the LLM service.
On each `LLMContextFrame`, fetches user-scoped memories from MemorySync under
a hard budget and appends them as a system message to the context, then
persists any new turns in the background.

**user\_id** `str` *required*

Required â€” MemorySync memory is user-scoped. Use a stable end-user id.

**api\_key** `str` (default: None)

MemorySync API key. Falls back to the `MEMORYSYNC_API_KEY` environment
variable.

**session\_id** `str` (default: None)

Stable id for this call, used to scope the conversation transcript.
Auto-generated per service lifetime when absent.

**params** `InputParams` (default: InputParams())

Runtime tuning, see below.

### `InputParams`

**top\_k** `int` (default: 5)

Memories injected per turn.

**recall\_timeout** `float` (default: 1.2)

Hard recall budget in seconds. On timeout the frame proceeds unenriched â€” a
slow memory backend can never stall a voice reply.

**add\_as\_system\_message** `bool` (default: True)

Inject the memory block as a `system` message (else it is appended to the
latest user message).

**position** `str` (default: "end")

Where the memory block lands in the message list (`"start"` or `"end"`).

**min\_prompt\_chars** `int` (default: 8)

Skip recall for user prompts shorter than this.

## Usage

```python theme={null}
from pipecat.pipeline.pipeline import Pipeline
from pipecat_memorysync import MemorySyncMemoryService

memory = MemorySyncMemoryService(
    api_key="ms_...",       # or MEMORYSYNC_API_KEY env var
    user_id="caller-42",    # stable end-user id
    session_id="call-123",  # optional: scope to this call
)

pipeline = Pipeline([
    transport.input(),
    stt,
    context_aggregator.user(),
    memory,   # enrich with memories + capture new turns, on budget
    llm,
    tts,
    transport.output(),
    context_aggregator.assistant(),
])
```

> [!NOTE]
>
> Reads and writes both degrade gracefully â€” HTTP errors, quota limits, and
> timeouts all result in "no memories this turn" and nothing propagates into the
> pipeline. On `EndFrame`, queued writes get a bounded window to land so the
> call's final exchange is never lost.

## Compatibility

The integration requires `pipecat-ai>=1.0.0` (tested with Pipecat v1.8.1,
through `pipecat.tests.utils.run_test` â€” the framework's own harness). Check
the [source repository](https://github.com/memorysyncio/memorysync-pipecat)
for the latest tested version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
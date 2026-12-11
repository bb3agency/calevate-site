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

# Ormem Memory

> Give Pipecat voice agents dated, cross-call memory with Ormem, so a caller's latest correction wins over what they said before.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [Ormem](https://ormem.app)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/ormem/pipecat-ormem)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`pipecat-ormem` gives a Pipecat voice agent long-term memory of each caller,
backed by [Ormem](https://ormem.app).

Memories are dated, so corrections stick. `OrmemMemoryService` lists the
caller's memories oldest first with their dates and tells the LLM that the
newer one wins. If a caller says "I parked at B14" and later "I moved the car
to C7", the next call answers C7.

Ormem publishes its benchmark results: on LongMemEval-S (all 500 questions,
full chat history), 91.8% with OpenAI models (answered by gpt-6-luna) and
94.0% with open models only (answered by Kimi K3), with every graded answer
published. See [the results](https://ormem.app/api).
Benchmark run with about 6,000 tokens of memory per question; the plugin's lookup size is configurable with `evidence_budget`.

The service sits between the user context aggregator and the LLM. On each
user turn it looks up the caller's memories (`POST /v1/context`) and adds them
as one message just before the latest question, replacing the previous turn's
memory message. Like other memory services, it has a recall time limit (1.5 s
by default; on timeout the turn goes ahead without memory) and saves new
messages in the background (`POST /v1/memories`) with idempotency keys.

> [card] [Source Repository](https://github.com/ormem/pipecat-ormem)
>
> Package source, demo, changelog, and issues

> [card] [PyPI Package](https://pypi.org/project/pipecat-ormem/)
>
> The `pipecat-ormem` package on PyPI

> [card] [Ormem API](https://ormem.app/api)
>
> API reference for the endpoints the service uses

> [card] [API Keys](https://app.ormem.app)
>
> Create and manage your Ormem API keys

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-ormem
```

Requires Python 3.11 or newer.

## Prerequisites

### Ormem Account Setup

1. **Ormem account**: sign up at [app.ormem.app](https://app.ormem.app)
2. **API key**: create a key under Account

### Required Environment Variables

* `ORMEM_API_KEY`: your Ormem API key. Keep it on your server.

## Configuration

### `OrmemMemoryService`

**api\_key** `str` *required*

Ormem API key.

**owner** `str` *required*

Stable ID of the caller whose memories these are, such as a phone number or
your user ID. 1 to 200 characters, without `~`.

**session\_id** `str` *required*

ID of this call. Used for idempotency keys; use a new one for each call.

**user\_name** `str` (default: owner)

Speaker name stored with the caller's messages.

**base\_url** `str` (default: "[https://app.ormem.app](https://app.ormem.app)")

Ormem API base URL.

**params** `OrmemMemoryService.InputParams` (default: None)

Tuning options, listed below.

**session** `aiohttp.ClientSession` (default: None)

Optional shared HTTP session.

### `InputParams`

| Parameter | Type | Default | Description |
| - | - | - | - |
| `recall_timeout` | `float` | `1.5` | Seconds to wait for memories before replying without them. |
| `evidence_budget` | `int` | `800` | Upper bound on memory tokens per turn (500 or more). |
| `store_timeout` | `float` | `30.0` | Seconds allowed for a background save. |
| `add_as_system_message` | `bool` | `True` | Add memories as a `developer` message instead of a `user` message. |
| `position` | `int \| None` | `None` | Where the memory message goes. `None`: just before the latest user message. |
| `max_memories` | `int \| None` | `None` | Optional cap on memories per turn; matched memories are kept first. |
| `conflict_note` | `str` | "If two memories…" | Tells the LLM that the more recent memory is the current truth. |
| `agent_name` | `str` | `"assistant"` | Speaker name stored with the agent's messages. |

## Usage

```python theme={null}
import os

from pipecat.pipeline.pipeline import Pipeline
from ormem_pipecat import OrmemMemoryService

memory = OrmemMemoryService(
    api_key=os.environ["ORMEM_API_KEY"],
    owner=caller_phone_number,
    session_id=call_id,
    user_name=caller_name,
)

pipeline = Pipeline(
    [
        transport.input(),
        stt,
        user_aggregator,
        memory,
        llm,
        tts,
        transport.output(),
        assistant_aggregator,
    ]
)
```

Pending saves are finished when the pipeline ends, so the end of a call is not
lost. A runnable two-call demo is in the repository: `examples/demo.py`.

## Compatibility

Tested with Pipecat v1.17.0. See the repository's changelog for the latest
tested version.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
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

# Harny Memory

> Harny gives every customer of an app their own AI agent. The pipecat-harny integration brings the part that knows each customer to Pipecat voice agents: long-term memory that keeps up when facts change.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [Harny](https://github.com/harny-ai)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/harny-ai/pipecat-harny)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

The `pipecat-harny` integration connects [Harny](https://harny.ai) to Pipecat voice pipelines. It ships one `FrameProcessor`: `HarnyMemoryService` sits between the user context aggregator and the LLM service. For each new user turn it recalls dated facts about the person, adds them to the LLM context as one developer message, and saves what the person said in the background.

> [card] [Source Repository](https://github.com/harny-ai/pipecat-harny)
>
> Source code, example bot, and issues for the Pipecat integration

> [card] [Website](https://harny.ai)
>
> Learn more about Harny

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-harny
```

Requires `pipecat-ai>=1.17.0` and Python 3.10+.

## Prerequisites

You do not need an account first. From the project folder:

```bash theme={null}
pip install harny
harny init --name "<business>" --about "<what the app does>" --customers "<who its customers are>"
```

That creates the app and saves `HARNY_API_KEY` to `.env` without printing it. Never print, log or commit the key.

## Configuration

### `HarnyMemoryService`

Inserted **after** the user context aggregator and **before** the LLM service.

**user** `str` *required*

Your own id for the person. The API reads only that person's memory, so one app key can serve every user safely.

**api\_key** `str` (default: None)

Harny app key (`fsa_`). Falls back to the `HARNY_API_KEY` environment variable.

**base\_url** `str` (default: None)

Harny API address. Falls back to `HARNY_API_URL`, else `https://api.harny.ai`.

**level** `str` (default: "medium")

How much evidence to recall: `low`, `medium`, `high` or `extra-high`.

**limit** `int` (default: None)

Most facts recalled per turn (1 to 200). Defaults to the API's own default.

**recall\_timeout\_secs** `float` (default: 2.0)

How long a turn waits for recall. On timeout the frame goes on without memory.

**save\_user\_messages** `bool` (default: True)

Save what the person says after each turn. The model's replies are never saved.

**position** `int` (default: 1)

Where in the context messages the recalled facts are inserted.

## Usage

```python theme={null}
from pipecat.pipeline.pipeline import Pipeline
from pipecat_harny import HarnyMemoryService

memory = HarnyMemoryService(user="nadia")  # reads HARNY_API_KEY; "nadia" is YOUR id for the person

pipeline = Pipeline([
    transport.input(),
    stt,
    user_aggregator,
    memory,
    llm,
    tts,
    transport.output(),
    assistant_aggregator,
])
```

> [!NOTE]
>
> A memory problem never fails the call. If recall is refused or too slow, the turn goes on without memory and one warning with the error code is logged.

## Compatibility

The integration requires `pipecat-ai>=1.17.0` and was tested with Pipecat v1.17.0, through `pipecat.tests.utils.run_test`. Check the [source repository](https://github.com/harny-ai/pipecat-harny) for the latest tested version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
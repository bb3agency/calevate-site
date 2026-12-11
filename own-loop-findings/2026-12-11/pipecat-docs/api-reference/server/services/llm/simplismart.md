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

# Simplismart LLM

> SimplismartLLMService generates chat completions with Simplismart's OpenAI-compatible Chat Completions API, extending BaseOpenAILLMService.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [simpli-smart](https://github.com/simpli-smart)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/simpli-smart/pipecat-simplismart)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`SimplismartLLMService` generates chat completions using
[Simplismart](https://simplismart.ai)'s OpenAI-compatible Chat Completions API.
It extends Pipecat's `OpenAILLMService`, so it supports the familiar streaming,
settings, and metrics patterns.

> [card] [Source Repository](https://github.com/simpli-smart/pipecat-simplismart)
>
> Source code, examples, and issues for the Simplismart integration

> [card] [Simplismart](https://simplismart.ai)
>
> Learn more about Simplismart's inference platform

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`.

```bash theme={null}
uv add pipecat-simplismart
```

## Prerequisites

### Simplismart Account Setup

Before using the Simplismart LLM service, you need a Simplismart account and an
API key (a JWT bearer token). See [Simplismart](https://simplismart.ai) to get
started.

### Required Environment Variables

* `SIMPLISMART_API_KEY`: Bearer JWT used to authenticate LLM requests.
* `SIMPLISMART_LLM_URL`: OpenAI-compatible base URL (default
  `https://api.simplismart.live`).

## Configuration

**api\_key** `str` *required*

Simplismart API key (JWT bearer token).

**base\_url** `str` (default: [https://api.simplismart.live](https://api.simplismart.live))

API base URL (no trailing path; the client appends `/v1/...`).

**model** `str` (default: None)

Deprecated convenience override for the model. Prefer setting the model via
`settings`.

**settings** `SimplismartLLMService.Settings` (default: None)

Runtime-updatable LLM settings, merged into the service defaults. The default
model is `"google/gemma-4-31B-it"`.

> [!NOTE]
>
> `SimplismartLLMService` extends Pipecat's `OpenAILLMService`, and its
> `Settings` inherit from `BaseOpenAILLMService.Settings`. See the [source
> repository](https://github.com/simpli-smart/pipecat-simplismart) for the
> authoritative, up-to-date list of settings.

## Usage

```python theme={null}
from pipecat_simplismart import SimplismartLLMService

llm = SimplismartLLMService(
    api_key="YOUR_KEY",
    base_url="https://api.simplismart.live",
    settings=SimplismartLLMService.Settings(model="google/gemma-4-31B-it"),
)

# ... add llm to your pipeline
```

## Compatibility

Tested with Pipecat v1.1.0 (`pipecat-ai>=0.0.86`). Check the [source
repository](https://github.com/simpli-smart/pipecat-simplismart) for the latest
tested version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
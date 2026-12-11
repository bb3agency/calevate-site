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

# Cerebras LLM

> CerebrasLLMService accesses Cerebras language models for chat completion via an OpenAI-compatible interface with streaming.

## Overview

`CerebrasLLMService` provides access to Cerebras's language models through an OpenAI-compatible interface. It inherits from `OpenAILLMService` and supports streaming responses, function calling, and context management with ultra-fast inference speeds.

> [card] [Cerebras LLM API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.cerebras.llm.html)
>
> Pipecat's API methods for Cerebras integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/function-calling/function-calling-cerebras.py)
>
> Complete example with function calling

> [card] [Cerebras Documentation](https://inference-docs.cerebras.ai/api-reference/chat-completions)
>
> Official Cerebras inference API documentation

> [card] [Cerebras Platform](https://cloud.cerebras.ai/)
>
> Access models and manage API keys

## Installation

To use Cerebras services, install the required dependency:

```bash theme={null}
uv add "pipecat-ai[cerebras]"
```

## Prerequisites

### Cerebras Account Setup

Before using Cerebras LLM services, you need:

1. **Cerebras Account**: Sign up at [Cerebras Cloud](https://cloud.cerebras.ai/)
2. **API Key**: Generate an API key from your account dashboard
3. **Model Selection**: Choose from available Cerebras models with ultra-fast inference

### Required Environment Variables

* `CEREBRAS_API_KEY`: Your Cerebras API key for authentication

## Configuration

**api\_key** `str` *required*

Cerebras API key for authentication. Raises `ValueError` when empty.

**base\_url** `str` (default: [https://api.cerebras.ai/v1](https://api.cerebras.ai/v1))

Base URL for Cerebras API endpoint.

**model** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=CerebrasLLMService.Settings(model=...)` instead.

**settings** `CerebrasLLMService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `CerebrasLLMService.Settings(...)`. These can be updated mid-conversation with `LLMUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

This service uses the same settings as `OpenAILLMService`. See [OpenAI LLM Settings](https://docs.pipecat.ai/api-reference/server/services/llm/openai.md#settings) for the full parameter reference. The default `model` is `"gpt-oss-120b"`.

## Usage

### Basic Setup

```python theme={null}
import os
from pipecat.services.cerebras.llm import CerebrasLLMService

llm = CerebrasLLMService(
    api_key=os.getenv("CEREBRAS_API_KEY"),
    settings=CerebrasLLMService.Settings(model="gpt-oss-120b"),
)
```

### With Custom Settings

```python theme={null}
from pipecat.services.cerebras.llm import CerebrasLLMService

llm = CerebrasLLMService(
    api_key=os.getenv("CEREBRAS_API_KEY"),
    settings=CerebrasLLMService.Settings(
        model="gpt-oss-120b",
        temperature=0.7,
        top_p=0.9,
        max_completion_tokens=1024,
    ),
)
```

## Notes

* Cerebras supports the full set of OpenAI chat completion parameters including `frequency_penalty`, `presence_penalty`, `max_tokens`, and `service_tier`.
* Cerebras is known for ultra-fast inference speeds on supported models.
* The service sends `developer`-role messages directly to Cerebras's developer instruction layer, which sits above user instructions in the prompt hierarchy.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
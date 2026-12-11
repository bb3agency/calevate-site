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

# Fireworks AI LLM

> FireworksLLMService accesses Fireworks AI language models with streaming and function calling via an OpenAI-compatible API.

## Overview

`FireworksLLMService` provides access to Fireworks AI's language models through an OpenAI-compatible interface. It inherits from `OpenAILLMService` and supports streaming responses, function calling, and context management with optimized inference infrastructure.

> [card] [Fireworks LLM API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.fireworks.llm.html)
>
> Pipecat's API methods for Fireworks AI integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/function-calling/function-calling-fireworks.py)
>
> Complete example with function calling

> [card] [Fireworks Documentation](https://docs.fireworks.ai/api-reference/post-chatcompletions)
>
> Official Fireworks AI API documentation and features

> [card] [Fireworks Platform](https://fireworks.ai/)
>
> Access models and manage API keys

## Installation

To use Fireworks AI services, install the required dependency:

```bash theme={null}
uv add "pipecat-ai[fireworks]"
```

## Prerequisites

### Fireworks AI Account Setup

Before using Fireworks AI LLM services, you need:

1. **Fireworks Account**: Sign up at [Fireworks AI](https://fireworks.ai/)
2. **API Key**: Generate an API key from your account dashboard
3. **Model Selection**: Choose from available open-source and proprietary models

### Required Environment Variables

* `FIREWORKS_API_KEY`: Your Fireworks AI API key for authentication

## Configuration

**api\_key** `str` *required*

Fireworks AI API key for authentication. Raises `ValueError` when empty.

**model** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=FireworksLLMService.Settings(model=...)` instead.

**settings** `FireworksLLMService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

**base\_url** `str` (default: [https://api.fireworks.ai/inference/v1](https://api.fireworks.ai/inference/v1))

Base URL for Fireworks API endpoint.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `FireworksLLMService.Settings(...)`. These can be updated mid-conversation with `LLMUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

This service uses the same settings as `OpenAILLMService`. See [OpenAI LLM Settings](https://docs.pipecat.ai/api-reference/server/services/llm/openai.md#settings) for the full parameter reference. The service defaults to `model="accounts/fireworks/models/nemotron-3-ultra-nvfp4"` when no model is specified.

## Usage

### Basic Setup

```python theme={null}
import os
from pipecat.services.fireworks.llm import FireworksLLMService

llm = FireworksLLMService(
    api_key=os.getenv("FIREWORKS_API_KEY"),
    settings=FireworksLLMService.Settings(
        model="accounts/fireworks/models/nemotron-3-ultra-nvfp4"
    ),
)
```

### With Custom Settings

```python theme={null}
from pipecat.services.fireworks.llm import FireworksLLMService

llm = FireworksLLMService(
    api_key=os.getenv("FIREWORKS_API_KEY"),
    settings=FireworksLLMService.Settings(
        model="accounts/fireworks/models/nemotron-3-ultra-nvfp4",
        temperature=0.7,
        top_p=0.9,
        max_tokens=1024,
    ),
)
```

## Notes

* `seed` and `max_completion_tokens` are not sent by this service, so they have no effect. Use `max_tokens` instead.
* Model identifiers use the `accounts/fireworks/models/` prefix format.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
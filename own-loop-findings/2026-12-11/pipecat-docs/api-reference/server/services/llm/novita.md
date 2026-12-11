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

# Novita AI LLM

> NovitaLLMService connects Pipecat to Novita AI's language model catalog through an OpenAI-compatible streaming interface.

## Overview

`NovitaLLMService` provides access to Novita AI's language models through an OpenAI-compatible interface. It inherits from `OpenAILLMService` and supports streaming responses, function calling, and context management with competitive pricing and a wide selection of open-source models.

> [card] [Novita LLM API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.novita.llm.html)
>
> Pipecat's API methods for Novita AI integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/function-calling/function-calling-novita.py)
>
> Complete example with function calling

> [card] [Novita AI Documentation](https://novita.ai/docs)
>
> Official Novita AI API documentation and features

> [card] [Novita AI Platform](https://novita.ai)
>
> Access models and manage API keys

## Installation

To use Novita AI services, install the required dependency:

```bash theme={null}
uv add "pipecat-ai[novita]"
```

## Prerequisites

### Novita AI Account Setup

Before using Novita AI LLM services, you need:

1. **Novita AI Account**: Sign up at [Novita AI](https://novita.ai)
2. **API Key**: Generate an API key from your account dashboard
3. **Model Selection**: Choose from a wide selection of open-source models

### Required Environment Variables

* `NOVITA_API_KEY`: Your Novita AI API key for authentication

## Configuration

**api\_key** `str` *required*

Novita AI API key for authentication. Raises `ValueError` when empty.

**base\_url** `str` (default: [https://api.novita.ai/openai](https://api.novita.ai/openai))

Base URL for Novita AI API endpoint.

**settings** `NovitaLLMService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

The constructor also accepts `default_headers`, `service_tier`,
`retry_on_timeout`, and `retry_timeout_secs`, as described for
[`OpenAILLMService`](https://docs.pipecat.ai/api-reference/server/services/llm/openai#configuration).

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `NovitaLLMService.Settings(...)`. These can be updated mid-conversation with `LLMUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

This service uses the same settings as `OpenAILLMService`. See [OpenAI LLM Settings](https://docs.pipecat.ai/api-reference/server/services/llm/openai.md#settings) for the full parameter reference.

The default model is `"deepseek/deepseek-v4.1-flash"`.

## Usage

### Basic Setup

```python theme={null}
import os
from pipecat.services.novita.llm import NovitaLLMService

llm = NovitaLLMService(
    api_key=os.getenv("NOVITA_API_KEY"),
)
```

### With Custom Settings

```python theme={null}
llm = NovitaLLMService(
    api_key=os.getenv("NOVITA_API_KEY"),
    settings=NovitaLLMService.Settings(
        model="deepseek/deepseek-v4.1-flash",
        temperature=0.7,
        max_tokens=500,
    ),
)
```

### With Function Calling

```python theme={null}
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.services.llm_service import FunctionCallParams

# A direct function: schema is auto-derived from the signature and docstring
async def get_weather(params: FunctionCallParams, location: str):
    """Get the current weather.

    Args:
        location: The city and state, e.g. "San Francisco, CA".
    """
    await params.result_callback({"temperature": "75", "conditions": "sunny"})

llm = NovitaLLMService(
    api_key=os.getenv("NOVITA_API_KEY"),
)

context = LLMContext(tools=[get_weather])
```

## Notes

* Novita AI provides an OpenAI-compatible API, so all OpenAI features and patterns work with this service
* The service supports streaming responses, function calling, and other OpenAI-compatible features
* Model selection depends on your Novita AI account access and pricing tier


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
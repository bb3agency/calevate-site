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

# Inception LLM

> InceptionLLMService serves Inception's Mercury-3 diffusion-based reasoning model via an OpenAI-compatible interface.

## Deprecated: InceptionLLMService

> [!WARNING]
>
> *Deprecated since 1.17.0, removed in 2.0.0 or in an earlier release after
> December 28, 2026.* No replacement. Inception stops serving the Mercury API
> after that date.

## Overview

`InceptionLLMService` provides access to Inception's Mercury-3 diffusion-based reasoning model through an OpenAI-compatible interface. It inherits from `OpenAILLMService` and supports streaming responses, function calling, and context management with advanced reasoning capabilities.

> [card] [Inception LLM API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.inception.llm.html)
>
> Pipecat's API methods for Inception integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/function-calling/function-calling-inception.py)
>
> Complete example with function calling

> [card] [Inception Labs](https://inceptionlabs.ai/)
>
> Access models and manage API keys

## Installation

To use Inception services, install the required dependency:

```bash theme={null}
uv add "pipecat-ai[inception]"
```

## Prerequisites

### Inception Account Setup

Before using Inception LLM services, you need:

1. **Inception Account**: Sign up at [Inception Labs](https://inceptionlabs.ai/)
2. **API Key**: Generate an API key from your account dashboard
3. **Model Selection**: Access to Mercury-3, Inception's diffusion-based reasoning model

### Required Environment Variables

* `INCEPTION_API_KEY`: Your Inception API key for authentication

## Configuration

**api\_key** `str` *required*

Inception API key for authentication. Raises `ValueError` when empty.

**base\_url** `str` (default: [https://api.inceptionlabs.ai/v1](https://api.inceptionlabs.ai/v1))

Base URL for Inception API endpoint.

**settings** `InceptionLLMService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `InceptionLLMService.Settings(...)`. These can be updated mid-conversation with `LLMUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

This service extends `OpenAILLMService.Settings` with Inception-specific parameters:

**model** `str` (default: mercury-3)

Model identifier to use. Defaults to "mercury-3", Inception's diffusion-based
reasoning model.

**reasoning\_effort** `Literal['instant', 'low', 'medium', 'high'] | None` (default: None)

Controls how much reasoning the model applies. Options are "instant", "low",
"medium", or "high". When unset, the parameter is omitted and Inception's
server-side default applies.

**realtime** `bool | None` (default: True)

When True, reduces time to first diffusion block (TTFT) for faster initial
response times. When `None`, the parameter is omitted.

For additional settings inherited from OpenAI, see [OpenAI LLM Settings](https://docs.pipecat.ai/api-reference/server/services/llm/openai.md#settings).

## Usage

### Basic Setup

```python theme={null}
import os
from pipecat.services.inception.llm import InceptionLLMService

llm = InceptionLLMService(
    api_key=os.getenv("INCEPTION_API_KEY"),
)
```

### With Custom Settings

```python theme={null}
from pipecat.services.inception.llm import InceptionLLMService

llm = InceptionLLMService(
    api_key=os.getenv("INCEPTION_API_KEY"),
    settings=InceptionLLMService.Settings(
        model="mercury-3",
        reasoning_effort="instant",
        realtime=True,
        temperature=0.7,
        max_tokens=2048,
    ),
)
```

### With Function Calling

```python theme={null}
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.services.inception.llm import InceptionLLMService
from pipecat.services.llm_service import FunctionCallParams

# A direct function: schema is auto-derived from the signature and docstring
async def get_weather(params: FunctionCallParams, location: str):
    """Get the current weather.

    Args:
        location: The city and state, e.g. "San Francisco, CA".
    """
    await params.result_callback({"temperature": "75", "conditions": "sunny"})

llm = InceptionLLMService(
    api_key=os.getenv("INCEPTION_API_KEY"),
    settings=InceptionLLMService.Settings(
        reasoning_effort="low",
    ),
)

context = LLMContext(tools=[get_weather])
```

## Notes

* Inception does not support the `"developer"` message role, so the service sends `"developer"` messages as `"user"` messages.
* The Mercury-3 model uses a diffusion-based reasoning approach, which can be controlled via the `reasoning_effort` parameter.
* Setting `realtime=True` optimizes for lower time-to-first-token at the potential cost of reasoning depth.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
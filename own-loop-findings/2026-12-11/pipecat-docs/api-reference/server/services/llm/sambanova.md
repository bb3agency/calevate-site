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

# SambaNova LLM

> SambaNovaLLMService connects to SambaNova language models through an OpenAI-compatible interface with streaming support.

## Overview

`SambaNovaLLMService` provides access to SambaNova's language models through an OpenAI-compatible interface. It inherits from `OpenAILLMService` and supports streaming responses, function calling, and context management with SambaNova's high-performance inference platform.

> [card] [SambaNova LLM API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.sambanova.llm.html)
>
> Pipecat's API methods for SambaNova integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/function-calling/function-calling-sambanova.py)
>
> Complete example with function calling

> [card] [SambaNova Documentation](https://docs.sambanova.ai/)
>
> Official SambaNova API documentation and features

> [card] [SambaNova Cloud](https://cloud.sambanova.ai/?utm_source=pipecat\&utm_medium=external\&utm_campaign=cloud_signup)
>
> Access models and manage API keys

## Installation

To use SambaNova services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[sambanova]"
```

## Prerequisites

### SambaNova Account Setup

Before using SambaNova LLM services, you need:

1. **SambaNova Account**: Sign up at [SambaNova Cloud](https://cloud.sambanova.ai/?utm_source=pipecat\&utm_medium=external\&utm_campaign=cloud_signup)
2. **API Key**: Generate an API key from your account dashboard
3. **Model Selection**: Choose from available high-performance models

### Required Environment Variables

* `SAMBANOVA_API_KEY`: Your SambaNova API key for authentication

## Configuration

**api\_key** `str` *required*

SambaNova API key for authentication. Raises `ValueError` when empty.

**model** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=SambaNovaLLMService.Settings(model=...)` instead.

**settings** `SambaNovaLLMService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

**base\_url** `str` (default: [https://api.sambanova.ai/v1](https://api.sambanova.ai/v1))

Base URL for SambaNova API endpoint.

The constructor also accepts `default_headers`, `retry_on_timeout`, and
`retry_timeout_secs`, as described for
[`OpenAILLMService`](https://docs.pipecat.ai/api-reference/server/services/llm/openai#configuration).
`service_tier` is accepted but not sent, so it has no effect.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `SambaNovaLLMService.Settings(...)`. These can be updated mid-conversation with `LLMUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

This service uses the same settings as `OpenAILLMService`. See [OpenAI LLM Settings](https://docs.pipecat.ai/api-reference/server/services/llm/openai.md#settings) for the full parameter reference.

The default model is `"gemma-4-31B-it"`.

## Usage

### Basic Setup

```python theme={null}
import os
from pipecat.services.sambanova.llm import SambaNovaLLMService

llm = SambaNovaLLMService(
    api_key=os.getenv("SAMBANOVA_API_KEY"),
    settings=SambaNovaLLMService.Settings(model="gemma-4-31B-it"),
)
```

### With Custom Settings

```python theme={null}
from pipecat.services.sambanova.llm import SambaNovaLLMService

llm = SambaNovaLLMService(
    api_key=os.getenv("SAMBANOVA_API_KEY"),
    settings=SambaNovaLLMService.Settings(
        model="gemma-4-31B-it",
        temperature=0.7,
        top_p=0.9,
        max_tokens=1024,
    ),
)
```

## Notes

* SambaNova does not support the `developer` message role. Messages with this role are sent as `user` messages.
* A tool call that arrives with empty arguments (rather than `{}`) is skipped, so its function handler doesn't run. When that call is the last one in the response, none of the response's tool calls run.
* Token usage reporting includes `cache_read_input_tokens` and `reasoning_tokens` when available from the provider.
* SambaNova is known for high-throughput inference on large language models.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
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

# DeepSeek LLM

> DeepSeekLLMService accesses DeepSeek language models through an OpenAI-compatible interface, inheriting from OpenAILLMService.

## Overview

`DeepSeekLLMService` provides access to DeepSeek's language models through an OpenAI-compatible interface. It inherits from `OpenAILLMService` and supports streaming responses, function calling, and context management with advanced reasoning capabilities.

> [card] [DeepSeek LLM API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.deepseek.llm.html)
>
> Pipecat's API methods for DeepSeek integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/function-calling/function-calling-deepseek.py)
>
> Complete example with function calling

> [card] [DeepSeek Documentation](https://api-docs.deepseek.com/api/create-chat-completion)
>
> Official DeepSeek API documentation and features

> [card] [DeepSeek Platform](https://platform.deepseek.com/)
>
> Access models and manage API keys

## Installation

To use DeepSeek services, install the required dependency:

```bash theme={null}
uv add "pipecat-ai[deepseek]"
```

## Prerequisites

### DeepSeek Account Setup

Before using DeepSeek LLM services, you need:

1. **DeepSeek Account**: Sign up at [DeepSeek Platform](https://platform.deepseek.com/)
2. **API Key**: Generate an API key from your account dashboard
3. **Model Selection**: Choose from available DeepSeek models with reasoning capabilities

### Required Environment Variables

* `DEEPSEEK_API_KEY`: Your DeepSeek API key for authentication

## Configuration

**api\_key** `str` *required*

DeepSeek API key for authentication. Raises `ValueError` when empty.

**base\_url** `str` (default: [https://api.deepseek.com/v1](https://api.deepseek.com/v1))

Base URL for DeepSeek API endpoint.

**model** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=DeepSeekLLMService.Settings(model=...)` instead.

**settings** `DeepSeekLLMService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `DeepSeekLLMService.Settings(...)`. These can be updated mid-conversation with `LLMUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

**thinking** `DeepSeekLLMService.ThinkingConfig | None` (default: DeepSeekThinkingConfig(type='disabled'))

Thinking mode configuration. The service defaults this to disabled: DeepSeek's V4 models otherwise run a reasoning pass before every answer, which delays the first spoken token. Set `DeepSeekThinkingConfig(type="enabled")` to turn it on, or `None` to leave the choice to DeepSeek's own default.

**ThinkingConfig fields:**

* `type` (str): Thinking mode. DeepSeek's V4 models think before answering unless `"disabled"` turns it off, which for real-time voice cuts the time to the first answer token. Values: `"enabled"`, `"disabled"`.

This service also inherits settings from `OpenAILLMService`. See [OpenAI LLM Settings](https://docs.pipecat.ai/api-reference/server/services/llm/openai.md#settings) for the full parameter reference. The service defaults to `model="deepseek-flash"` when no model is specified.

## Usage

### Basic Setup

```python theme={null}
import os
from pipecat.services.deepseek.llm import DeepSeekLLMService

llm = DeepSeekLLMService(
    api_key=os.getenv("DEEPSEEK_API_KEY"),
    settings=DeepSeekLLMService.Settings(
        model="deepseek-flash",
    ),
)
```

### With Custom Settings

```python theme={null}
from pipecat.services.deepseek.llm import DeepSeekLLMService

llm = DeepSeekLLMService(
    api_key=os.getenv("DEEPSEEK_API_KEY"),
    settings=DeepSeekLLMService.Settings(
        model="deepseek-flash",
        temperature=0.7,
        top_p=0.9,
        max_tokens=2048,
    ),
)
```

### With Thinking Mode Enabled

```python theme={null}
from pipecat.services.deepseek.llm import DeepSeekLLMService

llm = DeepSeekLLMService(
    api_key=os.getenv("DEEPSEEK_API_KEY"),
    settings=DeepSeekLLMService.Settings(
        model="deepseek-flash",
        thinking=DeepSeekLLMService.ThinkingConfig(type="enabled"),
    ),
)
```

## Notes

* `seed` and `max_completion_tokens` are not sent by this service, so they have no effect. Use `max_tokens` instead.
* `run_inference()` ignores `response_schema` with a warning, so the reply isn't constrained to the schema.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
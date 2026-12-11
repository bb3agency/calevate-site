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

# Groq LLM

> GroqLLMService runs chat completions on Groq's high-speed inference API through an OpenAI-compatible interface.

## Overview

`GroqLLMService` provides access to Groq's language models through an OpenAI-compatible interface. It inherits from `OpenAILLMService` and supports streaming responses, function calling, and context management with ultra-fast inference speeds.

> [card] [Groq LLM API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.groq.llm.html)
>
> Pipecat's API methods for Groq integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/function-calling/function-calling-groq.py)
>
> Complete example with function calling

> [card] [Groq Documentation](https://console.groq.com/docs/api-reference#chat-create)
>
> Official Groq API documentation and features

> [card] [Groq Console](https://console.groq.com/)
>
> Access models and manage API keys

## Installation

To use Groq services, install the required dependency:

```bash theme={null}
uv add "pipecat-ai[groq]"
```

## Prerequisites

### Groq Account Setup

Before using Groq LLM services, you need:

1. **Groq Account**: Sign up at [Groq Console](https://console.groq.com/)
2. **API Key**: Generate an API key from your console dashboard
3. **Model Selection**: Choose from available models with ultra-fast inference

### Required Environment Variables

* `GROQ_API_KEY`: Your Groq API key for authentication

## Configuration

**api\_key** `str` *required*

Groq API key for authentication. Raises `ValueError` when empty.

**base\_url** `str` (default: [https://api.groq.com/openai/v1](https://api.groq.com/openai/v1))

Base URL for Groq API endpoint.

**model** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=GroqLLMService.Settings(model=...)` instead.

**settings** `GroqLLMService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

The constructor also accepts `default_headers`, `service_tier`,
`retry_on_timeout`, and `retry_timeout_secs`, as described for
[`OpenAILLMService`](https://docs.pipecat.ai/api-reference/server/services/llm/openai#configuration).

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `GroqLLMService.Settings(...)`. These can be updated mid-conversation with `LLMUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

This service extends `OpenAILLMService` settings with Groq-specific parameters. See [OpenAI LLM Settings](https://docs.pipecat.ai/api-reference/server/services/llm/openai.md#settings) for inherited parameters.

The default model is `"openai/gpt-oss-120b"`.

**reasoning\_effort** `Literal["none", "default", "low", "medium", "high"] | None` (default: None)

Controls how much the model thinks before answering. Which values a model accepts varies: `"low"`, `"medium"` and `"high"` on the GPT-OSS models and `qwen/qwen3.8-27b`, `"none"` and `"default"` on the Qwen models, and the non-reasoning models reject the parameter altogether. `"none"` also keeps a Qwen model's reasoning out of the spoken response, which Groq otherwise streams inline in `<think>` tags. When unset, Groq's per-model default applies.

## Usage

### Basic Setup

```python theme={null}
import os
from pipecat.services.groq.llm import GroqLLMService

llm = GroqLLMService(
    api_key=os.getenv("GROQ_API_KEY"),
    settings=GroqLLMService.Settings(model="openai/gpt-oss-120b"),
)
```

### With Custom Settings

```python theme={null}
from pipecat.services.groq.llm import GroqLLMService

llm = GroqLLMService(
    api_key=os.getenv("GROQ_API_KEY"),
    settings=GroqLLMService.Settings(
        model="openai/gpt-oss-120b",
        temperature=0.7,
        top_p=0.9,
        max_completion_tokens=1024,
        reasoning_effort="medium",
    ),
)
```

## Notes

* Groq provides ultra-fast inference using custom LPU (Language Processing Unit) hardware.
* Groq fully supports the OpenAI-compatible parameter set inherited from `OpenAILLMService`.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
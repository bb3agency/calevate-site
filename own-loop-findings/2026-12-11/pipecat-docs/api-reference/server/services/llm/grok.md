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

# Grok LLM

> GrokLLMService accesses xAI's Grok language models through an OpenAI-compatible interface with streaming and function calling.

## Overview

`GrokLLMService` provides access to Grok's language models through an OpenAI-compatible interface. It inherits from `OpenAILLMService` and supports streaming responses, function calling, and context management with Grok's unique reasoning capabilities.

> [card] [Grok LLM API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.xai.llm.html)
>
> Pipecat's API methods for Grok integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/function-calling/function-calling-grok.py)
>
> Complete example with function calling

> [card] [Grok Documentation](https://docs.x.ai/docs/api-reference#chat-completions)
>
> Official Grok API documentation and features

> [card] [X.AI Platform](https://console.x.ai/)
>
> Access Grok models and manage API keys

## Installation

To use Grok services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[grok]"
```

## Prerequisites

### Grok Account Setup

Before using Grok LLM services, you need:

1. **X.AI Account**: Sign up at [X.AI Console](https://console.x.ai/)
2. **API Key**: Generate an API key from your console dashboard
3. **Model Selection**: Choose from available Grok models

### Required Environment Variables

* `XAI_API_KEY`: Your X.AI API key for authentication

## Configuration

**api\_key** `str` *required*

X.AI API key for authentication. Raises `ValueError` when empty.

**base\_url** `str` (default: [https://api.x.ai/v1](https://api.x.ai/v1))

Base URL for Grok API endpoint.

**model** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=GrokLLMService.Settings(model=...)` instead.

**settings** `GrokLLMService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `GrokLLMService.Settings(...)`. These can be updated mid-conversation with `LLMUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

**reasoning\_effort** `Literal['none', 'low', 'medium', 'high', 'xhigh'] | None` (default: None)

How much the model thinks before answering. Accepted values vary by model:
`"low"`, `"medium"`, and `"high"` on the Grok 4 reasoning models, `"xhigh"` on
`grok-4.6` and later, and `"none"` on models that can turn reasoning off. The
non-reasoning models, including the default model, reject the parameter. When
unset, xAI's per-model default applies.

**guidelines** `list[dict[str, Any]] | None` (default: None)

Per-category content guidelines, for example
`[{"type": "policy", "category": "profanity", "behavior": "decline"}]`. xAI
documents the categories `"nsfw"`, `"violence"`, and `"profanity"` and the
behavior `"decline"`. A category left out keeps the model's default handling.
Multi-agent models reject guidelines. When unset, xAI's default moderation
applies.

This service also inherits settings from `OpenAILLMService`. See [OpenAI LLM Settings](https://docs.pipecat.ai/api-reference/server/services/llm/openai.md#settings) for additional parameters. The service defaults to `model="grok-4.20-non-reasoning"` when no model is specified.

## Usage

### Basic Setup

```python theme={null}
import os
from pipecat.services.xai.llm import GrokLLMService

llm = GrokLLMService(
    api_key=os.getenv("XAI_API_KEY"),
)
```

### With Custom Settings

```python theme={null}
from pipecat.services.xai.llm import GrokLLMService

llm = GrokLLMService(
    api_key=os.getenv("XAI_API_KEY"),
    settings=GrokLLMService.Settings(
        model="grok-4.6",
        temperature=0.7,
        top_p=0.9,
        max_completion_tokens=1024,
        reasoning_effort="low",
    ),
)
```

## Notes

* Token usage is reported once per completion at the end of each request.
* Grok supports prompt caching and reasoning tokens, which are tracked in usage metrics when available.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
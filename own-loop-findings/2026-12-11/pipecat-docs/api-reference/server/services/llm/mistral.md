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

# Mistral LLM

> MistralLLMService accesses Mistral language models through an OpenAI-compatible interface, inheriting OpenAILLMService streaming.

## Overview

`MistralLLMService` provides access to Mistral's language models through an OpenAI-compatible interface. It inherits from `OpenAILLMService` and supports streaming responses, function calling, and vision with Mistral-specific optimizations for tool use and message handling.

> [card] [Mistral LLM API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.mistral.llm.html)
>
> Pipecat's API methods for Mistral integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/function-calling/function-calling-mistral.py)
>
> Complete example with function calling

> [card] [Mistral Documentation](https://docs.mistral.ai/api/)
>
> Official Mistral API documentation and features

## Installation

To use Mistral services, install the required dependency:

```bash theme={null}
uv add "pipecat-ai[mistral]"
```

## Prerequisites

### Mistral Account Setup

Before using Mistral LLM services, you need:

1. **Mistral Account**: Sign up through the [Mistral Studio](https://mistral.ai/)
2. **API Key**: Generate an API key from your console dashboard
3. **Model Selection**: Choose from available models (Mistral Small, Mistral Large, etc.)

### Required Environment Variables

* `MISTRAL_API_KEY`: Your Mistral API key for authentication

## Configuration

**api\_key** `str` *required*

Mistral API key for authentication. Raises `ValueError` when empty.

**base\_url** `str` (default: [https://api.mistral.ai/v1](https://api.mistral.ai/v1))

Base URL for Mistral API endpoint.

**model** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=MistralLLMService.Settings(model=...)` instead.

**settings** `MistralLLMService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `MistralLLMService.Settings(...)`. These can be updated mid-conversation with `LLMUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

This service uses the same settings as `OpenAILLMService`. See [OpenAI LLM Settings](https://docs.pipecat.ai/api-reference/server/services/llm/openai.md#settings) for the full parameter reference. `max_completion_tokens` is not sent by this service, so it has no effect. Use `max_tokens` instead.

## Usage

### Basic Setup

```python theme={null}
import os
from pipecat.services.mistral.llm import MistralLLMService

llm = MistralLLMService(
    api_key=os.getenv("MISTRAL_API_KEY"),
    settings=MistralLLMService.Settings(model="mistral-small-latest"),
)
```

### With Custom Settings

```python theme={null}
from pipecat.services.mistral.llm import MistralLLMService

llm = MistralLLMService(
    api_key=os.getenv("MISTRAL_API_KEY"),
    settings=MistralLLMService.Settings(
        model="mistral-large-latest",
        temperature=0.7,
        top_p=0.9,
        max_tokens=1024,
    ),
)
```

### Updating Settings at Runtime

```python theme={null}
from pipecat.frames.frames import LLMUpdateSettingsFrame
from pipecat.services.mistral.llm import MistralLLMSettings

await worker.queue_frame(
    LLMUpdateSettingsFrame(
        delta=MistralLLMSettings(
            temperature=0.3,
            max_tokens=512,
        )
    )
)
```

## Notes

* **Function calling**: Mistral supports tool/function calling. The service includes deduplication logic to prevent repeated execution of the same function calls across conversation turns.
* **Mistral API constraints**: The service automatically handles Mistral-specific requirements, such as ensuring tool result messages are followed by an assistant message and that system messages appear only at the start of the conversation.
* **Vision**: Supports image inputs via base64-encoded JPEG content.
* **Default model**: `mistral-small-latest` is used when no model is specified.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
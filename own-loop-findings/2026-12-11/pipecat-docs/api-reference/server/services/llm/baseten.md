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

# Baseten LLM

> BasetenLLMService connects to Baseten Model APIs and dedicated deployments, inheriting OpenAILLMService's streaming and tools.

## Overview

`BasetenLLMService` provides access to Baseten's Model APIs and dedicated deployments through an OpenAI-compatible interface. It inherits from `OpenAILLMService` and supports streaming responses, function calling, and context management.

Baseten's Model APIs offer serverless access to open-weights models including GLM, Kimi, DeepSeek, Nemotron, and gpt-oss. For dedicated deployments running on your own GPUs, point `base_url` to your deployment's endpoint.

> [card] [Baseten LLM API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.baseten.llm.html)
>
> Pipecat's API methods for Baseten integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/function-calling/function-calling-baseten.py)
>
> Complete example with function calling

> [card] [Baseten Documentation](https://docs.baseten.co/)
>
> Official Baseten API documentation

> [card] [Baseten Console](https://app.baseten.co/)
>
> Access models and manage API keys

## Installation

To use Baseten services, install the required dependency:

```bash theme={null}
uv add "pipecat-ai[baseten]"
```

## Prerequisites

### Baseten Account Setup

Before using Baseten LLM services, you need:

1. **Baseten Account**: Sign up at [Baseten](https://www.baseten.co/)
2. **API Key**: Generate an API key from your account dashboard
3. **Model Selection**: Choose from available Model APIs or deploy your own model

### Required Environment Variables

* `BASETEN_API_KEY`: Your Baseten API key for authentication

## Configuration

**api\_key** `str` *required*

Baseten API key for authentication. Raises `ValueError` when empty.

**base\_url** `str` (default: [https://inference.baseten.co/v1](https://inference.baseten.co/v1))

Base URL for Baseten API endpoint. Use the default for serverless Model APIs,
or set to your dedicated deployment's `/sync/v1` URL to use a model running on
your own GPUs.

**settings** `BasetenLLMService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

The constructor also accepts `default_headers`, `service_tier`,
`retry_on_timeout`, and `retry_timeout_secs`, as described for
[`OpenAILLMService`](https://docs.pipecat.ai/api-reference/server/services/llm/openai#configuration).

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `BasetenLLMService.Settings(...)`. These can be updated mid-conversation with `LLMUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

This service uses the same settings as `OpenAILLMService`. See [OpenAI LLM Settings](https://docs.pipecat.ai/api-reference/server/services/llm/openai.md#settings) for the full parameter reference.

The default model is `zai-org/GLM-5.3`.

## Usage

### Basic Setup

```python theme={null}
import os
from pipecat.services.baseten.llm import BasetenLLMService

llm = BasetenLLMService(
    api_key=os.getenv("BASETEN_API_KEY"),
    settings=BasetenLLMService.Settings(
        model="zai-org/GLM-5.3",
    ),
)
```

### With Custom Settings

```python theme={null}
from pipecat.services.baseten.llm import BasetenLLMService

llm = BasetenLLMService(
    api_key=os.getenv("BASETEN_API_KEY"),
    settings=BasetenLLMService.Settings(
        model="zai-org/GLM-5.3",
        temperature=0.7,
        max_completion_tokens=1024,
        system_instruction="You are a helpful assistant in a voice conversation. Your responses will be spoken aloud, so avoid emojis, bullet points, or other formatting that can't be spoken. Respond to what the user said in a creative, helpful, and brief way.",
    ),
)
```

### Using a Dedicated Deployment

To use a model running on your own dedicated GPUs, point `base_url` to your deployment's endpoint:

```python theme={null}
llm = BasetenLLMService(
    api_key=os.getenv("BASETEN_API_KEY"),
    base_url="https://model-{model_id}.api.baseten.co/environments/production/sync/v1",
    settings=BasetenLLMService.Settings(
        model="Qwen/Qwen2.5-3B-Instruct",
    ),
)
```

## Notes

* **Model APIs vs. Dedicated Deployments**: The default `base_url` connects to Baseten's serverless Model APIs. For dedicated deployments on your own GPUs, set `base_url` to your deployment's `/sync/v1` endpoint URL.
* **Token Usage Reporting**: Token usage is reported once per completion at the end of processing.
* **Message Roles**: Baseten supports `system`, `user`, `assistant`, and `tool` message roles. The `developer` role is not supported, so messages with this role are sent as `user` messages.
* **OpenAI Compatibility**: Baseten fully supports the OpenAI-compatible parameter set inherited from `OpenAILLMService`, including function calling and streaming responses.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
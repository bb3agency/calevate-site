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

# Crusoe LLM

> CrusoeLLMService generates chat completions on Crusoe Cloud's Managed Inference API, OpenAI-compatible with streaming support.

## Overview

`CrusoeLLMService` provides chat completion capabilities using Crusoe Cloud's Managed Inference API with OpenAI-compatible interface. It supports streaming responses and function calling.

> [card] [Crusoe LLM API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.crusoe.llm.html)
>
> Pipecat's API methods for Crusoe integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/function-calling/function-calling-crusoe.py)
>
> Function calling example with Crusoe

> [card] [Crusoe Documentation](https://crusoe.ai/)
>
> Official Crusoe documentation

> [card] [Crusoe Cloud](https://crusoe.ai/)
>
> Access models and manage API keys

## Installation

To use Crusoe LLM services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[crusoe]"
```

## Prerequisites

### Crusoe Account Setup

Before using Crusoe LLM services, you need:

1. **Crusoe Account**: Sign up at [Crusoe Cloud](https://crusoe.ai/)
2. **API Key**: Generate an API key from your account dashboard
3. **Model Selection**: Choose from available models (default: `openai/gpt-oss-120b`)

### Required Environment Variables

* `CRUSOE_API_KEY`: Your Crusoe API key for authentication

## Configuration

**api\_key** `str` *required*

The API key for accessing Crusoe's Managed Inference API. Raises `ValueError`
when empty.

**base\_url** `str` (default: [https://api.inference.crusoecloud.com/v1/](https://api.inference.crusoecloud.com/v1/))

The base URL for the Crusoe API. Override if using a different endpoint.

**settings** `CrusoeLLMService.Settings` (default: None)

Runtime-configurable model settings. See [Settings](#settings) below.

The constructor also accepts `default_headers`, `service_tier`,
`retry_on_timeout`, and `retry_timeout_secs`, as described for
[`OpenAILLMService`](https://docs.pipecat.ai/api-reference/server/services/llm/openai#configuration).

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `CrusoeLLMService.Settings(...)`. These can be updated mid-conversation with `LLMUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"openai/gpt-oss-120b"` | Crusoe model identifier. Check Crusoe Cloud for available models. |
| `system_instruction` | `str` | `None` | System instruction/prompt for the model. |
| `temperature` | `float` | `NOT_GIVEN` | Sampling temperature (0.0 to 2.0). Lower values are more focused, higher are creative. |
| `max_tokens` | `int` | `NOT_GIVEN` | Maximum tokens to generate. |
| `top_p` | `float` | `NOT_GIVEN` | Top-p (nucleus) sampling (0.0 to 1.0). Controls diversity of output. |
| `top_k` | `int` | `None` | Top-k sampling parameter. Not sent by this service, so it has no effect. |
| `frequency_penalty` | `float` | `NOT_GIVEN` | Penalty for frequent tokens (-2.0 to 2.0). Positive values discourage repetition. |
| `presence_penalty` | `float` | `NOT_GIVEN` | Penalty for new topics (-2.0 to 2.0). Positive values encourage new topics. |
| `seed` | `int` | `NOT_GIVEN` | Random seed for deterministic outputs. |
| `max_completion_tokens` | `int` | `NOT_GIVEN` | Maximum completion tokens to generate. |

> [!NOTE]
>
> `NOT_GIVEN` values are omitted from the API request entirely, letting the
> Crusoe API use its own defaults. This is different from `None`, which would be
> sent explicitly.

## Usage

### Basic Setup

```python theme={null}
import os
from pipecat.services.crusoe.llm import CrusoeLLMService

llm = CrusoeLLMService(
    api_key=os.getenv("CRUSOE_API_KEY"),
)
```

### With Custom Settings

```python theme={null}
import os
from pipecat.services.crusoe.llm import CrusoeLLMService

llm = CrusoeLLMService(
    api_key=os.getenv("CRUSOE_API_KEY"),
    settings=CrusoeLLMService.Settings(
        model="openai/gpt-oss-120b",
        temperature=0.7,
        max_tokens=1000,
    ),
)
```

### Updating Settings at Runtime

Model settings can be changed mid-conversation using `LLMUpdateSettingsFrame`:

```python theme={null}
from pipecat.frames.frames import LLMUpdateSettingsFrame
from pipecat.services.crusoe.llm import CrusoeLLMSettings

await worker.queue_frame(
    LLMUpdateSettingsFrame(
        delta=CrusoeLLMSettings(
            temperature=0.3,
        )
    )
)
```

## Notes

* **OpenAI Compatibility**: Crusoe's API is OpenAI-compatible, allowing use of familiar patterns and parameters.
* **Function Calling**: Supports OpenAI-style tool/function calling format.
* **Streaming**: Supports streaming responses for real-time interaction.
* **Developer Role**: Crusoe does not support the `developer` message role. Messages with this role are sent as `user` messages.

## Event Handlers

`CrusoeLLMService` supports the following event handlers, inherited from [LLMService](https://docs.pipecat.ai/api-reference/server/events/service-events.md):

| Event | Description |
| - | - |
| `on_completion_timeout` | Called when an LLM completion request times out |
| `on_function_calls_started` | Called when function calls are received and execution is about to start |
| `on_function_calls_cancelled` | Called after one or more in-progress function calls are cancelled |

```python theme={null}
@llm.event_handler("on_completion_timeout")
async def on_completion_timeout(service):
    print("LLM completion timed out")
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
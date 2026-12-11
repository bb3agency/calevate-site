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

# Sarvam AI LLM

> SarvamLLMService generates chat completions on Sarvam AI's OpenAI-compatible API with streaming and function calling.

## Overview

`SarvamLLMService` provides chat completion capabilities using Sarvam's API with OpenAI-compatible interface. It supports streaming responses, function calling, and Sarvam-specific features like wiki grounding and configurable reasoning effort levels.

> [card] [Sarvam LLM API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.sarvam.llm.html)
>
> Pipecat's API methods for Sarvam integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/function-calling/function-calling-sarvam.py)
>
> Function calling example with Sarvam

> [card] [Sarvam Documentation](https://sarvam.ai/)
>
> Official Sarvam documentation

> [card] [Sarvam Platform](https://dashboard.sarvam.ai/)
>
> Access models and manage API keys

## Installation

To use Sarvam LLM services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[sarvam]"
```

## Prerequisites

### Sarvam Account Setup

Before using Sarvam LLM services, you need:

1. **Sarvam Account**: Sign up at [Sarvam](https://sarvam.ai/)
2. **API Key**: Generate an API key from your account dashboard
3. **Model**: The service supports `deepseekv4.1-flash`, `deepseekv4.1-flash-1017`, `deepseekv4.1-flash-1017-interactive`, `gemma4`, `glm5.3`, `glm5.3-flash`, `sarvam-105b`, and `sarvam-105b-conversations` models

### Required Environment Variables

* `SARVAM_API_KEY`: Your Sarvam API key for authentication

## Configuration

**api\_key** `str` *required*

Sarvam API key used for both OpenAI auth and Sarvam subscription header.
Raises `ValueError` when empty.

**base\_url** `str | None` (default: None)

Sarvam OpenAI-compatible base URL. When `None`, resolved from the model at
construction: `/v1` for `sarvam-105b-conversations`, `/v2` for all other
models. Changing `model` at runtime does not change the endpoint. Override if
using a different endpoint.

**settings** `SarvamLLMService.Settings` (default: None)

Runtime-configurable model settings. See [Settings](#settings) below.

**default\_headers** `Mapping[str, str]` (default: None)

Additional HTTP headers to include in every request.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `SarvamLLMService.Settings(...)`. These can be updated mid-conversation with `LLMUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"sarvam-105b"` | Sarvam model identifier. Supported models: `deepseekv4.1-flash`, `deepseekv4.1-flash-1017`, `deepseekv4.1-flash-1017-interactive`, `gemma4`, `glm5.3`, `glm5.3-flash`, `sarvam-105b`, `sarvam-105b-conversations`. Raises `ValueError` at construction for any other model. |
| `system_instruction` | `str` | `None` | System instruction/prompt for the model. |
| `wiki_grounding` | `bool` | `None` | Enable or disable wiki grounding feature. Sarvam-specific parameter. `None` omits it from the request. |
| `reasoning_effort` | `Literal["none", "low", "medium", "high", "max"]` | `None` | Set reasoning effort level. Sarvam-specific parameter. `None` omits it from the request. `"none"` turns reasoning off on `sarvam-105b`, `gemma4`, and `deepseekv4.1-flash`; `glm5.3` accepts `"low"`, `"high"`, and `"max"`. See [Reasoning Defaults](#reasoning-defaults). |
| `use_provider_thinking_default` | `bool` | `False` | When `True`, no default `reasoning_effort` is sent, so every model runs at Sarvam's default. *(Inherited from base settings.)* |
| `temperature` | `float` | `NOT_GIVEN` | Sampling temperature (0.0 to 2.0). Lower values are more focused, higher values are more creative. |
| `max_tokens` | `int` | `NOT_GIVEN` | Maximum tokens to generate. |
| `max_completion_tokens` | `int` | `NOT_GIVEN` | Not sent by this service, so it has no effect. Use `max_tokens`. |
| `top_p` | `float` | `NOT_GIVEN` | Top-p (nucleus) sampling (0.0 to 1.0). Controls diversity of output. |
| `frequency_penalty` | `float` | `NOT_GIVEN` | Penalty for frequent tokens (-2.0 to 2.0). Positive values discourage repetition. |
| `presence_penalty` | `float` | `NOT_GIVEN` | Penalty for new topics (-2.0 to 2.0). Positive values encourage the model to talk about new topics. |
| `seed` | `int` | `NOT_GIVEN` | Random seed for deterministic outputs. |
| `top_k` | `int` | `None` | Not sent by this service, so it has no effect. |

### Reasoning Defaults

When `reasoning_effort` is not set, `gemma4` and `deepseekv4.1-flash` are sent `"none"` and `glm5.3` is sent `"low"`, the lowest setting Sarvam's `/v2` API accepts for each. `deepseekv4.1-flash-1017`, `deepseekv4.1-flash-1017-interactive`, and `glm5.3-flash` keep Sarvam's default. `sarvam-105b`, the default model, keeps Sarvam's default and reasons; set `reasoning_effort="none"` for faster replies, at some cost to tool calling in Hindi and Hinglish. No default is sent when `base_url` ends in `/v1`, which accepts only `"low"`, `"medium"`, and `"high"`, or when `use_provider_thinking_default` is `True`.

> [!NOTE]
>
> `NOT_GIVEN` values are omitted from the API request entirely, letting the
> Sarvam API use its own defaults. This is different from `None`, which would be
> sent explicitly.

## Usage

### Basic Setup

```python theme={null}
import os
from pipecat.services.sarvam.llm import SarvamLLMService

llm = SarvamLLMService(
    api_key=os.getenv("SARVAM_API_KEY"),
)
```

### With Custom Settings

```python theme={null}
import os
from pipecat.services.sarvam.llm import SarvamLLMService

llm = SarvamLLMService(
    api_key=os.getenv("SARVAM_API_KEY"),
    settings=SarvamLLMService.Settings(
        model="sarvam-105b",
        temperature=0.7,
        max_tokens=1000,
        wiki_grounding=True,
        reasoning_effort="high",
    ),
)
```

### Updating Settings at Runtime

Model settings can be changed mid-conversation using `LLMUpdateSettingsFrame`:

```python theme={null}
from pipecat.frames.frames import LLMUpdateSettingsFrame
from pipecat.services.sarvam.llm import SarvamLLMSettings

await worker.queue_frame(
    LLMUpdateSettingsFrame(
        delta=SarvamLLMSettings(
            temperature=0.3,
            reasoning_effort="medium",
        )
    )
)
```

## Notes

* **OpenAI Compatibility**: Sarvam's API is OpenAI-compatible, allowing use of familiar patterns and parameters.
* **Model-Specific Capabilities**: A request that uses a capability the model lacks is not sent; the service pushes an `ErrorFrame` instead.
  * **Vision**: Only `gemma4` supports image input via inline data-URI images.
  * **Reasoning**: Every model except `sarvam-105b-conversations` supports the `reasoning_effort` parameter.
  * **Wiki Grounding**: `gemma4` and `sarvam-105b` support the `wiki_grounding` parameter.
* **Function Calling**: Supports OpenAI-style tool/function calling format. A request with `tool_choice` and no non-empty `tools` list is not sent; the service pushes an `ErrorFrame` instead.
* **Unsupported Parameters**: Some OpenAI parameters are not supported by Sarvam's API and are automatically removed from requests: `stream_options` and `service_tier`.

## Event Handlers

`SarvamLLMService` supports the following event handlers, inherited from [LLMService](https://docs.pipecat.ai/api-reference/server/events/service-events.md):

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
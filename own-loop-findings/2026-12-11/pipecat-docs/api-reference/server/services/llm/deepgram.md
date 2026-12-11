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

# Deepgram LLM

> DeepgramLLMService runs Deepgram-hosted LLMs such as think-fast through an OpenAI-compatible interface, with streaming and tool calling.

## Overview

`DeepgramLLMService` runs Deepgram-hosted language models through Deepgram's OpenAI-compatible API. It inherits from `OpenAILLMService` and supports streaming responses and function calling.

> [card] [Deepgram LLM API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.deepgram.llm.html)
>
> Pipecat's API methods for Deepgram LLM integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/function-calling/function-calling-deepgram.py)
>
> Complete example with function calling

## Installation

To use Deepgram services, install the required dependency:

```bash theme={null}
uv add "pipecat-ai[deepgram]"
```

## Prerequisites

### Deepgram Account Setup

Before using the Deepgram LLM service, you need:

1. **Deepgram Account**: Sign up at [Deepgram Console](https://console.deepgram.com/signup)
2. **API Key**: Generate an API key from your console dashboard

### Required Environment Variables

* `DEEPGRAM_API_KEY`: Your Deepgram API key for authentication

## Configuration

```python theme={null}
from pipecat.services.deepgram.llm import DeepgramLLMService
```

**api\_key** `str` *required*

Deepgram API key for authentication. Raises `ValueError` when empty.

**base\_url** `str` (default: [https://api.deepgram.com/v1](https://api.deepgram.com/v1))

Base URL for the Deepgram API.

**mip\_opt\_out** `bool | None` (default: None)

Opt out of the Deepgram Model Improvement Program (MIP). See the [MIP
Guide](https://developers.deepgram.com/docs/the-deepgram-model-improvement-partnership-program)
for pricing impacts before setting to `True`. `think-fast` is always in the
program, and requests for it fail when this is `True`.

**settings** `DeepgramLLMService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `DeepgramLLMService.Settings(...)`. These can be updated mid-conversation with `LLMUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

This service uses the settings of `OpenAILLMService`, documented in [OpenAI LLM Settings](https://docs.pipecat.ai/api-reference/server/services/llm/openai.md#settings), plus `reasoning_effort`. Only `model`, `system_instruction`, `temperature`, `reasoning_effort`, and `extra` are sent to Deepgram. `max_tokens`, `max_completion_tokens`, `top_p`, `seed`, `frequency_penalty`, and `presence_penalty` are ignored with a warning.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"think-fast"` | Deepgram model identifier. |
| `reasoning_effort` | `str` | `None` | How much the model reasons before answering: `"none"`, `"minimal"`, `"low"`, `"medium"`, or `"high"`. Values other than `"none"` add latency. `None` uses Deepgram's default. |

## Usage

### Basic Setup

```python theme={null}
import os

from pipecat.services.deepgram.llm import DeepgramLLMService

llm = DeepgramLLMService(
    api_key=os.getenv("DEEPGRAM_API_KEY"),
    settings=DeepgramLLMService.Settings(
        system_instruction="You are a helpful assistant in a voice conversation.",
    ),
)
```

## Notes

* **Plain-text messages only**: Message content must be text. Images and content-part arrays are not accepted.
* **Tools need descriptions**: Every function passed to the LLM must have a description.
* **No tool choice or structured output**: A context's `tool_choice`, a `service_tier`, and a `response_schema` passed to `run_inference()` are ignored with a warning. `run_inference()` also ignores `max_tokens` with a warning.
* **Developer messages**: Messages with the `developer` role are sent as `user` messages.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
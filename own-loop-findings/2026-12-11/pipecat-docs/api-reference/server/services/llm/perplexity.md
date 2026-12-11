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

# Perplexity LLM

> PerplexityAgentHttpLLMService accesses Perplexity's Agent API with web search and function calling, over the OpenAI Responses protocol.

## Overview

`PerplexityAgentHttpLLMService` provides access to Perplexity's Agent API, which answers with web search using models from Perplexity and other providers. It inherits from `OpenAIResponsesHttpLLMService`, so streaming, function calling, and context management work as they do on the [OpenAI Responses](https://docs.pipecat.ai/api-reference/server/services/llm/openai-responses.md) page.

> [card] [Perplexity LLM API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.perplexity.llm.html)
>
> Pipecat's API methods for Perplexity integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/function-calling/function-calling-perplexity.py)
>
> Complete example with search capabilities

> [card] [Perplexity Documentation](https://docs.perplexity.ai/)
>
> Official Perplexity API documentation and features

> [card] [Perplexity Platform](https://www.perplexity.ai/)
>
> Access search-enhanced models and API keys

## Installation

To use Perplexity services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[perplexity]"
```

## Prerequisites

### Perplexity Account Setup

Before using Perplexity LLM services, you need:

1. **Perplexity Account**: Sign up at [Perplexity](https://www.perplexity.ai/)
2. **API Key**: Generate an API key from your account dashboard
3. **Model or Preset Selection**: Choose a model, a preset, or both

### Required Environment Variables

* `PERPLEXITY_API_KEY`: Your Perplexity API key for authentication

## Configuration

```python theme={null}
from pipecat.services.perplexity.llm import PerplexityAgentHttpLLMService
```

**api\_key** `str` (default: None)

Perplexity API key for authentication.

**base\_url** `str` (default: [https://api.perplexity.ai/v1](https://api.perplexity.ai/v1))

Base URL for Perplexity API endpoint.

**settings** `PerplexityAgentHttpLLMService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

Other constructor arguments, such as `retry_on_timeout`, are those of `OpenAIResponsesHttpLLMService`.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `PerplexityAgentHttpLLMService.Settings(...)`. These can be updated mid-conversation with `LLMUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

This service adds the following to the settings of `OpenAIResponsesHttpLLMService` (see [OpenAI Responses Settings](https://docs.pipecat.ai/api-reference/server/services/llm/openai-responses.md#settings)). The default `model` is `"openai/gpt-5.6-luna"`.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `preset` | `str \| None` | `None` | Perplexity preset that sets the model, its instructions, its search budget, and how much it reasons: `"fast"`, `"low"`, `"medium"`, `"high"`, or `"xhigh"`. `model` replaces the preset's model; set `model=None` to use the preset's. At least one of `model` and `preset` must be set. |
| `web_search` | `bool` | `True` | Whether to offer the `web_search` tool on every request, alongside any tools from the context. A preset searches the web whatever this is set to. |
| `max_steps` | `int \| None` | `None` | Maximum number of search and reasoning steps per response. `None` uses Perplexity's default. |

Raises `ValueError` when the constructor settings leave neither `model` nor `preset`. A runtime update that leaves neither pushes an `ErrorFrame`.

With neither `preset` nor `reasoning` set, each request sends the `"fast"` preset, Perplexity's lowest-latency setup, and the first request for each model logs it. With `use_provider_thinking_default` set to `True`, no preset is sent.

## Usage

### Basic Setup

```python theme={null}
import os
from pipecat.services.perplexity.llm import PerplexityAgentHttpLLMService

llm = PerplexityAgentHttpLLMService(
    api_key=os.getenv("PERPLEXITY_API_KEY"),
    settings=PerplexityAgentHttpLLMService.Settings(
        system_instruction="You are a helpful assistant.",
    ),
)
```

### With a Preset

```python theme={null}
llm = PerplexityAgentHttpLLMService(
    api_key=os.getenv("PERPLEXITY_API_KEY"),
    settings=PerplexityAgentHttpLLMService.Settings(
        model=None,
        preset="medium",
        max_steps=3,
    ),
)
```

## Notes

* **Citations**: Answers can include citation markers such as `[1]`.
* **Anthropic models**: Models from Anthropic need `max_completion_tokens` set in the settings.

## Deprecated: PerplexityLLMService

> [!WARNING]
>
> *Deprecated since 1.13.0, removed in 2.0.0.* Use
> `PerplexityAgentHttpLLMService` instead. Perplexity has ended support for the
> Sonar chat completions API that `PerplexityLLMService` uses.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
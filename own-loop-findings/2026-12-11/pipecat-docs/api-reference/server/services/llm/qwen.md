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

# Qwen LLM

> QwenLLMService runs Alibaba Cloud's Qwen models through an OpenAI-compatible interface with streaming chat completions.

## Overview

`QwenLLMService` provides access to Alibaba Cloud's Qwen language models through an OpenAI-compatible interface. It inherits from `OpenAILLMService` and supports streaming responses, function calling, and context management, with particularly strong capabilities for Chinese language processing.

> [card] [Qwen LLM API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.qwen.llm.html)
>
> Pipecat's API methods for Qwen integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/function-calling/function-calling-qwen.py)
>
> Complete example with function calling

> [card] [Qwen Documentation](https://www.alibabacloud.com/help/en/model-studio/use-qwen-by-calling-api)
>
> Official Qwen API documentation and features

> [card] [Alibaba Cloud Console](https://www.alibabacloud.com/)
>
> Access Qwen models and manage API keys

## Installation

To use Qwen services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[qwen]"
```

## Prerequisites

### Qwen Account Setup

Before using Qwen LLM services, you need:

1. **Alibaba Cloud Account**: Sign up at [Alibaba Cloud](https://www.alibabacloud.com/)
2. **API Key**: Generate an API key from your Model Studio dashboard
3. **Model Selection**: Choose from available Qwen models with multilingual capabilities

### Required Environment Variables

* `QWEN_API_KEY`: Your Qwen API key for authentication

## Configuration

**api\_key** `str` *required*

Qwen (DashScope) API key for authentication. Raises `ValueError` when empty.

**base\_url** `str` (default: [https://dashscope-intl.aliyuncs.com/compatible-mode/v1](https://dashscope-intl.aliyuncs.com/compatible-mode/v1))

Base URL for Qwen API endpoint.

**model** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=QwenLLMService.Settings(model=...)` instead.

**settings** `QwenLLMService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `QwenLLMService.Settings(...)`. These can be updated mid-conversation with `LLMUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

This service uses the same settings as `OpenAILLMService`. See [OpenAI LLM Settings](https://docs.pipecat.ai/api-reference/server/services/llm/openai.md#settings) for the full parameter reference. The service defaults to `model="qwen-plus"` when no model is specified.

## Usage

### Basic Setup

```python theme={null}
import os
from pipecat.services.qwen.llm import QwenLLMService

llm = QwenLLMService(
    api_key=os.getenv("QWEN_API_KEY"),
    settings=QwenLLMService.Settings(model="qwen-plus"),
)
```

### With Custom Settings

```python theme={null}
from pipecat.services.qwen.llm import QwenLLMService

llm = QwenLLMService(
    api_key=os.getenv("QWEN_API_KEY"),
    settings=QwenLLMService.Settings(
        model="qwen-plus",
        temperature=0.7,
        top_p=0.9,
        max_completion_tokens=1024,
    ),
)
```

## Notes

* Qwen models are particularly strong for Chinese language processing and multilingual tasks.
* Qwen fully supports the OpenAI-compatible parameter set inherited from `OpenAILLMService`.
* The API endpoint uses the DashScope international URL by default. For users in mainland China, you may want to override `base_url` with the domestic endpoint.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
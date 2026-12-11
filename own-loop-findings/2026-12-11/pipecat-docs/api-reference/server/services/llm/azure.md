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

# Azure OpenAI LLM

> AzureLLMService reaches Azure OpenAI language models through the OpenAI-compatible interface it inherits from OpenAILLMService.

## Overview

`AzureLLMService` provides access to Azure OpenAI's language models through an OpenAI-compatible interface. It inherits from `OpenAILLMService` and supports streaming responses, function calling, and context management with enterprise-grade security and compliance.

> [card] [Azure LLM API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.azure.llm.html)
>
> Pipecat's API methods for Azure OpenAI integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/function-calling/function-calling-azure.py)
>
> Complete example with function calling

> [card] [Azure OpenAI Documentation](https://learn.microsoft.com/en-us/azure/ai-services/openai/)
>
> Official Azure OpenAI documentation and setup

> [card] [Azure Portal](https://portal.azure.com/)
>
> Create OpenAI resources and get credentials

## Installation

To use Azure OpenAI services, install the required dependency:

```bash theme={null}
uv add "pipecat-ai[azure]"
```

## Prerequisites

### Azure OpenAI Setup

Before using Azure OpenAI LLM services, you need:

1. **Azure Account**: Sign up at [Azure Portal](https://portal.azure.com/)
2. **OpenAI Resource**: Create an Azure OpenAI resource in your subscription
3. **Model Deployment**: Deploy your chosen model (GPT-4, GPT-4o, etc.)
4. **Credentials**: Get your endpoint and deployment name, plus either:
   * An API key for key-based authentication, or
   * Microsoft Entra ID credentials for token-based authentication

### Environment Variables

* `AZURE_CHATGPT_ENDPOINT`: Your Azure OpenAI endpoint URL
* `AZURE_CHATGPT_MODEL`: Your model deployment name
* `AZURE_CHATGPT_API_KEY`: Your Azure OpenAI API key (required unless using `token_provider`)

## Configuration

**endpoint** `str` *required*

Azure OpenAI endpoint URL. Ending it in `/openai/v1` selects the v1 API
surface (recommended), where `api_version` does not apply. Example:
`"https://my-resource.openai.azure.com/openai/v1"`.

**api\_key** `str | None` (default: None)

Azure OpenAI API key for key-based authentication. Required unless
`token_provider` is given. Raises `ValueError` when neither is given.

**token\_provider** `AzureTokenProvider | None` (default: None)

Async callable supplying a Microsoft Entra ID bearer token, used instead of
`api_key` when given. Build one with
`azure.identity.aio.get_bearer_token_provider()` and the
`https://ai.azure.com/.default` scope.

**model** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=AzureLLMService.Settings(model=...)` instead.

**api\_version** `str | None` *deprecated* (default: None)

*Deprecated since 1.8.0, removed in 2.0.0.* Use an `endpoint` ending in
`/openai/v1` instead. Azure API version applied to endpoints outside the v1
API surface. Defaults to `2025-04-01-preview`.

**settings** `AzureLLMService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

Since `AzureLLMService` inherits from `OpenAILLMService`, it also accepts the following parameters (its `base_url`, `organization`, `project`, and `default_headers` arguments are accepted but have no effect):

**params** `InputParams` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=AzureLLMService.Settings(...)` instead.

**retry\_timeout\_secs** `float` (default: 5.0)

Request timeout in seconds. Used when `retry_on_timeout` is enabled to
determine when to retry.

**retry\_on\_timeout** `bool` (default: False)

Whether to retry the request once if it times out. The retry attempt has no
timeout limit.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `AzureLLMService.Settings(...)`. These can be updated mid-conversation with `LLMUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

`AzureLLMService` uses the same settings as `OpenAILLMService`. See the [OpenAI LLM Settings](https://docs.pipecat.ai/api-reference/server/services/llm/openai.md#settings) section for the full parameter reference.

## Usage

### Basic Setup

```python theme={null}
import os

from pipecat.services.azure.llm import AzureLLMService

llm = AzureLLMService(
    api_key=os.getenv("AZURE_CHATGPT_API_KEY"),
    endpoint="https://my-resource.openai.azure.com/openai/v1",
    settings=AzureLLMService.Settings(
        model=os.getenv("AZURE_CHATGPT_MODEL"),
    ),
)
```

### With Microsoft Entra ID Authentication

This requires the `azure-identity` package (`uv add azure-identity`), which `pipecat-ai[azure]` doesn't install:

```python theme={null}
from azure.identity.aio import DefaultAzureCredential, get_bearer_token_provider
from pipecat.services.azure.llm import AzureLLMService

llm = AzureLLMService(
    token_provider=get_bearer_token_provider(
        DefaultAzureCredential(), "https://ai.azure.com/.default"
    ),
    endpoint="https://my-resource.openai.azure.com/openai/v1",
    settings=AzureLLMService.Settings(
        model="my-deployment",
    ),
)
```

### With Custom Settings

```python theme={null}
from pipecat.services.azure.llm import AzureLLMService

llm = AzureLLMService(
    api_key=os.getenv("AZURE_CHATGPT_API_KEY"),
    endpoint="https://my-resource.openai.azure.com/openai/v1",
    settings=AzureLLMService.Settings(
        model=os.getenv("AZURE_CHATGPT_MODEL"),
        temperature=0.7,
        max_completion_tokens=1000,
        frequency_penalty=0.5,
    ),
)
```

### Updating Settings at Runtime

Model settings can be changed mid-conversation using `LLMUpdateSettingsFrame`:

```python theme={null}
from pipecat.frames.frames import LLMUpdateSettingsFrame
from pipecat.services.openai.base_llm import OpenAILLMSettings

await worker.queue_frame(
    LLMUpdateSettingsFrame(
        delta=OpenAILLMSettings(
            temperature=0.3,
            max_completion_tokens=500,
        )
    )
)
```

## Notes

* **Deployment name vs model name**: The `model` parameter should be your Azure deployment name, not the underlying model name (e.g., use `"my-gpt4-deployment"` instead of `"gpt-4"`).
* **v1 API surface**: Endpoints ending in `/openai/v1` use Azure's v1 API, which tracks new features without requiring a dated `api_version`. This is the recommended surface. Endpoints without this suffix route through the dated API version `2025-04-01-preview` (the last version Azure issued).
* **Full OpenAI compatibility**: Since `AzureLLMService` inherits from `OpenAILLMService`, it supports all the same features including function calling, vision input, and streaming responses.

## Event Handlers

`AzureLLMService` supports the same event handlers as `OpenAILLMService`, inherited from [LLMService](https://docs.pipecat.ai/api-reference/server/events/service-events.md):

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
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

# NVIDIA NIM LLM

> NvidiaLLMService accesses NVIDIA NIM (NVIDIA Inference Microservice) models via an OpenAI-compatible interface.

## Overview

`NvidiaLLMService` provides access to NVIDIA's NIM language models through an OpenAI-compatible interface. It inherits from `OpenAILLMService` and supports streaming responses, function calling, and context management.

> [card] [NVIDIA NIM LLM API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.nvidia.llm.html)
>
> Pipecat's API methods for NVIDIA NIM integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/function-calling/function-calling-nvidia.py)
>
> Complete example with function calling

> [card] [NVIDIA NIM Documentation](https://docs.nvidia.com/nim/)
>
> Official NVIDIA NIM documentation and setup

> [card] [NVIDIA Developer Portal](https://developer.nvidia.com/)
>
> Access NIM services and manage API keys

## Installation

To use NVIDIA NIM services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[nvidia]"
```

## Prerequisites

### NVIDIA NIM Setup

Before using NVIDIA NIM LLM services, you need:

1. **NVIDIA Developer Account** (cloud endpoint only): Sign up at [NVIDIA Developer Portal](https://developer.nvidia.com/)
2. **API Key** (cloud endpoint only): Generate an NVIDIA API key for NIM cloud services
3. **Model Selection**: Choose from available NIM-hosted models
4. **Local NIM Setup** (optional): For local deployments, configure NIM on-premises and set the `base_url` to your local endpoint

### Environment Variables

* `NVIDIA_API_KEY`: Your NVIDIA API key for authentication (required for the cloud endpoint)

## Configuration

**api\_key** `str | None` (default: None)

NVIDIA API key for authentication. Required when using the cloud endpoint
(`https://integrate.api.nvidia.com/v1`). Can be omitted for a local NIM
deployment that doesn't check keys.

**base\_url** `str` (default: [https://integrate.api.nvidia.com/v1](https://integrate.api.nvidia.com/v1))

Base URL for NIM API endpoint. Defaults to NVIDIA's cloud endpoint. For local
deployments, pass the local address (e.g., `http://localhost:8000/v1`).

**model** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=NvidiaLLMService.Settings(model=...)` instead.

**settings** `NvidiaLLMService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

The constructor also accepts `default_headers`, `service_tier`,
`retry_on_timeout`, and `retry_timeout_secs`, as described for
[`OpenAILLMService`](https://docs.pipecat.ai/api-reference/server/services/llm/openai#configuration).

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `NvidiaLLMService.Settings(...)`. These can be updated mid-conversation with `LLMUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

This service uses the same settings as `OpenAILLMService`. See [OpenAI LLM Settings](https://docs.pipecat.ai/api-reference/server/services/llm/openai.md#settings) for the full parameter reference.

The default model is `"nvidia/nemotron-3.5-super-vl-120b-a12b"`.

## Usage

### Basic Setup

```python theme={null}
import os
from pipecat.services.nvidia.llm import NvidiaLLMService

llm = NvidiaLLMService(
    api_key=os.getenv("NVIDIA_API_KEY"),
    settings=NvidiaLLMService.Settings(
        model="nvidia/nemotron-3.5-super-vl-120b-a12b",
    ),
)
```

### With Custom Settings

```python theme={null}
from pipecat.services.nvidia.llm import NvidiaLLMService

llm = NvidiaLLMService(
    api_key=os.getenv("NVIDIA_API_KEY"),
    settings=NvidiaLLMService.Settings(
        model="nvidia/nemotron-3.5-super-vl-120b-a12b",
        temperature=0.7,
        top_p=0.9,
        max_completion_tokens=1024,
    ),
)
```

## Notes

* **Token reporting**: Token usage is reported once per completion at the end of each request.
* **Cloud vs. local deployment**: NIM supports both cloud-hosted and on-premises deployments. For on-premises, override the `base_url` to point to your local NIM endpoint.
* **Reasoning content**: The service automatically detects and filters reasoning content from model responses, emitting it as `LLMThought*Frame` objects. This applies to:

  * Models with API-level reasoning separation (e.g., Nemotron Nano models) that include a `reasoning_content` or `reasoning` field
  * Models that begin their response with a `<think>...</think>` block (e.g., DeepSeek-R1, some Nemotron models)

  Reasoning frames are accessible to observers and logging but are not sent to TTS, keeping the spoken output clean while preserving visibility into the model's thought process.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
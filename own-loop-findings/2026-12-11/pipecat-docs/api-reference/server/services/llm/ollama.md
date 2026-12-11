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

# Ollama LLM

> OLLamaLLMService runs locally hosted Ollama models with no cloud API, via BaseOpenAILLMService's OpenAI-compatible interface.

## Overview

`OLLamaLLMService` provides access to locally-run Ollama models through an OpenAI-compatible interface. It inherits from `BaseOpenAILLMService` and allows you to run various open-source models locally while maintaining compatibility with OpenAI's API format for privacy and cost control.

> [card] [Ollama LLM API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.ollama.llm.html)
>
> Pipecat's API methods for Ollama integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/tree/main/examples)
>
> Browse examples using Ollama models

> [card] [Ollama Documentation](https://ollama.com/library)
>
> Official Ollama documentation and model library

> [card] [Download Ollama](https://ollama.com/download)
>
> Download and setup instructions for Ollama

## Installation

To use Ollama services, you need to install both Ollama and the Pipecat dependency:

1. **Install Ollama** on your system from [ollama.com/download](https://ollama.com/download)
2. **Install Pipecat dependency**:

```bash theme={null}
uv add pipecat-ai
```

3. **Pull a model** (first time only):

```bash theme={null}
ollama pull llama2
```

## Prerequisites

### Ollama Local Setup

Before using Ollama LLM services, you need:

1. **Ollama Installation**: Download and install Ollama from [ollama.com](https://ollama.com/download)
2. **Model Selection**: Pull your desired models (llama2, mistral, codellama, etc.)
3. **Local Service**: Ensure Ollama service is running (default port 11434)
4. **Hardware**: Sufficient RAM and storage for your chosen models

### Configuration

* **No API Keys Required**: Ollama runs entirely locally
* **Model Management**: Use `ollama pull <model>` to download models
* **Service URL**: Default is `http://localhost:11434` (configurable)

> [!TIP]
>
> Ollama runs as a local service on port 11434. No API key required for complete
> privacy!

## Configuration

**model** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=OLLamaLLMService.Settings(model=...)` instead.

**settings** `OLLamaLLMService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

**base\_url** `str` (default: [http://localhost:11434/v1](http://localhost:11434/v1))

Base URL for the Ollama API endpoint.

**api\_key** `str` (default: "ollama")

API key for an Ollama server that requires one, such as one behind an
authenticating proxy. A local Ollama ignores it.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `OLLamaLLMService.Settings(...)`. These can be updated mid-conversation with `LLMUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

This service uses the same settings as `OpenAILLMService`. See [OpenAI LLM Settings](https://docs.pipecat.ai/api-reference/server/services/llm/openai.md#settings) for the full parameter reference. The default `model` is `"llama2"`.

## Usage

### Basic Setup

```python theme={null}
from pipecat.services.ollama.llm import OLLamaLLMService

llm = OLLamaLLMService(
    settings=OLLamaLLMService.Settings(model="llama2"),
)
```

### With Custom Model and URL

```python theme={null}
from pipecat.services.ollama.llm import OLLamaLLMService

llm = OLLamaLLMService(
    settings=OLLamaLLMService.Settings(model="mistral"),
    base_url="http://localhost:11434/v1",
)
```

### With Custom Settings

```python theme={null}
from pipecat.services.ollama.llm import OLLamaLLMService

llm = OLLamaLLMService(
    base_url="http://localhost:11434/v1",
    settings=OLLamaLLMService.Settings(
        model="mistral",
        temperature=0.7,
    ),
)
```

## Notes

* No API key is required for a local Ollama. The service passes the placeholder key `"ollama"` unless you set `api_key`, which you only need for a server behind an authenticating proxy.
* The Ollama service must be running locally before starting your pipeline. Start it with `ollama serve` if it is not already running.
* Model capabilities (function calling, vision, etc.) depend on the specific model you pull. Check the [Ollama model library](https://ollama.com/library) for details.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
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

# Anannas AI LLM

> AnannasLLMService routes chat completions through Anannas AI's unified gateway: 500+ models behind one OpenAI-compatible API.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [Anannas-AI](https://github.com/Anannas-AI)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/Anannas-AI/anannas-pipecat-integration)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`AnannasLLMService` provides an OpenAI-compatible interface for accessing
[Anannas AI](https://anannas.ai)'s unified inference gateway, which routes to
500+ models from providers such as OpenAI, Anthropic, Mistral, Gemini, and
DeepSeek through a single API. It extends Pipecat's `OpenAILLMService`, so it
supports streaming responses and function calling.

> [card] [Source Repository](https://github.com/Anannas-AI/anannas-pipecat-integration)
>
> Source code, examples, and issues for the Anannas AI integration

> [card] [PyPI Package](https://pypi.org/project/pipecat-anannas/)
>
> The `pipecat-anannas` package on PyPI

> [card] [Anannas AI](https://docs.anannas.ai)
>
> Documentation and supported models for Anannas AI

> [card] [API Keys](https://anannas.ai/dashboard)
>
> Create and manage your Anannas AI API keys

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-anannas
```

## Prerequisites

### Anannas AI Account Setup

Before using the Anannas AI LLM service, you need:

1. **Anannas AI Account**: Sign up at [Anannas AI](https://anannas.ai/)
2. **API Key**: Create a key from your [dashboard](https://anannas.ai/dashboard)

### Required Environment Variables

* `ANANNAS_API_KEY`: Your Anannas AI API key for authentication

## Configuration

**api\_key** `str` (default: None)

Anannas AI API key. Falls back to the `ANANNAS_API_KEY` environment variable
if not provided.

**model** `str` (default: gpt-4o)

Model identifier to use. Supports any model available through Anannas AI
(e.g., `"gpt-4o"`, `"claude-3-5-sonnet-20241022"`, `"deepseek-chat"`).

**base\_url** `str` (default: [https://api.anannas.ai/v1](https://api.anannas.ai/v1))

Base URL for the Anannas AI API.

**kwargs**

Additional keyword arguments passed through to the underlying
`OpenAILLMService`.

## Usage

```python theme={null}
import os

from pipecat_anannas import AnannasLLMService
from pipecat.pipeline.pipeline import Pipeline
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.services.azure.tts import AzureTTSService

# Create services
stt = DeepgramSTTService(api_key=os.getenv("DEEPGRAM_API_KEY"))
llm = AnannasLLMService(
    api_key=os.getenv("ANANNAS_API_KEY"),
    model="gpt-4o",  # or any supported model
)
tts = AzureTTSService(
    api_key=os.getenv("AZURE_SPEECH_API_KEY"),
    region=os.getenv("AZURE_SPEECH_REGION"),
)

# Build pipeline
pipeline = Pipeline([stt, llm, tts])
```

See the [source
repository](https://github.com/Anannas-AI/anannas-pipecat-integration) for a
complete function calling example.

## Compatibility

Tested with Pipecat v0.0.86+. Check the [source
repository](https://github.com/Anannas-AI/anannas-pipecat-integration) for the
latest tested version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
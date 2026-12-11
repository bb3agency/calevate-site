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

# Gemini Live Vertex AI

> GeminiLiveVertexLLMService runs Gemini Live speech-to-speech conversation through Vertex AI with Google Cloud authentication.

## Overview

`GeminiLiveVertexLLMService` enables natural, real-time conversations with Google's Gemini model through Vertex AI. It provides built-in audio transcription, voice activity detection, and context management for creating interactive AI experiences with multimodal capabilities including audio, video, and text processing.

> [!TIP]
>
> Want to start building? Check out our [Gemini Live
> Guide](https://docs.pipecat.ai/pipecat/features/gemini-live.md) for general concepts, then follow the
> Vertex AI-specific setup below.

> [card] [Gemini Live Vertex API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.google.gemini_live.vertex.llm.html)
>
> Pipecat's API methods for Gemini Live Vertex AI integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/realtime/realtime-gemini-live-vertex.py)
>
> Complete Gemini Live Vertex AI function calling example

> [card] [Vertex AI Gemini Documentation](https://cloud.google.com/vertex-ai/generative-ai/docs/model-reference/multimodal-live)
>
> Official Vertex AI Gemini Live API documentation

> [card] [Gemini Live Model Card](https://docs.cloud.google.com/vertex-ai/generative-ai/docs/models/gemini/2-5-flash-live-api)
>
> Gemini Live available models

## Installation

To use Gemini Live Vertex AI services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[google]"
```

## Prerequisites

### Google Cloud Setup

Before using Gemini Live Vertex AI services, you need:

1. **Google Cloud Project**: Set up a project in the [Google Cloud Console](https://console.cloud.google.com/)
2. **Vertex AI API**: Enable the Vertex AI API in your project
3. **Service Account**: Create a service account with `roles/aiplatform.user` and `roles/ml.developer` permissions
4. **Authentication**: Set up service account credentials or Application Default Credentials

### Required Environment Variables

* `GOOGLE_VERTEX_TEST_CREDENTIALS`: JSON string of service account credentials (optional if using ADC)
* `GOOGLE_CLOUD_PROJECT_ID`: Your Google Cloud project ID
* `GOOGLE_CLOUD_LOCATION`: Vertex AI region (e.g., "us-east4")

### Key Features

* **Enterprise Authentication**: Secure service account-based authentication
* **Multimodal Processing**: Handle audio, video, and text inputs simultaneously
* **Real-time Streaming**: Low-latency audio and video processing
* **Voice Activity Detection**: Automatic speech detection and turn management
* **Function Calling**: Advanced tool integration and API calling capabilities
* **Context Management**: Intelligent conversation history and system instruction handling

## Configuration

### GeminiLiveVertexLLMService

This service extends `GeminiLiveLLMService` with Vertex AI authentication. It accepts all the same parameters as the [Gemini Live](https://docs.pipecat.ai/api-reference/server/services/s2s/gemini-live.md) service, with these differences:

**credentials** `str` (default: None)

JSON string of Google service account credentials. If not provided, falls back
to `credentials_path` or Application Default Credentials (ADC).

**credentials\_path** `str` (default: None)

Path to a service account JSON file. Used if `credentials` is not provided.

**location** `str` *required*

GCP region for the Vertex AI endpoint (e.g., `"us-east4"`).

**project\_id** `str` *required*

Google Cloud project ID.

**model** `str` *deprecated* (default: google/gemini-3.8-live)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=GeminiLiveVertexLLMService.Settings(model=...)` instead.

**voice\_id** `str` *deprecated* (default: Charon)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=GeminiLiveVertexLLMService.Settings(voice=...)` instead.

**system\_instruction** `str` (default: None)

System prompt for the model. Can also be provided via the LLM context.

**tools** `ToolsSchema | List[FunctionSchema | DirectFunction] | List[dict]` (default: None)

Tools available to the model: a `ToolsSchema`, a plain list of direct
functions and/or `FunctionSchema` objects, or a list of provider-native tool
dicts. Can also be provided via the LLM context.

**params** `InputParams` *deprecated* (default: InputParams())

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=GeminiLiveVertexLLMService.Settings(...)` instead.

**settings** `GeminiLiveVertexLLMService.Settings` (default: None)

Service settings. See the [Gemini Live
Settings](https://docs.pipecat.ai/api-reference/server/services/s2s/gemini-live.md#settings) for the
full reference.

**start\_audio\_paused** `bool` (default: False)

Whether to start with audio input paused.

**start\_video\_paused** `bool` (default: False)

Whether to start with video input paused.

**inference\_on\_context\_initialization** `bool` (default: True)

Whether to generate a response when context is first set. Set to `False` to
wait for user input before the model responds.

**http\_options** `HttpOptions` (default: None)

HTTP options for the Google API client.

### Settings

The Vertex AI variant uses the same Settings as the base Gemini Live service. Changing them mid-conversation with `LLMUpdateSettingsFrame` is not supported: the service stores the change and logs a warning, but doesn't apply it to the session in progress. See [Gemini Live Settings](https://docs.pipecat.ai/api-reference/server/services/s2s/gemini-live.md#settings) for the full reference.

## Usage

### Basic Setup with Service Account Credentials

```python theme={null}
import os
from pipecat.services.google.gemini_live.vertex.llm import GeminiLiveVertexLLMService

llm = GeminiLiveVertexLLMService(
    credentials=os.getenv("GOOGLE_VERTEX_TEST_CREDENTIALS"),
    project_id=os.getenv("GOOGLE_CLOUD_PROJECT_ID"),
    location=os.getenv("GOOGLE_CLOUD_LOCATION"),
    settings=GeminiLiveVertexLLMService.Settings(
        voice="Charon",
        system_instruction="You are a helpful assistant.",
    ),
)
```

### With Credentials File

```python theme={null}
llm = GeminiLiveVertexLLMService(
    credentials_path="/path/to/service-account.json",
    project_id="my-gcp-project",
    location="us-east4",
    settings=GeminiLiveVertexLLMService.Settings(
        voice="Puck",
        system_instruction="You are a helpful assistant.",
    ),
)
```

### Using Application Default Credentials (ADC)

```python theme={null}
# When running on GCP or with gcloud auth application-default login
llm = GeminiLiveVertexLLMService(
    project_id="my-gcp-project",
    location="us-east4",
    settings=GeminiLiveVertexLLMService.Settings(
        system_instruction="You are a helpful assistant.",
    ),
)
```

### With Settings

```python theme={null}
from pipecat.services.google.gemini_live.llm import GeminiVADParams

llm = GeminiLiveVertexLLMService(
    credentials=os.getenv("GOOGLE_VERTEX_TEST_CREDENTIALS"),
    project_id=os.getenv("GOOGLE_CLOUD_PROJECT_ID"),
    location="us-east4",
    settings=GeminiLiveVertexLLMService.Settings(
        model="google/gemini-3.8-live",
        voice="Charon",
        system_instruction="You are a helpful assistant.",
        temperature=0.7,
        max_tokens=2048,
        vad=GeminiVADParams(
            silence_duration_ms=500,
        ),
    ),
)
```

## Methods

`set_audio_input_paused()` and `set_video_input_paused()` work as on [Gemini Live](https://docs.pipecat.ai/api-reference/server/services/s2s/gemini-live.md#methods).

## Notes

* **No `api_key` parameter**: Unlike the base `GeminiLiveLLMService`, Vertex AI uses service account credentials or ADC for authentication. Passing `api_key` will raise a `ValueError`.
* **Authentication priority**: The service tries credentials in this order: (1) `credentials` JSON string, (2) `credentials_path` file, (3) Application Default Credentials (ADC). If none of these yields credentials, the constructor raises `ValueError`.
* **File API not supported**: The Gemini File API is not available through Vertex AI. Use Google Cloud Storage for file handling instead. Accessing `file_api` raises `NotImplementedError`.
* **Model naming**: Vertex AI uses different model identifiers (e.g., `"google/gemini-3.8-live"`) compared to the Google AI variant.
* **Async tool limitation**: Vertex AI's Gemini Live endpoint does not support NON\_BLOCKING tool calls. Functions registered with `cancel_on_interruption=False` fall back to synchronous behavior (the conversation pauses while the tool runs), and the service logs an error and pushes a non-fatal `ErrorFrame` the first time one is used. Use `cancel_on_interruption=True` (the default) or use a non-realtime LLM service if your tool requires async semantics.
* **All other features** (VAD, context compression, thinking, function calling, etc.) work identically to the base [Gemini Live](https://docs.pipecat.ai/api-reference/server/services/s2s/gemini-live.md) service.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
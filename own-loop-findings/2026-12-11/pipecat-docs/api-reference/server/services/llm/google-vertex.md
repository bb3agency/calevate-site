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

# Google Vertex AI LLM

> GoogleVertexLLMService extends GoogleLLMService with Vertex AI authentication for running Gemini models on Google Cloud.

## Overview

`GoogleVertexLLMService` provides access to Google's language models through Vertex AI. It extends `GoogleLLMService` with Vertex AI authentication, connecting to Google's enterprise AI services with enhanced security and compliance.

> [card] [Vertex AI LLM API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.google.vertex.llm.html)
>
> Pipecat's API methods for Google Vertex AI integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/function-calling/function-calling-google-vertex.py)
>
> Browse examples using Vertex AI models

> [card] [Vertex AI Documentation](https://cloud.google.com/vertex-ai/generative-ai/docs/model-reference/inference)
>
> Official Google Vertex AI documentation

> [card] [Google Cloud Console](https://console.cloud.google.com/vertex-ai)
>
> Access Vertex AI and manage credentials

## Installation

To use Google Vertex AI services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[google]"
```

## Prerequisites

### Google Cloud Setup

Before using Google Vertex AI LLM services, you need:

1. **Google Cloud Account**: Sign up at [Google Cloud Console](https://console.cloud.google.com/)
2. **Project Setup**: Create a project and enable the Vertex AI API
3. **Service Account**: Create a service account with Vertex AI permissions
4. **Authentication**: Set up credentials via service account key or Application Default Credentials

### Required Environment Variables

* `GOOGLE_APPLICATION_CREDENTIALS`: Path to your service account key file (recommended)
* Or use Application Default Credentials for cloud deployments

## Configuration

**credentials** `str` (default: None)

JSON string of Google service account credentials for authentication.

**credentials\_path** `str` (default: None)

Path to the service account JSON key file. Alternative to providing
credentials as a string.

**project\_id** `str` *required*

Google Cloud project ID.

**location** `str` (default: global)

Location for the Vertex AI endpoint. Defaults to `"global"`, the only location
that serves the Gemini 3 series; the regional endpoints (e.g., `"us-east4"`,
`"us-central1"`) serve the Gemini 2.5 series.

**model** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=GoogleVertexLLMService.Settings(model=...)` instead.

**params** `GoogleLLMService.InputParams` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=GoogleVertexLLMService.Settings(...)` instead.

**settings** `GoogleVertexLLMService.Settings` (default: None)

Runtime-configurable settings. See [Google Gemini
Settings](https://docs.pipecat.ai/api-reference/server/services/llm/google.md#settings) for the full
parameter reference.

**system\_instruction** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=GoogleVertexLLMService.Settings(system_instruction=...)` instead.

**tools** `list` (default: None)

List of available tools/functions for the model. Used only when the context
carries no tools, and ignored by `run_inference()`.

**tool\_config** `dict` (default: None)

Configuration for tool usage behavior. Ignored by `run_inference()`.

**http\_options** `HttpOptions` (default: None)

HTTP options for the Google AI client.

**stream\_idle\_timeout\_secs** `float | None` (default: 20.0)

How long to wait for the next chunk of a streamed response before giving up on
it. Bounds the wait when the API accepts a request and then stops producing
without closing the stream. This is a gap between chunks, not a limit on how
long a response may take overall. The first chunk is the slowest, since its
wait spans the whole round trip including any thinking the model does before
it emits anything; raise this for models configured to think at length. Set to
`None` to wait indefinitely. Inherited from `GoogleLLMService`.

**retry\_timeout\_secs** `float | None` (default: 5.0)

How long to wait for the first chunk before giving up on the request and
re-issuing it, when `retry_on_timeout` is set. Like the first-chunk wait
above, this window spans the whole round trip including any thinking, so it is
only a good fit for models that start emitting quickly. Inherited from
`GoogleLLMService`.

**retry\_on\_timeout** `bool | None` (default: False)

Whether to re-issue the request once if the first chunk doesn't arrive within
`retry_timeout_secs`. Only the first chunk is retried: once a chunk has been
pushed downstream, re-issuing would duplicate the response. Inherited from
`GoogleLLMService`.

## Usage

### Basic Setup

```python theme={null}
import os
from pipecat.services.google.vertex.llm import GoogleVertexLLMService

llm = GoogleVertexLLMService(
    credentials_path=os.getenv("GOOGLE_APPLICATION_CREDENTIALS"),
    project_id="my-gcp-project",
    settings=GoogleVertexLLMService.Settings(
        model="gemini-3.8-flash",
    ),
)
```

### With Credentials JSON String

```python theme={null}
from pipecat.services.google.vertex.llm import GoogleVertexLLMService

llm = GoogleVertexLLMService(
    credentials=os.getenv("GOOGLE_CREDENTIALS_JSON"),
    project_id="my-gcp-project",
    settings=GoogleVertexLLMService.Settings(
        model="gemini-3.8-flash",
        temperature=0.7,
        top_p=0.9,
    ),
)
```

### With Application Default Credentials

```python theme={null}
from pipecat.services.google.vertex.llm import GoogleVertexLLMService

# Uses ADC when neither credentials nor credentials_path is provided
llm = GoogleVertexLLMService(
    project_id="my-gcp-project",
    settings=GoogleVertexLLMService.Settings(
        model="gemini-3.8-flash",
    ),
)
```

### With Safety Settings

```python theme={null}
from google.genai.types import HarmBlockThreshold, HarmCategory, SafetySetting
from pipecat.services.google.vertex.llm import GoogleVertexLLMService

llm = GoogleVertexLLMService(
    credentials_path=os.getenv("GOOGLE_APPLICATION_CREDENTIALS"),
    project_id="my-gcp-project",
    settings=GoogleVertexLLMService.Settings(
        model="gemini-3.8-flash",
        safety_settings=[
            SafetySetting(
                category=HarmCategory.HARM_CATEGORY_HATE_SPEECH,
                threshold=HarmBlockThreshold.BLOCK_LOW_AND_ABOVE,
            ),
        ],
    ),
)
```

## Notes

* This service does **not** accept an `api_key` parameter: passing one raises `ValueError`. Use `credentials`, `credentials_path`, or Application Default Credentials instead.
* `GoogleVertexLLMService` extends `GoogleLLMService` and uses the Google AI Python SDK with Vertex AI authentication.
* Authentication supports three methods: direct JSON credentials string, path to a service account key file, or Application Default Credentials (ADC). The constructor raises `ValueError` when none of them yields credentials.
* The `project_id` parameter is required. The default `location` is `"global"`, which serves the Gemini 3 series. Regional endpoints (e.g., `"us-east4"`, `"us-central1"`) serve the Gemini 2.5 series. To use Gemini 2.5 models, explicitly pass `location="us-east4"` or another regional endpoint.
* The default model is `gemini-3.8-flash`, with a default thinking level of `low`. To use a Gemini 2.5 model, pass `settings=GoogleVertexLLMService.Settings(model="gemini-2.5-flash")` and `location="us-east4"`.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
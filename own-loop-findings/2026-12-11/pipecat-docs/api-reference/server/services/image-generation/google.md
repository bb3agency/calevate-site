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

# Google Image Generation

> GoogleImageGenService generates images with Google's Gemini image models from text prompts in Pipecat pipelines.

## Overview

`GoogleImageGenService` provides high-quality image generation capabilities using Google's Gemini image models. It supports generating multiple images from text prompts with various customization options and advanced prompt understanding for photorealistic and artistic image creation.

> [card] [Google Image Generation API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.google.image.html)
>
> Pipecat's API methods for Google image generation

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/getting-started/03-still-frame.py)
>
> Browse examples using Google image generation

> [card] [Gemini Image Generation Documentation](https://cloud.google.com/vertex-ai/generative-ai/docs/image/overview)
>
> Official Google Gemini image generation documentation

> [card] [Google Cloud Console](https://console.cloud.google.com/)
>
> Access Gemini models and manage API keys

## Installation

To use Google image generation services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[google]"
```

## Prerequisites

### Google Cloud Setup

Before using Google image generation services, you need:

1. **Google Cloud Account**: Set up at [Google Cloud Console](https://console.cloud.google.com/)
2. **API Key**: Generate a Google API key with Gemini API access
3. **Project Configuration**: Enable Gemini API for your project
4. **Model Access**: Ensure access to Gemini image models

### Required Environment Variables

* `GOOGLE_API_KEY`: Your Google API key for authentication

## Configuration

**api\_key** `str` *required*

Google AI API key for authentication.

**params** `InputParams` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=GoogleImageGenService.Settings(...)` instead.

**http\_options** `Any` (default: None)

HTTP options for the Google AI client. The API version defaults to `v1beta`
unless set here.

**settings** `GoogleImageGenService.Settings` (default: None)

Runtime-configurable generation settings. See [Settings](#settings) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `GoogleImageGenService.Settings(...)`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"gemini-3.1-flash-image"` | Gemini image model identifier. *(Inherited from base settings.)* |
| `number_of_images` | `int` | `1` | Number of images to generate per prompt (1-8). Each image is a separate request. |
| `aspect_ratio` | `str \| None` | `"1:1"` | Aspect ratio of generated images, such as `"1:1"` or `"16:9"`. `None` leaves the model's own default in place. |
| `image_size` | `str \| None` | `None` | Resolution of generated images, one of `"1K"`, `"2K"` or `"4K"`. `None` leaves the model's own default in place. Supported sizes vary by model. |
| `negative_prompt` | `str \| None` | `None` | *Deprecated since 1.13.0, removed in 2.0.0.* No replacement. Gemini image models do not accept a negative prompt, so the value is ignored. |

## Usage

### Basic Setup

```python theme={null}
import os

from pipecat.services.google.image import GoogleImageGenService

image_gen = GoogleImageGenService(
    api_key=os.getenv("GOOGLE_API_KEY"),
)
```

### With Settings

```python theme={null}
image_gen = GoogleImageGenService(
    api_key=os.getenv("GOOGLE_API_KEY"),
    settings=GoogleImageGenService.Settings(
        model="gemini-3.1-flash-image",
        number_of_images=2,
        aspect_ratio="16:9",
    ),
)
```

## Notes

* **RGB output**: Generated images are converted to RGB format for compatibility with output transports that render RGB video by default.
* **Sequential generation**: When `number_of_images` is greater than 1, each image is generated in a separate request, processed one after another.
* **No HTTP session needed**: Google returns image data directly in the API response, so no separate HTTP session is required for downloading.
* **Metrics support**: Google image generation supports TTFB metrics tracking.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
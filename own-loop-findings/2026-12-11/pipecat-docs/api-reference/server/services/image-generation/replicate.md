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

# Replicate Image Generation

> ReplicateImageGenService generates images from text prompts using models hosted on Replicate, within Pipecat pipelines.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [bnovik0v](https://github.com/bnovik0v)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/bnovik0v/pipecat-replicate)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`ReplicateImageGenService` generates images from text prompts using models
hosted on [Replicate](https://replicate.com/), such as
`black-forest-labs/flux-schnell`. Any text-to-image model available on Replicate
can be used by setting the `model` parameter.

> [card] [Source Repository](https://github.com/bnovik0v/pipecat-replicate)
>
> Source code, examples, and issues for the Replicate integration

> [card] [PyPI Package](https://pypi.org/project/pipecat-replicate/)
>
> The `pipecat-replicate` package on PyPI

> [card] [Replicate Models](https://replicate.com/explore)
>
> Browse text-to-image models available on Replicate

> [card] [API Tokens](https://replicate.com/account/api-tokens)
>
> Create and manage your Replicate API tokens

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-replicate
```

## Prerequisites

### Replicate Account Setup

Before using the Replicate image generation service, you need:

1. **Replicate Account**: Sign up at [Replicate](https://replicate.com/)
2. **API Token**: Create a token from your [account settings](https://replicate.com/account/api-tokens)

### Required Environment Variables

* `REPLICATE_API_TOKEN`: Your Replicate API token for authentication

## Configuration

**aiohttp\_session** `aiohttp.ClientSession` *required*

HTTP client session used for Replicate API requests and image downloads.

**api\_token** `str` (default: None)

Replicate API token. Falls back to the `REPLICATE_API_TOKEN` environment
variable if not provided.

**settings** `ReplicateImageGenService.Settings` (default: None)

Runtime-configurable generation settings. See [Settings](#settings) below.

**base\_url** `str` (default: [https://api.replicate.com/v1](https://api.replicate.com/v1))

Base URL for the Replicate API.

**wait\_timeout\_secs** `int` (default: 60)

Sync wait duration passed in the Replicate `Prefer` header.

**poll\_interval\_secs** `float` (default: 0.5)

How often to poll Replicate for prediction status.

**max\_poll\_attempts** `int` (default: 120)

Maximum number of polling attempts before giving up.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument
using `ReplicateImageGenService.Settings(...)`.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"black-forest-labs/flux-schnell"` | Replicate model identifier. Use `owner/name`, or `owner/name:version`. |
| `aspect_ratio` | `str` | `"1:1"` | Aspect ratio for generated images. |
| `num_outputs` | `int` | `1` | Number of images to generate (1–4). |
| `num_inference_steps` | `int` | `4` | Number of denoising steps. |
| `seed` | `int` | `None` | Random seed for reproducible generation. `None` uses a random seed. |
| `output_format` | `str` | `"webp"` | Output image format. |
| `output_quality` | `int` | `80` | Output quality (0–100). |
| `disable_safety_checker` | `bool` | `False` | Whether to disable the model safety checker. |
| `go_fast` | `bool` | `True` | Use the model's faster generation mode. |
| `megapixels` | `str` | `"1"` | Approximate megapixel count for generated images. |

> [!NOTE]
>
> Available parameters and defaults are defined by the integration and the
> selected Replicate model. See the [source
> repository](https://github.com/bnovik0v/pipecat-replicate) for the
> authoritative, up-to-date list.

## Usage

```python theme={null}
import aiohttp
from pipecat_replicate import ReplicateImageGenService
from pipecat.frames.frames import TextFrame

async with aiohttp.ClientSession() as session:
    image_gen = ReplicateImageGenService(
        aiohttp_session=session,
        settings=ReplicateImageGenService.Settings(
            model="black-forest-labs/flux-schnell",
            aspect_ratio="1:1",
        ),
    )

    # ... add image_gen to your pipeline, then queue a prompt:
    await task.queue_frames(
        [TextFrame("a cat in the style of a screenprint poster")]
    )
```

## Compatibility

Tested with Pipecat v0.0.108. Check the [source
repository](https://github.com/bnovik0v/pipecat-replicate) for the latest tested
version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
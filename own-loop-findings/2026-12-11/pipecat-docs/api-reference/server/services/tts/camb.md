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

# Camb AI Text-to-Speech

> CambTTSService streams high-quality TTS using Camb AI's MARS model family, with multiple model and voice options.

## Overview

`CambTTSService` provides high-quality text-to-speech synthesis using Camb AI's MARS model family with streaming capabilities. The service offers multiple model options optimized for different use cases: `mars-flash` for fast inference and `mars-pro` for high-quality output.

> [card] [Camb AI TTS API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.camb.tts.html)
>
> Pipecat's API methods for Camb AI TTS integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-camb.py)
>
> Complete example with interruption handling

> [card] [Camb AI Documentation](https://docs.camb.ai/)
>
> Official Camb AI API documentation

> [card] [Camb AI Platform](https://studio.camb.ai/)
>
> Access the Camb AI studio platform

## Installation

To use Camb AI services, install the required dependencies:

```bash theme={null}
uv add "pipecat-ai[camb]"
```

## Prerequisites

### Camb AI Account Setup

Before using Camb AI TTS services, you need:

1. **Camb AI Account**: Sign up at [Camb AI](https://studio.camb.ai/)
2. **API Key**: Generate an API key from your account dashboard
3. **Voice Selection**: Choose voice IDs from the platform

### Required Environment Variables

* `CAMB_API_KEY`: Your Camb AI API key for authentication

## Configuration

### CambTTSService

**api\_key** `str` *required*

Camb.ai API key for authentication.

**voice\_id** `int` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=CambTTSService.Settings(...)` instead.

**model** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=CambTTSService.Settings(...)` instead.

**timeout** `float` (default: 60.0)

Request timeout in seconds. 60 seconds is the minimum recommended by Camb.ai.

**sample\_rate** `int` (default: None)

Output audio sample rate in Hz. If `None`, uses the model-specific default
(22050 for mars-flash, 48000 for mars-pro).

**params** `InputParams` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=CambTTSService.Settings(...)` instead.

**settings** `CambTTSService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `CambTTSService.Settings(...)`. These can be updated mid-conversation with `TTSUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"mars-flash"` | Model identifier. *(Inherited.)* The output sample rate is picked from the model at startup, so switching at runtime between models with different rates (`mars-pro` and the others) produces audio at the wrong rate. |
| `voice` | `int` | `147320` | Voice identifier. |
| `language` | `Language \| str` | `"en-us"` | Language for synthesis. *(Inherited.)* |
| `user_instructions` | `str` | `None` | Instructions to guide voice synthesis style. Sent only when `model` is `"mars-instruct"`. |

## Usage

### Basic Setup

```python theme={null}
import os

from pipecat.services.camb.tts import CambTTSService

tts = CambTTSService(
    api_key=os.getenv("CAMB_API_KEY"),
    settings=CambTTSService.Settings(
        model="mars-flash",
        voice=12345,
    ),
)
```

### With Language Customization

```python theme={null}
from pipecat.transcriptions.language import Language

tts = CambTTSService(
    api_key=os.getenv("CAMB_API_KEY"),
    settings=CambTTSService.Settings(
        model="mars-flash",
        language=Language.FR,
    ),
)
```

## Notes

> [!TIP]
>
> Set the `audio_out_sample_rate` in `PipelineParams` to match the model's
> sample rate (22050 for `mars-flash`, 48000 for `mars-pro`) for optimal
> quality. See the [example
> implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-camb.py)
> for usage.

* **Model-specific sample rates**: Each model has a fixed output sample rate. Setting a mismatched `sample_rate` will produce a warning and may cause audio issues.
* **Text length limit**: Input text is limited to 3000 characters per request. Longer text is automatically truncated with a warning.
* **140+ languages**: Camb.ai supports a wide range of languages through BCP-47 codes.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
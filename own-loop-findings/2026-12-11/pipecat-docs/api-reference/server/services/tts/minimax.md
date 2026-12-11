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

# MiniMax Text-to-Speech

> TTS with MiniMaxHttpTTSService on MiniMax's T2A HTTP API: streaming audio, emotion control, language boost, and voice options.

## Overview

`MiniMaxHttpTTSService` provides high-quality text-to-speech synthesis using MiniMax's T2A (Text-to-Audio) API with streaming capabilities, emotional voice control, and support for multiple languages. The service offers various models optimized for different use cases, from low-latency to high-definition audio quality.

> [card] [MiniMax TTS API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.minimax.tts.html)
>
> Pipecat's API methods for MiniMax TTS integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-minimax.py)
>
> Complete example using MiniMax TTS

> [card] [MiniMax Documentation](https://platform.minimax.io/docs/api-reference/speech-t2a-http)
>
> Official MiniMax T2A API documentation

> [card] [MiniMax Platform](https://www.minimax.io/platform/)
>
> Access voice models and API credentials

## Installation

To use MiniMax services, no additional dependencies are required beyond the base installation:

```bash theme={null}
uv add "pipecat-ai"
```

## Prerequisites

### MiniMax Account Setup

Before using MiniMax TTS services, you need:

1. **MiniMax Account**: Sign up at [MiniMax Platform](https://www.minimax.io/platform/)
2. **API Credentials**: Get your API key and Group ID from the platform
3. **Voice Selection**: Choose from available voice models and emotional settings

### Required Environment Variables

* `MINIMAX_API_KEY`: Your MiniMax API key for authentication
* `MINIMAX_GROUP_ID`: Your MiniMax group ID

## Configuration

### MiniMaxHttpTTSService

**api\_key** `str` *required*

MiniMax API key for authentication.

**group\_id** `str` *required*

MiniMax Group ID to identify project.

**voice\_id** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=MiniMaxHttpTTSService.Settings(...)` instead.

**model** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=MiniMaxHttpTTSService.Settings(...)` instead.

**base\_url** `str` (default: [https://api.minimax.io/v1/t2a\_v2](https://api.minimax.io/v1/t2a_v2))

API base URL. Use `https://api.minimaxi.chat/v1/t2a_v2` for mainland China or
`https://api-uw.minimax.io/v1/t2a_v2` for western United States.

**aiohttp\_session** `aiohttp.ClientSession` *required*

An aiohttp session for HTTP requests.

**sample\_rate** `int` (default: None)

Output audio sample rate in Hz. When `None`, uses the pipeline's configured
sample rate.

**stream** `bool` (default: True)

Whether to request a streaming response from the MiniMax API.

**params** `InputParams` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=MiniMaxHttpTTSService.Settings(...)` instead.

**settings** `MiniMaxHttpTTSService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `MiniMaxHttpTTSService.Settings(...)`. These can be updated mid-conversation with `TTSUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"speech-2.8-turbo"` | Model identifier. *(Inherited.)* |
| `voice` | `str` | `"Calm_Woman"` | Voice identifier. *(Inherited.)* |
| `language` | `Language \| str` | `None` | Language used to split text into sentences; not sent to MiniMax. Use `language_boost` for synthesis. *(Inherited.)* |
| `speed` | `float` | `1.0` | Speech speed. |
| `volume` | `float` | `1.0` | Volume level. |
| `pitch` | `int` | `0` | Pitch adjustment. |
| `emotion` | `str` | `None` | Emotion for synthesis: `"happy"`, `"sad"`, `"angry"`, `"fearful"`, `"disgusted"`, `"surprised"`, `"calm"`, `"fluent"`, or `"whisper"`. `"fluent"` and `"whisper"` need a speech-2.6 model. |
| `text_normalization` | `bool` | `None` | *Deprecated since 1.16.0, removed in 2.0.0.* Use `text_normalization_mode="basic"` instead. |
| `text_normalization_mode` | `str` | `None` | Normalization mode: `"basic"` (rule-based) or `"quality"`. Takes precedence over `text_normalization`. `"quality"` applies to non-streaming requests on the speech-2.6 and speech-2.8 models, and is treated as `"basic"` elsewhere. |
| `latex_read` | `bool` | `None` | Whether to read LaTeX formulas. |
| `language_boost` | `str` | `None` | MiniMax language name to boost, such as `"Chinese"`. `None` omits it. |
| `pronunciation_dict` | `list[str]` | `None` | Pronunciation replacements, each an `"original/replacement"` string. The replacement is plain text (`"omg/oh my god"`), IPA in parentheses (`"Pipecat/(ˈpaɪpkæt)"`), pinyin with tone numbers in parentheses (`"处理/(chu3)(li3)"`), or Japanese kana. If this doesn't give the results you want, try `replace_text` rules through the `text_transforms` parameter, which Pipecat applies before the text reaches the provider. `None` omits it. |

## Usage

### Basic Setup

```python theme={null}
import os

import aiohttp
from pipecat.services.minimax.tts import MiniMaxHttpTTSService

async with aiohttp.ClientSession() as session:
    tts = MiniMaxHttpTTSService(
        api_key=os.getenv("MINIMAX_API_KEY"),
        group_id=os.getenv("MINIMAX_GROUP_ID"),
        aiohttp_session=session,
    )
```

### With Voice Customization

```python theme={null}
import aiohttp
from pipecat.services.minimax.tts import MiniMaxHttpTTSService

async with aiohttp.ClientSession() as session:
    tts = MiniMaxHttpTTSService(
        api_key=os.getenv("MINIMAX_API_KEY"),
        group_id=os.getenv("MINIMAX_GROUP_ID"),
        aiohttp_session=session,
        settings=MiniMaxHttpTTSService.Settings(
            voice="Calm_Woman",
            model="speech-02-hd",
            language_boost="Chinese",
            speed=1.2,
            emotion="happy",
        ),
    )
```

## Notes

* **HTTP-based streaming**: MiniMax uses an HTTP streaming API, not WebSocket. Audio data is returned in hex-encoded PCM chunks.
* **Emotional voice control**: The `emotion` parameter lets you adjust the emotional tone of the voice without changing the voice model itself.
* **Model selection**: The `speech-2.6-*` models support additional languages (Filipino, Tamil, Persian). Use `turbo` variants for lower latency or `hd` variants for higher quality.
* **The Python class is named `MiniMaxHttpTTSService`**, not `MiniMaxTTSService`.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
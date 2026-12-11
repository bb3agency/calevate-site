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

# Coqui XTTS Text-to-Speech

> XTTSService provides multilingual TTS through a locally hosted Coqui XTTS streaming server, using its built-in studio speakers.

> [!WARNING]
>
> `XTTSService` is deprecated as of v1.7.0 and will be removed in v2.0.0. The [Coqui XTTS streaming server](https://github.com/coqui-ai/xtts-streaming-server) it connects to has been unmaintained since February 2024 and pins a commit of the discontinued `coqui-ai/TTS` library. The XTTS-v2 model is licensed for non-commercial use only.
>
> **Alternatives:**
>
> * [`KokoroTTSService`](https://docs.pipecat.ai/api-reference/server/services/tts/kokoro) — Maintained local TTS service
> * [`PiperTTSService`](https://docs.pipecat.ai/api-reference/server/services/tts/piper) — Maintained local TTS service
> * [`pipecat-xtts-vllm`](https://docs.pipecat.ai/api-reference/server/services/tts/xtts-vllm) — Community-maintained package targeting a current XTTSv2 serving stack

## Overview

`XTTSService` provides multilingual voice synthesis through a locally hosted Coqui XTTS-v2 streaming server, speaking with one of the server's studio speakers.

> [card] [XTTS API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.xtts.tts.html)
>
> Pipecat's API methods for XTTS integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-xtts.py)
>
> Complete example with a studio speaker

> [card] [XTTS Repository](https://github.com/coqui-ai/xtts-streaming-server)
>
> Official XTTS streaming server repository

## Installation

XTTS requires a running streaming server. Start the server using Docker:

```bash theme={null}
docker run --gpus=all -e COQUI_TOS_AGREED=1 --rm -p 8000:80 \
  ghcr.io/coqui-ai/xtts-streaming-server:latest-cuda121
```

## Prerequisites

### XTTS Server Setup

Before using `XTTSService`, you need:

1. **Docker Environment**: Set up Docker with GPU support for optimal performance
2. **XTTS Server**: Run the XTTS streaming server container

### Required Configuration

* **Server URL**: Configure the XTTS server endpoint (default: `http://localhost:8000`)
* **Voice Selection**: Choose one of the server's studio speakers

> [!NOTE]
>
> GPU acceleration is recommended for optimal performance. The server requires
> CUDA support for best results.

## Configuration

### XTTSService

**voice\_id** `str` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=XTTSService.Settings(voice=...)` instead.

**base\_url** `str` *required*

Base URL of the XTTS streaming server (e.g. `http://localhost:8000`).

**aiohttp\_session** `aiohttp.ClientSession` *required*

An aiohttp session for HTTP requests to the XTTS server.

**language** `Language` *deprecated* (default: Language.EN)

*Deprecated since 0.0.106, removed in 2.0.0.* Use
`settings=XTTSService.Settings(language=...)` instead.

**settings** `XTTSService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

**sample\_rate** `int` (default: None)

Output audio sample rate in Hz. When `None`, uses the pipeline's configured
sample rate. Audio is automatically resampled from XTTS's native 24kHz output.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using `XTTSService.Settings(...)`. These can be updated mid-conversation with `TTSUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `None` | Not sent by this service; reported only as the model name in metrics and traces. *(Inherited.)* |
| `voice` | `str` | `None` | Studio speaker name. Required: the constructor raises `ValueError` when it isn't set. *(Inherited.)* |
| `language` | `Language \| str` | `Language.EN` | Language for synthesis. *(Inherited.)* |

## Usage

### Basic Setup

```python theme={null}
import aiohttp
from pipecat.services.xtts.tts import XTTSService

async with aiohttp.ClientSession() as session:
    tts = XTTSService(
        settings=XTTSService.Settings(
            voice="Ana Florence",
        ),
        base_url="http://localhost:8000",
        aiohttp_session=session,
    )
```

### With Language Configuration

```python theme={null}
import aiohttp
from pipecat.services.xtts.tts import XTTSService
from pipecat.transcriptions.language import Language

async with aiohttp.ClientSession() as session:
    tts = XTTSService(
        settings=XTTSService.Settings(
            voice="Ana Florence",
            language=Language.ES,
        ),
        base_url="http://localhost:8000",
        aiohttp_session=session,
    )
```

## Notes

* **Local server required**: XTTS requires a locally running streaming server (via Docker). The service connects to this server over HTTP.
* **Studio speakers**: On startup, the service fetches available "studio speakers" from the server's `/studio_speakers` endpoint. The `voice` setting must match one of these speakers; otherwise each request pushes an `ErrorFrame`.
* **Audio resampling**: XTTS natively outputs audio at 24kHz. The service automatically resamples to match the pipeline's configured sample rate.
* **GPU recommended**: The XTTS server performs best with CUDA-enabled GPU acceleration. CPU inference is significantly slower.
* **No API key required**: XTTS runs locally, so no external API credentials are needed.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
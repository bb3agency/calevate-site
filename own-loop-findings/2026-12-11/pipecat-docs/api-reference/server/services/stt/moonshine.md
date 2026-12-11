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

# Moonshine Speech-to-Text

> Offline STT with MoonshineSTTService: small, fast Moonshine ASR models running locally on CPU via ONNX Runtime, no GPU or API key.

## Overview

`MoonshineSTTService` provides offline speech recognition using Moonshine's small, fast ASR models running locally on the CPU via ONNX Runtime. No GPU required, no API key needed - models download once on first use and are cached locally for privacy-focused transcription.

> [card] [Moonshine STT API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.moonshine.stt.html)
>
> Pipecat's API methods for Moonshine STT integration

> [card] [Moonshine Example](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-moonshine.py)
>
> Complete example with Moonshine STT

> [card] [Moonshine Documentation](https://github.com/moonshine-ai/moonshine)
>
> Moonshine ASR model details and research

> [card] [Moonshine Voice Package](https://pypi.org/project/moonshine-voice/)
>
> Python package for Moonshine models

## Installation

```bash theme={null}
uv add "pipecat-ai[moonshine]"
```

## Prerequisites

### Local Model Setup

Before using Moonshine STT service, you need:

1. **Model Selection**: Choose appropriate Moonshine model size (tiny, base, small-streaming, medium-streaming)
2. **Storage Space**: Ensure sufficient disk space for model downloads (models are cached after first use)
3. **CPU Resources**: Moonshine runs efficiently on CPU via ONNX Runtime

### Configuration Options

* **Model Size**: Balance between accuracy and performance based on your needs
* **Language Support**: Moonshine supports Arabic, Chinese, English, German, Japanese, Korean, Spanish, Tagalog, Ukrainian, and Vietnamese
* **No API Key**: Runs entirely locally for complete privacy

> [!TIP]
>
> No API keys or GPU required - Moonshine runs efficiently on CPU for complete
> privacy.

## Configuration

**settings** `MoonshineSTTService.Settings` (default: None)

Runtime-configurable settings for the STT service. See [MoonshineSTTService
Settings](#moonshinesttsettings) below.

## MoonshineSTTSettings

Runtime-configurable settings passed via the `settings` constructor argument using `MoonshineSTTService.Settings(...)`. These can be updated mid-conversation with `STTUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str \| Model` | `Model.SMALL_STREAMING` | Moonshine model architecture. Available models: `TINY`, `BASE`, `TINY_STREAMING`, `BASE_STREAMING`, `SMALL_STREAMING` (default), `MEDIUM_STREAMING`. English publishes the widest range and is the only language with `MEDIUM_STREAMING`; most other languages ship one to four models. An unavailable architecture falls back to the best model for that language. |
| `language` | `Language \| str` | `Language.EN` | Language for transcription. Moonshine publishes models for Arabic, Chinese, English, German, Japanese, Korean, Spanish, Tagalog, Ukrainian, and Vietnamese; regional variants (e.g., `Language.ES_MX`) resolve to their base code. The constructor raises `ValueError` when the language is `None` or has no Moonshine model. *(Inherited from base STT settings.)* |

## Usage

### Basic Setup

```python theme={null}
from pipecat.services.moonshine.stt import MoonshineSTTService

stt = MoonshineSTTService()
```

### With Custom Model

```python theme={null}
from pipecat.services.moonshine.stt import MoonshineSTTService, Model

stt = MoonshineSTTService(
    settings=MoonshineSTTService.Settings(
        model=Model.MEDIUM_STREAMING,
    ),
)
```

### With Custom Language

```python theme={null}
from pipecat.services.moonshine.stt import MoonshineSTTService, Model
from pipecat.transcriptions.language import Language

stt = MoonshineSTTService(
    settings=MoonshineSTTService.Settings(
        model=Model.SMALL_STREAMING,
        language=Language.ES,
    ),
)
```

### With Model as String

```python theme={null}
from pipecat.services.moonshine.stt import MoonshineSTTService

stt = MoonshineSTTService(
    settings=MoonshineSTTService.Settings(
        model="base",
    ),
)
```

## Notes

* **First run downloads**: The selected model downloads from the Moonshine model hub on first use and is cached locally. Later runs load it from the cache.
* **Runtime model reloading**: Models are language-specific, so a `language` or `model` change sent with `STTUpdateSettingsFrame` reloads the model. A failed reload keeps the loaded model and pushes an `ErrorFrame`.
* **Segmented transcription**: `MoonshineSTTService` extends `SegmentedSTTService`, meaning it processes complete audio segments after VAD detects the user has stopped speaking.
* **CPU-only**: Moonshine runs efficiently on CPU via ONNX Runtime, so no GPU is required. This makes it ideal for resource-constrained environments.
* **Audio format**: Moonshine reads 16-bit mono PCM audio at 16 kHz. The service resamples each segment to 16 kHz, so any pipeline input sample rate works.
* **Model variants**: The streaming-capable models (`TINY_STREAMING`, `BASE_STREAMING`, `SMALL_STREAMING`, `MEDIUM_STREAMING`) can be run in batch mode just like the non-streaming variants. The larger streaming models (`SMALL_STREAMING`, `MEDIUM_STREAMING`) are only available in streaming form.
* **Language support**: Moonshine supports Arabic, Chinese, English, German, Japanese, Korean, Spanish, Tagalog, Ukrainian, and Vietnamese. Regional variants (e.g., `Language.ES_MX`) resolve to their base code. Models are MIT-licensed in every language and size, except the legacy non-streaming models for languages other than English (`TINY` and `BASE`), which are under the non-commercial [Moonshine Community License](https://www.moonshine.ai/license).
* **No external dependencies**: Unlike API-based STT services, Moonshine requires no API keys or network connectivity after the initial model download.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
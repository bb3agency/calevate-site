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

# Whisper Speech-to-Text

> Offline STT with WhisperSTTService: OpenAI Whisper models running locally, with multiple sizes and hardware acceleration.

## Overview

`WhisperSTTService` provides offline speech recognition using OpenAI's Whisper models running locally. Supports multiple model sizes and hardware acceleration options including CPU, CUDA, and Apple Silicon (MLX) for privacy-focused transcription without external API calls.

> [card] [Whisper STT API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.whisper.stt.html)
>
> Pipecat's API methods for Whisper STT integration

> [card] [Standard Whisper Example](https://github.com/pipecat-ai/pipecat/blob/main/examples/transcription/transcription-whisper.py)
>
> Complete example with standard Whisper

> [card] [Whisper Documentation](https://github.com/openai/whisper)
>
> OpenAI's Whisper research paper and model details

> [card] [MLX Whisper Example](https://github.com/pipecat-ai/pipecat/blob/main/examples/transcription/transcription-whisper-mlx.py)
>
> Apple Silicon optimized example

## Installation

Choose your installation based on your hardware:

### Standard Whisper (CPU/CUDA)

```bash theme={null}
uv add "pipecat-ai[whisper]"
```

### MLX Whisper (Apple Silicon)

```bash theme={null}
uv add "pipecat-ai[mlx-whisper]"
```

> [!NOTE]
>
> MLX Whisper requires macOS on Apple Silicon (arm64). It will not work on other
> platforms, including Intel Macs.

## Prerequisites

### Local Model Setup

Before using Whisper STT services, you need:

1. **Model Selection**: Choose appropriate Whisper model size (tiny, base, small, medium, large)
2. **Hardware Configuration**: Set up CPU, CUDA, or Apple Silicon acceleration
3. **Storage Space**: Ensure sufficient disk space for model downloads

### Configuration Options

* **Model Size**: Balance between accuracy and performance based on your hardware
* **Hardware Acceleration**: Configure CUDA for NVIDIA GPUs or MLX for Apple Silicon
* **Language Support**: Whisper supports 99+ languages out of the box

> [!TIP]
>
> No API keys required - Whisper runs entirely locally for complete privacy.

## Configuration

### WhisperSTTService

Uses Faster Whisper for efficient local transcription on CPU or CUDA devices.

**model** `str | Model` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=WhisperSTTService.Settings(...)` instead.

**device** `str` (default: auto)

Device for inference. Options: `"cpu"`, `"cuda"`, or `"auto"` (auto-detect).

**compute\_type** `str` (default: default)

Compute type for inference. Options include `"default"`, `"int8"`,
`"int8_float16"`, `"float16"`, etc.

**no\_speech\_prob** `float` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=WhisperSTTService.Settings(...)` instead.

**language** `Language` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=WhisperSTTService.Settings(...)` instead.

**settings** `WhisperSTTService.Settings` (default: None)

Runtime-configurable settings for the STT service. See [WhisperSTTService
Settings](#whispersttservice-settings) below.

### WhisperSTTServiceMLX

Optimized for Apple Silicon using MLX Whisper. Models are loaded on demand.

**model** `str | MLXModel` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=WhisperSTTServiceMLX.Settings(...)` instead.

**no\_speech\_prob** `float` *deprecated* (default: None)

Probability threshold for filtering out non-speech segments. *Deprecated in
v0.0.105. Use `settings=WhisperSTTServiceMLX.Settings(...)` instead.*

**language** `Language` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=WhisperSTTServiceMLX.Settings(...)` instead.

**temperature** `float` *deprecated* (default: None)

*Deprecated since 0.0.105, removed in 2.0.0.* Use
`settings=WhisperSTTServiceMLX.Settings(...)` instead.

**settings** `WhisperSTTServiceMLX.Settings` (default: None)

Runtime-configurable settings for the MLX STT service. See
[WhisperSTTServiceMLX Settings](#whispersttservicemlx-settings) below.

### WhisperSTTService Settings

Runtime-configurable settings passed via the `settings` constructor argument using `WhisperSTTService.Settings(...)`. These can be updated mid-conversation with `STTUpdateSettingsFrame`, except `model`, which isn't applied at runtime: the service keeps the model it loaded at construction. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `Model.DISTIL_MEDIUM_EN` | Whisper model to use. *(Inherited from base STT settings.)* |
| `language` | `Language \| str` | `Language.EN` | Default language for transcription. *(Inherited from base STT settings.)* |
| `no_speech_prob` | `float` | `0.4` | Probability threshold for filtering out non-speech segments. |
| `hotwords` | `str \| None` | `None` | Words or phrases to bias transcription towards (space-separated). |
| `initial_prompt` | `str \| None` | `None` | Text prepended as preceding context to steer style, punctuation and spelling. |

### WhisperSTTServiceMLX Settings

Runtime-configurable settings passed via the `settings` constructor argument using `WhisperSTTServiceMLX.Settings(...)`. These can be updated mid-conversation with `STTUpdateSettingsFrame`. See [Service Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `MLXModel.TINY` | MLX Whisper model to use. *(Inherited from base STT settings.)* |
| `language` | `Language \| str` | `Language.EN` | Default language for transcription. *(Inherited from base STT settings.)* |
| `no_speech_prob` | `float` | `0.6` | Probability threshold for filtering out non-speech segments. |
| `temperature` | `float` | `0.0` | Sampling temperature. Lower values are more deterministic. |
| `engine` | `str` | `"mlx"` | Whisper engine identifier. Not used by this service, so it has no effect. |

## Usage

### Basic Faster Whisper Setup

```python theme={null}
from pipecat.services.whisper.stt import WhisperSTTService

stt = WhisperSTTService(
    settings=WhisperSTTService.Settings(
        model="base",
    ),
)
```

### With CUDA Acceleration

```python theme={null}
from pipecat.services.whisper.stt import WhisperSTTService, Model

stt = WhisperSTTService(
    device="cuda",
    compute_type="float16",
    settings=WhisperSTTService.Settings(
        model=Model.LARGE,
    ),
)
```

### With Custom Language

```python theme={null}
from pipecat.services.whisper.stt import WhisperSTTService, Model
from pipecat.transcriptions.language import Language

stt = WhisperSTTService(
    settings=WhisperSTTService.Settings(
        model=Model.MEDIUM,
        language=Language.FR,
        no_speech_prob=0.5,
    ),
)
```

### MLX Whisper on Apple Silicon

```python theme={null}
from pipecat.services.whisper.stt import WhisperSTTServiceMLX, MLXModel
from pipecat.transcriptions.language import Language

stt = WhisperSTTServiceMLX(
    settings=WhisperSTTServiceMLX.Settings(
        model=MLXModel.LARGE_V3_TURBO,
        language=Language.EN,
        temperature=0.0,
    ),
)
```

## Notes

* **First run downloads**: If the selected model hasn't been downloaded previously, the first run will download it from the Hugging Face model hub. This may take significant time depending on model size.
* **Segmented transcription**: Both `WhisperSTTService` and `WhisperSTTServiceMLX` extend `SegmentedSTTService`, meaning they process complete audio segments after VAD detects the user has stopped speaking.
* **Audio sample rate**: Whisper models read 16 kHz audio. The services resample each segment to 16 kHz, so any pipeline input sample rate works (e.g. 8 kHz telephony).
* **No-speech filtering**: The `no_speech_prob` threshold helps filter out hallucinations. Increase it to be more permissive, decrease it to filter more aggressively.
* **MLX platform requirement**: `WhisperSTTServiceMLX` requires macOS on Apple Silicon (arm64). On other platforms (including Intel Macs), use `WhisperSTTService` instead.
* **MLX quantization**: The `LARGE_V3_TURBO_Q4` model provides reduced memory usage with minimal quality loss on Apple Silicon.
* **Model enums**: `Model` and `MLXModel` are `StrEnum` types, meaning enum members can be compared directly to strings (e.g., `Model.TINY == "tiny"`). Both enum members and plain strings work when setting the model.
* **Language support**: Whisper supports 99+ languages. Use the `Language` enum for type-safe language selection. The default is `Language.EN` (English). Set `language=None` in settings to enable automatic language detection, which will transcribe whatever language the user speaks.
* **English-only model validation**: Models with `.en` in their name (including the default `DISTIL_MEDIUM_EN`) only support English. Constructing `WhisperSTTService` with a language its loaded model doesn't support raises a `ValueError` naming the model and its supported languages, and a later switch to such a language pushes an `ErrorFrame`. `WhisperSTTServiceMLX` doesn't run this check, and accepts runtime language changes. Use a multilingual model (e.g., `LARGE_V3_TURBO`) for non-English transcription.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
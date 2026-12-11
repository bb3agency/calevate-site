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

# Supertonic Text-to-Speech

> SupertonicTTSService wraps the official Supertonic Python SDK as a Pipecat-compatible TTSService for speech synthesis.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [architjambhule66-debug](https://github.com/architjambhule66-debug)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/architjambhule66-debug/pipecat-supertonic)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`SupertonicTTSService` is a Pipecat-compatible `TTSService` wrapper for the
official [Supertonic](https://github.com/supertone-inc/supertonic) Python SDK.
It runs the Supertonic model locally and outputs `TTSAudioRawFrame` audio. The
package is an independent community integration and is not affiliated with
Supertone or the Supertonic team.

> [card] [Source Repository](https://github.com/architjambhule66-debug/pipecat-supertonic)
>
> Source code, examples, and issues for the Supertonic integration

> [card] [PyPI Package](https://pypi.org/project/pipecat-supertonic/)
>
> The `pipecat-supertonic` package on PyPI

> [card] [Supertonic](https://github.com/supertone-inc/supertonic)
>
> The official Supertonic SDK and model

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-supertonic
```

## Prerequisites

Supertonic runs locally; no account or API key is required. By default the
service downloads and caches the Supertonic model on first use (controlled by
the `auto_download` parameter).

Call `warmup()` during application startup before the service is used in a live
Pipecat pipeline. The service does not lazy-load Supertonic during active TTS
requests and fails fast if used before warmup, which avoids first-request
cold-start delays and keeps TTS frame ordering stable.

## Configuration

**model** `str` (default: supertonic-3)

Supertonic model name.

**voice** `str` (default: M1)

Supertonic voice name. Supported voices: `F1`, `F2`, `F3`, `F4`, `F5`, `M1`,
`M2`, `M3`, `M4`, `M5`.

**language** `Language | str` (default: Language.EN)

Language for synthesis.

**speed** `float` (default: 1.05)

Speech speed multiplier.

**total\_steps** `int` (default: 5)

Number of synthesis steps.

**max\_chunk\_length** `int` (default: None)

Maximum characters per synthesized chunk.

**silence\_duration** `float` (default: 0.3)

Silence inserted between synthesized chunks.

**auto\_download** `bool` (default: True)

Whether to download model assets automatically.

**intra\_op\_num\_threads** `int` (default: None)

ONNX intra-op thread count.

**inter\_op\_num\_threads** `int` (default: None)

ONNX inter-op thread count.

**sample\_rate** `int` (default: None)

Output sample rate for generated audio.

**settings** `SupertonicTTSService.Settings` (default: None)

Runtime-configurable settings. When provided alongside direct parameters,
`settings` values take precedence. See [Settings](#settings) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument
using `SupertonicTTSService.Settings(...)`.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `speed` | `float` | — | Speech speed multiplier. |
| `total_steps` | `int` | — | Number of synthesis steps. |
| `max_chunk_length` | `int` | — | Maximum characters per synthesized chunk. |
| `silence_duration` | `float` | — | Silence inserted between synthesized chunks. |

> [!NOTE]
>
> The `Settings` dataclass extends Pipecat's `TTSSettings`. See the [source
> repository](https://github.com/architjambhule66-debug/pipecat-supertonic) for
> the authoritative, up-to-date list.

## Usage

```python theme={null}
from pipecat.pipeline.pipeline import Pipeline
from pipecat_supertonic import SupertonicTTSService

tts = SupertonicTTSService(
    settings=SupertonicTTSService.Settings(
        voice="M1",
        language="en",
        total_steps=5,
        speed=1.05,
    )
)

# Required before use in a live pipeline. Call during application startup.
await tts.warmup()

pipeline = Pipeline(
    [
        transport.input(),
        stt,
        llm,
        tts,
        transport.output(),
    ]
)
```

## Compatibility

Tested with `pipecat-ai==1.2.0` and `supertonic==1.2.1`. Check the [source
repository](https://github.com/architjambhule66-debug/pipecat-supertonic) for
the latest tested version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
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

# Pinch Translation

> PinchTranslatorService provides real-time speech-to-speech translation in Pipecat pipelines, powered by Pinch.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [pinch-eng](https://github.com/pinch-eng)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/pinch-eng/pipecat-plugins-pinch)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`PinchTranslatorService` provides real-time speech-to-speech translation powered
by [Pinch](https://www.startpinch.com/). It is a drop-in `FrameProcessor` that
sits between your transport's input and output: it receives `InputAudioRawFrame`
from the user and emits `OutputAudioRawFrame` (translated speech) and
`TranscriptionFrame` (transcripts) downstream.

> [card] [Source Repository](https://github.com/pinch-eng/pipecat-plugins-pinch)
>
> Source code, examples, and issues for the Pinch integration

> [card] [PyPI Package](https://pypi.org/project/pipecat-plugins-pinch/)
>
> The `pipecat-plugins-pinch` package on PyPI

> [card] [Pinch](https://www.startpinch.com/)
>
> Learn more about Pinch real-time translation

> [card] [API Keys](https://portal.startpinch.com/dashboard/developers)
>
> Create and manage your Pinch API keys

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-plugins-pinch
```

Requires Python >= 3.10.

## Prerequisites

### Pinch Account Setup

Before using the Pinch translation service, you need:

1. **Pinch Account**: Sign up at [Pinch](https://www.startpinch.com/)
2. **API Key**: Get one from the [developers portal](https://portal.startpinch.com/dashboard/developers)

### Required Environment Variables

* `PINCH_API_KEY`: Your Pinch API key for authentication

## Configuration

**options** `TranslatorOptions` *required*

Language and voice configuration for the translation session. See
[TranslatorOptions](#translatoroptions) below.

**api\_key** `str` (default: None)

Pinch API key. Falls back to the `PINCH_API_KEY` environment variable if not
provided.

### TranslatorOptions

Configuration passed via the `options` constructor argument using
`TranslatorOptions(...)`.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `source_language` | `str` | required | BCP-47 code for the speaker's language (e.g. `"en-US"`). |
| `target_language` | `str` | required | BCP-47 code for the output language (e.g. `"es-ES"`). |
| `voice_type` | `str` | `"clone"` | Voice used for translated output: `"clone"`, `"female"`, or `"male"`. |

> [!NOTE]
>
> For the full list of supported language codes, see [supported
> languages](https://www.startpinch.com/docs/supported-languages).

## Usage

```python theme={null}
from pipecat.pipeline.pipeline import Pipeline
from pipecat.workers.runner import WorkerRunner
from pipecat.pipeline.worker import PipelineWorker
from pipecat.plugins.pinch import PinchTranslatorService, TranslatorOptions

async def main():
    # Replace with your preferred Pipecat transport (Daily, LiveKit, WebSocket, etc.)
    # transport = DailyTransport(...)

    translator = PinchTranslatorService(
        options=TranslatorOptions(
            source_language="en-US",
            target_language="es-ES",
            voice_type="clone",  # preserves the speaker's voice
        ),
        # api_key="pk_..."  # or set PINCH_API_KEY env var
    )

    pipeline = Pipeline([
        transport.input(),
        translator,
        transport.output(),
    ])

    worker = PipelineWorker(pipeline)
```

## Compatibility

Tested with `pipecat-ai >= 0.0.50`. Check the [source
repository](https://github.com/pinch-eng/pipecat-plugins-pinch) for the latest
tested version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
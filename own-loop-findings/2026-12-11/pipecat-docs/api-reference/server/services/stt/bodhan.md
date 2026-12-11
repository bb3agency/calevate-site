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

# Bodhan Speech-to-Text

> BodhanSTTService transcribes speech segments in English and 24 Indian languages with Bodhan's indic-transcribe STT model.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [Shridhar7-8](https://github.com/Shridhar7-8)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/Shridhar7-8/pipecat-bodhan-stt)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`BodhanSTTService` sends each speech segment to [Bodhan AI](https://bodhan.ai)'s
`indic-transcribe` model and pushes the transcript as a `TranscriptionFrame`. It
extends Pipecat's `SegmentedSTTService`: the pipeline's VAD decides where a
segment ends, so a VAD analyzer is required, and one final transcript is pushed
per segment.

> [card] [Source Repository](https://github.com/Shridhar7-8/pipecat-bodhan-stt)
>
> Source code, example, and issues for the Bodhan STT integration

> [card] [Demo](https://drive.google.com/file/d/1gspJWj3AhvBOT8QFH1EOinFysHz9ZjDa/view)
>
> A Hindi conversation with an agent running on Bodhan STT and TTS

> [card] [Bodhan API Docs](https://console.bodhan.ai/api-docs/)
>
> Bodhan documentation for the transcription endpoint and its languages

> [card] [API Keys](https://console.bodhan.ai/dashboard/)
>
> Create and manage your Bodhan API keys

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-bodhan-stt
```

## Prerequisites

1. **Bodhan account**: Sign up at the [Bodhan console](https://console.bodhan.ai)
2. **API key**: Create a key with access to `indic-transcribe`. Bodhan keys are
   scoped to models, so a key for `indic-speak` alone can't transcribe.

### Required Environment Variables

* `BODHAN_STT_API_KEY`: Your Bodhan API key for `indic-transcribe`

## Configuration

```python theme={null}
from pipecat_bodhan_stt import BodhanSTTService
```

**api\_key** `str` *required*

Bodhan API key with access to `indic-transcribe`.

**aiohttp\_session** `aiohttp.ClientSession` (default: None)

Optional session for the HTTP requests. If not provided, the service creates
and closes its own.

**base\_url** `str` (default: [https://api.bodhan.ai/v1](https://api.bodhan.ai/v1))

Bodhan API base URL.

**request\_timeout\_secs** `float` (default: 30.0)

Timeout for each transcription request, in seconds.

**sample\_rate** `int` (default: None)

Input audio sample rate in Hz. If not provided, uses the pipeline's rate.

**ttfs\_p99\_latency** `float | None` (default: 1.0)

P99 time from the end of speech to the final transcript, in seconds. The
default is Pipecat's fallback for services without a published benchmark.

**settings** `BodhanSTTService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

### Settings

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"indic-transcribe"` | Bodhan transcription model. |
| `language` | `Language \| str \| None` | `None` | Language hint. `None` lets Bodhan detect the language, and transcripts then carry no language. Regional variants resolve to the base language (`Language.HI_IN` → `"hi"`). |

Bhili and Bhojpuri have no `Language` member: pass `"bhb"` or `"bho"`. An
unsupported language is logged once, and Bodhan detects the language instead.

## Usage

```python theme={null}
import os

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.transcriptions.language import Language
from pipecat_bodhan_stt import BodhanSTTService

stt = BodhanSTTService(
    api_key=os.getenv("BODHAN_STT_API_KEY"),
    settings=BodhanSTTService.Settings(language=Language.HI),
)

user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
    context,
    user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer()),
)
```

See the [source repository](https://github.com/Shridhar7-8/pipecat-bodhan-stt)
for a complete voice agent.

## Notes

* **No interim transcripts**: Bodhan returns one transcript per request, so a
  transcript arrives after the user stops speaking.
* **Long speech is split**: Bodhan accepts at most 30 seconds of audio per
  request, so a longer segment is sent as 30-second pieces whose transcripts
  are joined in order. A word spoken across a boundary may be transcribed less
  accurately.
* **Errors**: A failed request pushes an `ErrorFrame` carrying a
  `BodhanAPIError` with the HTTP status. A `401` or `403` marks the service
  unusable, and a `429` is reported as a rate limit. The service doesn't retry.

## Compatibility

Tested with Pipecat v1.18.0. Check the
[source repository](https://github.com/Shridhar7-8/pipecat-bodhan-stt) for the
latest tested version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
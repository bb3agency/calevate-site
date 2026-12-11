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

# Bodhan Text-to-Speech

> BodhanHttpTTSService synthesizes speech in English and 22 Indian languages with Bodhan's indic-speak TTS voices and styles.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [Shridhar7-8](https://github.com/Shridhar7-8)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/Shridhar7-8/pipecat-bodhan-tts)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`BodhanHttpTTSService` generates speech with [Bodhan AI](https://bodhan.ai)'s
`indic-speak` model, with named voices and delivery styles. Each sentence is
synthesized as one complete 24 kHz clip and pushed as audio frames.

> [card] [Source Repository](https://github.com/Shridhar7-8/pipecat-bodhan-tts)
>
> Source code, example, voice and style lists, and issues for the Bodhan TTS
> integration

> [card] [Demo](https://drive.google.com/file/d/1gspJWj3AhvBOT8QFH1EOinFysHz9ZjDa/view)
>
> A Hindi conversation with an agent running on Bodhan STT and TTS

> [card] [Bodhan API Docs](https://console.bodhan.ai/api-docs/)
>
> Bodhan documentation for the speech endpoint, its languages and voices

> [card] [API Keys](https://console.bodhan.ai/dashboard/)
>
> Create and manage your Bodhan API keys

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-bodhan-tts
```

## Prerequisites

1. **Bodhan account**: Sign up at the [Bodhan console](https://console.bodhan.ai)
2. **API key**: Create a key with access to `indic-speak`. Bodhan keys are
   scoped to models, so a key for `indic-transcribe` alone can't synthesize.

### Required Environment Variables

* `BODHAN_TTS_API_KEY`: Your Bodhan API key for `indic-speak`

## Configuration

```python theme={null}
from pipecat_bodhan_tts import BodhanHttpTTSService
```

**api\_key** `str` *required*

Bodhan API key with access to `indic-speak`.

**aiohttp\_session** `aiohttp.ClientSession` (default: None)

Optional session for the HTTP requests. If not provided, the service creates
and closes its own.

**base\_url** `str` (default: [https://api.bodhan.ai/v1](https://api.bodhan.ai/v1))

Bodhan API base URL.

**request\_timeout\_secs** `float` (default: 30.0)

Timeout for each synthesis request, in seconds.

**sample\_rate** `int` (default: None)

Output sample rate in Hz. If not provided, uses the pipeline's rate. Bodhan's
24 kHz audio is resampled to it.

**settings** `BodhanHttpTTSService.Settings` (default: None)

Runtime-configurable settings. See [Settings](#settings) below.

### Settings

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"indic-speak"` | Bodhan speech model. |
| `voice` | `str` | `"Kavya"` | Bodhan voice name. Each voice can speak every supported language. |
| `language` | `Language \| str` | `Language.HI` | Language to speak. Regional variants resolve to the base language (`Language.TA_IN` → `"ta"`). Raises `ValueError` at construction when Bodhan doesn't speak the language. |
| `style` | `str \| None` | `None` | Delivery style, such as `"Customer Care"` or `"news"`. `None` speaks in a neutral style. |

A runtime update to an unsupported language is logged, and the current language
is kept. An unknown voice or style logs a warning, and Bodhan rejects the
request with a `500` that the error names.

## Usage

```python theme={null}
import os

from pipecat.transcriptions.language import Language
from pipecat_bodhan_tts import BodhanHttpTTSService

tts = BodhanHttpTTSService(
    api_key=os.getenv("BODHAN_TTS_API_KEY"),
    settings=BodhanHttpTTSService.Settings(
        voice="Kavya",
        language=Language.HI,
        style="Customer Care",
    ),
)
```

See the [source repository](https://github.com/Shridhar7-8/pipecat-bodhan-tts)
for a complete voice agent.

### Switching Voice and Language

Voice, language, and style can change mid-conversation:

```python theme={null}
from pipecat.frames.frames import TTSUpdateSettingsFrame

await worker.queue_frame(
    TTSUpdateSettingsFrame(
        delta=BodhanHttpTTSService.Settings(voice="Anitha", language=Language.TA)
    )
)
```

## Notes

* **No streaming**: Bodhan generates a whole clip before sending any of it, at
  roughly real time, so a two-second sentence takes about two seconds before
  its first audio. Keep Pipecat's default sentence aggregation so the bot
  starts speaking after the first sentence.
* **Rate limits**: Each sentence is one request, and Bodhan limits requests per
  minute. A long reply can use up the limit, so ask the LLM for short replies.
* **Errors**: A failed request pushes an `ErrorFrame` carrying a
  `BodhanAPIError` with the HTTP status. A `401` or `403` marks the service
  unusable, and a `429` is reported as a rate limit. The service doesn't retry.

## Compatibility

Tested with Pipecat v1.18.0. Check the
[source repository](https://github.com/Shridhar7-8/pipecat-bodhan-tts) for the
latest tested version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
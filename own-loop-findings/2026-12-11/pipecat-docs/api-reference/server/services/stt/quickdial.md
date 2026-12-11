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

# Quickdial Speech-to-Text

> QuickdialSTTService extends SegmentedSTTService to transcribe speech with Quickdial's whisper.cpp-powered STT API.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [Quickdial AI](https://github.com/samay-ai)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/samay-ai/pipecat-quickdial)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`QuickdialSTTService` transcribes speech to text using [Quickdial](https://quickdial.ai/)'s
speech-to-text API (powered by whisper.cpp). It extends Pipecat's
`SegmentedSTTService`: an upstream VAD segments speech into utterances, each of
which is transcribed and pushed downstream as a `TranscriptionFrame`.

> [card] [Source Repository](https://github.com/samay-ai/pipecat-quickdial)
>
> Source code, examples, and issues for the Quickdial integration

> [card] [PyPI Package](https://pypi.org/project/pipecat-quickdial/)
>
> The `pipecat-quickdial` package on PyPI

> [card] [Quickdial](https://quickdial.ai/)
>
> Learn more about Quickdial and get an API key

> [card] [Docs](https://quickdial.ai/docs)
>
> Quickdial API reference (REST + WebSocket)

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-quickdial
```

## Prerequisites

1. **Quickdial account** — sign up at [web.quickdial.ai](https://web.quickdial.ai) (100,000 characters free, no card required).
2. **API key** — create one in the dashboard.

### Required environment variables

```bash theme={null}
QUICKDIAL_API_KEY=qtts_live_your_key
```

## Configuration

| Parameter | Type | Default | Description |
| - | - | - | - |
| `api_key` | `str` | `QUICKDIAL_API_KEY` env var | Your Quickdial API key. |
| `language` | `str` | `"en"` | Transcription language. |
| `base_url` | `str` | `https://api.quickdial.ai` | API base URL. |
| `sample_rate` | `int` | pipeline default | Input sample rate (Hz). |
| `params` | `dict` | `None` | Optional model knobs passed through to the API. |

## Usage

```python theme={null}
import os

from pipecat_quickdial import QuickdialSTTService

stt = QuickdialSTTService(
    api_key=os.getenv("QUICKDIAL_API_KEY"),
    language="en",
)

# ...add `stt` to your Pipecat Pipeline([...]) (with a VAD upstream)
```

## Additional resources

* [pipecat-quickdial on GitHub](https://github.com/samay-ai/pipecat-quickdial) — source, example, and issues
* [Quickdial API docs](https://quickdial.ai/docs)


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
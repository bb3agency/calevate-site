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

# Ojin Video Avatar

> OjinVideoService generates real-time lip-synced Ojin video avatars from your Pipecat agent's TTS audio.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [ojinai](https://github.com/ojinai)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/ojinai/pipecat-ojin)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`OjinVideoService` turns the TTS audio in your pipeline into a lip-synced video
avatar using [Ojin](https://ojin.ai). It is maintained by Ojin, the company that
provides the service. By default it pushes synchronized audio and video frames to
your transport. With `OjinVideoSettings.webrtc` set, Ojin joins your LiveKit or
Daily room as the `ojin-avatar` participant and publishes the avatar there, so the
service pushes no media frames.

> [card] [Source Repository](https://github.com/ojinai/pipecat-ojin)
>
> Source code, examples, and issues for the Ojin integration

> [card] [PyPI Package](https://pypi.org/project/pipecat-ojin/)
>
> The `pipecat-ojin` package on PyPI

> [card] [Ojin Docs](https://docs.ojin.ai)
>
> Python SDK, direct WebRTC and troubleshooting guides

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-ojin
```

## Prerequisites

1. **Ojin account**: get an API key and a Face model config ID from [ojin.ai](https://ojin.ai).
2. API keys for the STT, LLM and TTS services in your pipeline.
3. For direct WebRTC: a LiveKit or Daily room that Ojin can reach, and a token for the avatar.

### Required Environment Variables

* `OJIN_API_KEY`: your Ojin API key
* `OJIN_CONFIG_ID`: the Face model (avatar) configuration to drive

## Configuration

**settings** `OjinVideoSettings` *required*

Connection identity and options: `api_key`, `config_id`, `ws_url`,
`buffer_preinit_tts_audio`, `stv_config`, and `webrtc` (optional direct WebRTC
settings).

**session\_trace** `ojin.stv.OjinSessionTrace` (default: None)

Optional per-call trace, dumped when the session closes.

> [!NOTE]
>
> See the [source repository](https://github.com/ojinai/pipecat-ojin) for the
> authoritative parameter list. Set your transport's `video_out_width` and
> `video_out_height` to your Face model's frame size when using the WebSocket
> path.

## Usage

```python theme={null}
import os

from pipecat.pipeline.pipeline import Pipeline
from pipecat_ojin import OjinVideoService, OjinVideoSettings

avatar = OjinVideoService(
    OjinVideoSettings(
        api_key=os.environ["OJIN_API_KEY"],
        config_id=os.environ["OJIN_CONFIG_ID"],
    )
)

pipeline = Pipeline([
    transport.input(),
    stt,
    context_aggregator.user(),
    llm,
    tts,
    avatar,  # Ojin video avatar, after TTS
    transport.output(),
    context_aggregator.assistant(),
])
```

See the [foundational example](https://github.com/ojinai/pipecat-ojin/blob/main/examples/foundational/ojin_livekit_avatar.py)
for a complete LiveKit pipeline.

## Compatibility

Tested with Pipecat v1.3.0 and v1.16.0 (Python 3.11+).
Check the [source repository](https://github.com/ojinai/pipecat-ojin) for the latest
tested version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
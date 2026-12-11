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

# Deepdub Text-to-Speech

> DeepdubTTSService streams LLM tokens to Deepdub's emotional TTS and audio back over one WebSocket, canceling interrupted replies in place.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [deepdub-ai](https://github.com/deepdub-ai)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/deepdub-ai/pipecat)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`DeepdubTTSService` generates speech with [Deepdub](https://deepdub.ai/)'s emotional
TTS. It extends Pipecat's `WebsocketTTSService`: LLM tokens stream to Deepdub as they
arrive, and audio streams back over the same connection as `TTSAudioRawFrame`s.

An interruption cancels the reply on the open connection instead of reconnecting, and
audio from the canceled reply is dropped. A reply that starts while another is still
speaking, such as a `TTSSpeakFrame`, waits for it to finish. Voice, locale and model
changes apply to the open connection from the next text.

The same package provides [Deepdub speech-to-text](https://docs.pipecat.ai/api-reference/server/services/stt/deepdub.md).

> [card] [Source Repository](https://github.com/deepdub-ai/pipecat)
>
> Source code, README, changelog and issues

> [card] [Example](https://github.com/deepdub-ai/pipecat/blob/main/examples/foundational/deepdub-voice-agent.py)
>
> A voice agent that listens and speaks with Deepdub

> [card] [Deepdub API Docs](https://docs.deepdub.ai)
>
> Streaming protocol, voices, locales and limits

> [card] [PyPI Package](https://pypi.org/project/pipecat-deepdub/)
>
> The `pipecat-deepdub` package on PyPI

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-deepdub
```

## Prerequisites

### Deepdub Account Setup

Before using the Deepdub TTS service, you need:

1. **Deepdub Account**: Sign up at [Deepdub](https://deepdub.ai/)
2. **API Key**: Obtain your API key from your Deepdub account

### Required Environment Variables

* `DEEPDUB_API_KEY`: Your Deepdub API key

## Configuration

**api\_key** `str` *required*

Deepdub API key.

**url** `str` (default: wss\://wss.deepdub.ai/ws)

Streaming endpoint. Use `wss://wss.eu.deepdub.ai/ws` to process data in the
EU.

**sample\_rate** `int` (default: None)

Output sample rate in Hz. If `None`, uses the pipeline's output rate. Deepdub
streams 8000, 16000, 22050, 24000, 32000, 36000, 44100 or 48000 Hz; other
rates are resampled from the next one up.

**enable\_logging** `bool` (default: None)

Set to `False` to keep this session's text out of Deepdub's server-side logs.
`None` leaves Deepdub's default (on).

**turn\_timeout** `float` (default: 10.0)

Seconds to wait for audio after a reply is complete before reporting an error.

**settings** `DeepdubTTSService.Settings` (default: None)

Runtime-updatable settings. See [Settings](#settings) below.

### Settings

Runtime-configurable settings passed via the `settings` constructor argument using
`DeepdubTTSService.Settings(...)`. They can be updated mid-conversation with
`TTSUpdateSettingsFrame`, without reconnecting.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `model` | `str` | `"dd-etts-4.0"` | Deepdub TTS model. |
| `voice` | `str` | `"b2abb241-ac92-48bf-a890-fec03f43e209"` | Voice prompt ID. |
| `language` | `str` | `"en-US"` | Locale to speak, such as `"he-IL"`. A Pipecat `Language` works too. |
| `target_gender` | `str \| None` | `None` | `"male"` or `"female"`, for language-specific handling such as Hebrew diacritics. |
| `accept_emojis` | `bool \| None` | `None` | Whether flag and emotion emojis switch locale or emotion instead of being spoken. |

## Usage

```python theme={null}
import os

from pipecat_deepdub import DeepdubTTSService

tts = DeepdubTTSService(
    api_key=os.getenv("DEEPDUB_API_KEY"),
    settings=DeepdubTTSService.Settings(
        voice="b2abb241-ac92-48bf-a890-fec03f43e209",
        language="en-US",
    ),
)
```

### Switching Language Mid-Conversation

```python theme={null}
from pipecat.frames.frames import TTSUpdateSettingsFrame

await worker.queue_frame(
    TTSUpdateSettingsFrame(delta=DeepdubTTSService.Settings(language="he-IL"))
)
```

## Notes

* **Audio format**: Deepdub streams 16-bit mono PCM.
* **Migrating from `pipecat-deepdub-tts`**: Install `pipecat-deepdub` and import from
  `pipecat_deepdub`. `voice_id`, `model` and `params` became `settings`. The
  `temperature`, `variance`, `tempo`, `prompt_boost` and accent options are gone,
  because Deepdub's streaming endpoint ignores them.

## Compatibility

Tested with Pipecat 1.17.0. See the [source
repository](https://github.com/deepdub-ai/pipecat) for the latest tested version and
changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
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

# Talksign Sign Language Avatar

> TalksignVideoService signs your bot's replies in ASL with a Talksign Echo 2.0 sign language avatar, from TTS text, with interruptions.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [talksign](https://github.com/talksign)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/talksign/pipecat-talksign)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`TalksignVideoService` adds a sign language avatar to your bot. It reads the text
the bot speaks (`TTSTextFrame`), sends it to Talksign's Echo 2.0 model sentence by
sentence, and pushes the avatar's signing video downstream as
`OutputImageRawFrame` at 30 FPS. Between answers the avatar plays an idle loop.

Unlike lip-sync avatars it works from the bot's **text**, not its audio, because
signing has its own grammar and timing. Audio and all other frames pass through
unchanged, so Deaf and hearing users can follow the same bot.

An `InterruptionFrame` stops signing at once and returns the avatar to idle.

> [card] [Source Repository](https://github.com/talksign/pipecat-talksign)
>
> Source code, examples, and issues for the Talksign integration

> [card] [PyPI Package](https://pypi.org/project/pipecat-talksign/)
>
> The `pipecat-talksign` package on PyPI

> [card] [Talksign Documentation](https://developer.talksign.co/docs)
>
> Talksign API and SDK documentation

> [card] [Talksign Developer Console](https://developer.talksign.co)
>
> Create an API key and manage credits

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-talksign
```

Install any Pipecat extras required by your chosen transport and AI services
separately.

## Prerequisites

### Talksign Account Setup

Before using the Talksign video service, you need a **Talksign API key** from the
[Developer Console](https://developer.talksign.co).

You'll also need API keys for the Pipecat services used in your pipeline.

### Required Environment Variables

* `TALKSIGN_API_KEY`: Your Talksign API key

## Configuration

Constructor parameters for `TalksignVideoService`:

**api\_key** `str` (default: None)

Talksign API key. Defaults to the `TALKSIGN_API_KEY` environment variable.

**avatar** `str` (default: arthur)

Avatar ID. Custom Talksign avatars use their own ID.

**language** `str` (default: asl)

Sign language.

**width** `int` (default: 1280)

Output video width in pixels.

**height** `int` (default: 720)

Output video height in pixels.

**fps** `float` (default: 30.0)

Output frame rate.

**text\_source** `str` (default: tts)

`"tts"` signs the text the bot actually speaks (`TTSTextFrame`). `"llm"` signs
`LLMTextFrame` for lower latency; place the service after the LLM.

> [!NOTE]
>
> For the latest examples and configuration options, see the [source
> repository](https://github.com/talksign/pipecat-talksign).

## Usage

### Basic Setup

```python theme={null}
from pipecat_talksign import TalksignVideoService
from pipecat.pipeline.pipeline import Pipeline

signer = TalksignVideoService(avatar="arthur", language="asl", width=1280, height=720)

pipeline = Pipeline([
    transport.input(),
    stt,
    context_aggregator.user(),
    llm,
    tts,
    signer,  # after TTS: signs what the bot says
    transport.output(),
    context_aggregator.assistant(),
])
```

Enable video on the output transport with the same size:
`video_out_enabled=True`, `video_out_is_live=True`, `video_out_width=1280`,
`video_out_height=720`.

See the
[example](https://github.com/talksign/pipecat-talksign/blob/main/examples/signing_bot.py)
in the source repository for a complete voice bot with a signing avatar.

## Compatibility

Tested with Pipecat v1.17.0 (Python 3.10+). Check the [source
repository](https://github.com/talksign/pipecat-talksign) for the latest
compatibility notes and examples.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
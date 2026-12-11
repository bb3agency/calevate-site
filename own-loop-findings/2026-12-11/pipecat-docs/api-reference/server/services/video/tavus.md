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

# Tavus Video Avatar

> TavusVideoService generates Tavus AI avatar video that speaks your Pipecat agent's TTS output in real time.

## Overview

`TavusVideoService` integrates with Tavus to generate AI-powered video avatars that speak your text-to-speech output in real-time. The service takes audio input and produces synchronized video of a realistic avatar speaking, enabling engaging conversational AI experiences with visual presence.

> [card] [Tavus Video API Reference](https://reference-server.pipecat.ai/en/latest/api/pipecat.services.tavus.video.html)
>
> Pipecat's API methods for Tavus video integration

> [card] [Example Implementation](https://github.com/pipecat-ai/pipecat/blob/main/examples/video-avatar/video-avatar-tavus-video-service.py)
>
> Complete example with avatar video generation

> [card] [Tavus Documentation](https://docs.tavus.io/sections/replica/overview)
>
> Official Tavus replica and avatar documentation

> [card] [Tavus Platform](https://platform.tavus.io/auth/sign-up?plan=free)
>
> Create avatars and manage API keys

## Installation

To use Tavus services, install the required dependency:

```bash theme={null}
uv add "pipecat-ai[tavus]"
```

## Prerequisites

### Tavus Account Setup

Before using Tavus video services, you need:

1. **Tavus Account**: Sign up at [Tavus Platform](https://platform.tavus.io/auth/sign-up?plan=free)
2. **API Key**: Generate an API key from your account dashboard
3. **Replica Creation**: Create and train voice replicas for your avatars
4. **Avatar Selection**: Choose or create avatar models for video generation

### Required Environment Variables

* `TAVUS_API_KEY`: Your Tavus API key for authentication
* `TAVUS_REPLICA_ID`: ID of your trained voice replica

## Configuration

**api\_key** `str` *required*

Tavus API key for authentication.

**replica\_id** `str` *required*

ID of the Tavus voice replica to use for speech synthesis.

**persona\_id** `str` (default: pipecat0)

ID of the Tavus persona. Defaults to `"pipecat0"`, which signals Tavus to use
the TTS voice of the Pipecat bot instead of a Tavus persona voice, and to
expect audio over the `conversation.echo` app message API.

**session** `aiohttp.ClientSession` *required*

Async HTTP session used for communication with Tavus.

**initial\_receive\_bitrate** `int | None` (default: None)

Expected download bandwidth from the Tavus room, in bits per second. The SFU
starts its estimate of what it can send the bot from this value, so the
replica's video reaches full quality sooner. `None` keeps Daily's default of 1
Mbps.

**settings** `TavusVideoService.Settings` (default: None)

Runtime-configurable settings. Tavus has no model-level settings, so this is
primarily used for the `extra` dict. See [Service
Settings](https://docs.pipecat.ai/pipecat/fundamentals/service-settings.md) for details.

## Usage

### Basic Setup

```python theme={null}
import os

import aiohttp
from pipecat.services.tavus.video import TavusVideoService

async with aiohttp.ClientSession() as session:
    tavus = TavusVideoService(
        api_key=os.getenv("TAVUS_API_KEY"),
        replica_id=os.getenv("TAVUS_REPLICA_ID"),
        session=session,
    )
```

### With Custom Persona

```python theme={null}
tavus = TavusVideoService(
    api_key=os.getenv("TAVUS_API_KEY"),
    replica_id=os.getenv("TAVUS_REPLICA_ID"),
    persona_id="my-custom-persona",
    session=session,
)
```

## Notes

* **Dual room architecture**: When used with DailyTransport, Tavus creates two virtual rooms -- a Tavus room (containing the avatar and the Pipecat bot) and a user room (containing the Pipecat bot and the user).
* **Interruption handling**: The service handles interruptions by resetting the audio send task and sending an interrupt message to the Tavus client.
* **Metrics support**: The service supports TTFB metrics tracking using `TTSStartedFrame` and `BotStartedSpeakingFrame` signals.
* **Facial emotion**: With `PipelineParams(enable_expressive_conversation=True)`, the service sets the replica's facial emotion from each `TTSTextFrame.delivery`, as the frame's words are heard, and sends `conversation.set_emotion` when the emotion changes. Each delivery in `TAVUS_DELIVERY_EMOTIONS` maps to a `TavusEmotion` (for example `warm` to `happiness` and `angry` to `anger`); any other delivery shows `neutral`. A delivery in the expression policy with no matching emotion is logged as a warning at startup.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
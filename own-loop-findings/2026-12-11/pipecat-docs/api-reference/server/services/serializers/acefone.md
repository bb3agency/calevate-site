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

# Acefone Frame Serializer

> AcefoneFrameSerializer converts between Pipecat frames and Acefone's telephony WebSocket protocol for hosted voice agents.

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [monster-anshu](https://github.com/monster-anshu)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/monster-anshu/pipecat-acefone)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`AcefoneFrameSerializer` converts between Pipecat frames and the
[Acefone](https://acefone.com?utm_source=pipecat-docs\&utm_medium=referral\&utm_campaign=acefone-frame-serializer)
bi-directional audio streaming protocol, enabling
real-time voice agents over a websocket. It is designed to be wired into a
`FastAPIWebsocketTransport` so you can host a Pipecat agent on the Acefone
telephony stack and reach it over an Indian phone number.

It supports both `ULAW` (8kHz G.711 μ-law, the default) and `PCM` (16-bit linear
PCM) wire formats, DTMF keypad input, interruptions, and optional automatic call
termination over the same websocket.

> [card] [Source Repository](https://github.com/monster-anshu/pipecat-acefone)
>
> Source code, examples, and issues for the Acefone integration

> [card] [PyPI Package](https://pypi.org/project/pipecat-acefone/)
>
> The `pipecat-acefone` package on PyPI

> [card] [Acefone](https://acefone.com?utm_source=pipecat-docs\&utm_medium=referral\&utm_campaign=acefone-frame-serializer)
>
> Learn about Acefone telephony and get a phone number

> [card] [Protocol Docs](https://docs.acefone.in/docs/bi-directional-audio-streaming-integration-document?utm_source=pipecat-docs\&utm_medium=referral\&utm_campaign=acefone-frame-serializer)
>
> Acefone bi-directional audio streaming message formats

## Installation

This is a community-maintained package distributed separately from `pipecat-ai`:

```bash theme={null}
uv add pipecat-acefone
```

## Prerequisites

To host an agent on the Acefone telephony stack you need:

1. **An Acefone phone number**: with bi-directional audio streaming enabled and
   pointed at your bot's websocket endpoint.
2. **A public websocket endpoint**: expose your bot's websocket so Acefone can
   connect to it (for example, by tunneling with `ngrok` during development).

The serializer itself does not require any API keys — automatic hang-up is
performed over the same websocket via an `end` event. The message formats are
documented in the
[Acefone bi-directional audio streaming](https://docs.acefone.in/docs/bi-directional-audio-streaming-integration-document?utm_source=pipecat-docs\&utm_medium=referral\&utm_campaign=acefone-frame-serializer)
docs.

## Configuration

`AcefoneFrameSerializer` takes a single, optional `params` argument:

**params** `AcefoneFrameSerializer.InputParams` (default: InputParams())

Serializer input parameters, including the stream/call identifiers. See
[InputParams](#inputparams) below.

### InputParams

Passed via the `params` constructor argument using
`AcefoneFrameSerializer.InputParams(...)`.

| Parameter | Type | Default | Description |
| - | - | - | - |
| `media_format` | `AcefoneMediaFormat` | `ULAW` | Wire audio format. `ULAW` = 8kHz G.711 μ-law; `PCM` = 16-bit linear PCM (`slin16`). |
| `acefone_sample_rate` | `int` | `8000` | Sample rate of the Acefone media stream (Hz). |
| `sample_rate` | `int` | `0` | Pipeline input sample rate override. When `0`, the rate comes from the pipeline configuration during setup. |
| `stream_sid` | `str` | `None` | The Media Stream SID for the call. Typically parsed from the initial `start` message; captured automatically from it if unset. |
| `call_sid` | `str` | `None` | The associated Call SID. Required when `auto_hang_up` is enabled. |
| `auto_hang_up` | `bool` | `False` | Terminate the call via a websocket `end` event on the first `EndFrame`/`CancelFrame`. |

> [!NOTE]
>
> See the [source repository](https://github.com/monster-anshu/pipecat-acefone)
> for the authoritative, up-to-date list of parameters and message formats.

## Usage

Wire the serializer into a `FastAPIWebsocketTransport`. The `stream_sid` (and
`call_sid`, if you enable auto hang-up) is read from the initial websocket `start`
message Acefone sends when a call connects.

```python theme={null}
from pipecat_acefone import AcefoneFrameSerializer, AcefoneMediaFormat
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketTransport,
    FastAPIWebsocketParams,
)

serializer = AcefoneFrameSerializer(
    AcefoneFrameSerializer.InputParams(
        stream_sid=stream_id,
        call_sid=call_id,
        auto_hang_up=True,
        media_format=AcefoneMediaFormat.ULAW,
    )
)

transport = FastAPIWebsocketTransport(
    websocket=websocket_client,
    params=FastAPIWebsocketParams(
        audio_in_enabled=True,
        audio_out_enabled=True,
        add_wav_header=False,
        serializer=serializer,
    ),
)
```

See the [source repository](https://github.com/monster-anshu/pipecat-acefone) for a
complete `bot.py` example, including parsing `stream_sid` from the initial
websocket messages and running the bot behind an `ngrok` tunnel.

## Compatibility

Tested with Pipecat v1.5.0 and Python 3.11 to 3.14. Check the [source
repository](https://github.com/monster-anshu/pipecat-acefone) for the latest tested
version and changelog.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
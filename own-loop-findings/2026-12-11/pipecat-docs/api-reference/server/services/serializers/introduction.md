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

# Frame Serializer Overview

> How Pipecat FrameSerializers convert between internal frames and provider wire formats, and how to write a custom serializer.

## Overview

Frame serializers are components that convert between Pipecat's internal frame format and external protocols or formats. They're essential when integrating with third-party services or APIs that have their own message formats.

## Core Responsibilities

Serializers handle:

1. **Serialization**: Converting Pipecat frames to external formats or protocols
2. **Deserialization**: Converting external messages to Pipecat frames
3. **Protocol-specific behaviors**: Managing unique aspects of each integration

## Available Serializers

Pipecat includes serializers for popular voice and communications platforms:

> [card] [Exotel Serializer](https://docs.pipecat.ai/api-reference/server/services/serializers/exotel.md)
>
> For integrating with Exotel WebSocket media streaming

> [card] [Plivo Serializer](https://docs.pipecat.ai/api-reference/server/services/serializers/plivo.md)
>
> For integrating with Plivo WebSocket media streaming

> [card] [Telnyx Serializer](https://docs.pipecat.ai/api-reference/server/services/serializers/telnyx.md)
>
> For integrating with Telnyx WebSocket media streaming

> [card] [Twilio Serializer](https://docs.pipecat.ai/api-reference/server/services/serializers/twilio.md)
>
> For integrating with Twilio Media Streams WebSocket protocol

> [card] [Vonage Serializer](https://docs.pipecat.ai/api-reference/server/services/serializers/vonage.md)
>
> For integrating with Vonage Video API Audio Connector WebSocket protocol

## Custom Serializers

You can create custom serializers by implementing the `FrameSerializer` base class:

```python theme={null}
from pipecat.serializers.base_serializer import FrameSerializer
from pipecat.frames.frames import Frame
from pipecat.processors.frame_processor import FrameProcessorSetup

class MyCustomSerializer(FrameSerializer):
    async def setup(self, setup: FrameProcessorSetup):
        # Read pipeline configuration, e.g. setup.audio_out_sample_rate
        pass

    async def serialize(self, frame: Frame) -> str | bytes | None:
        # Convert Pipecat frame to external format
        pass

    async def deserialize(self, data: str | bytes) -> Frame | None:
        # Convert external data to Pipecat frame
        pass
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
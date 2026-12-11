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

# Building With OpenAI Audio Models and APIs

> Build voice agents with OpenAI audio models in Pipecat: STT, TTS, and the Realtime API, and when to use each.

This guide provides an overview of the audio capabilities OpenAI offers via their APIs. We'll also link to Pipecat sample code.

## Two Ways To Build Voice-to-voice

You can build voice-to-voice applications in two ways:

1. The cascaded models approach, using separate models for transcription, the LLM, and voice generation.

![OpenAI Cascaded Pipeline](https://mintcdn.com/daily/2bYrACcmgvvzC075/images/openai-cascade.jpg?fit=max\&auto=format\&n=2bYrACcmgvvzC075\&q=85\&s=e2e389318021ff76c15da1734c28d49d)

A cascaded pipeline looks like this, in Pipecat code. Here's a [single-file example that uses a cascaded pipeline](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-openai.py). (See below for an overview of Pipecat core concepts.)

```python theme={null}
from pipecat.pipeline.pipeline import Pipeline

pipeline = Pipeline(
    [
        transport.input(),
        speech_to_text,
        context_aggregator.user(),
        llm,
        text_to_speech,
        context_aggregator.assistant(),
        transport.output(),
    ]
)
```

2. Using a single, speech-to-speech model. This is conceptually much simpler. Though note that most applications also need to implement things like function calling, retrieval-augmented search, context management, and integration with existing systems. So the core pipeline is only part of an app's complexity.

![OpenAI S2S Pipeline](https://mintcdn.com/daily/2bYrACcmgvvzC075/images/openai-s2s.jpg?fit=max\&auto=format\&n=2bYrACcmgvvzC075\&q=85\&s=a28ba89b79e0fafb91775bf572e3eac5)

Here's a speech-to-speech pipeline in Pipecat code. And here's a [single-file example that uses the OpenAI Realtime API](https://github.com/pipecat-ai/pipecat/blob/main/examples/realtime/realtime-openai.py).

```python theme={null}
pipeline = Pipeline(
    [
        transport.input(),
        context_aggregator.user(),
        speech_to_speech_llm,
        context_aggregator.assistant(),
        transport.output(),
    ]
)
```

Which approach should you choose?

* The cascaded models approach is preferable if you are implementing a complex workflow and need the best possible instruction following performance and function calling reliability. The `gpt-4o` model operating in text-to-text mode has the strongest instruction following and function calling performance.
* The speech-to-speech approach offers better audio understanding and human-like voice output. If your application is primarily free-form, open-ended conversation, these attributes might be more important than instruction following and function calling performance. Note also that `gpt-4o-audio-preview` and the OpenAI Realtime API are currently beta products.

## OpenAI Audio Models and APIs

### Transcription API

* Models: `gpt-realtime-whisper` (default for streaming), `gpt-4o-transcribe`, `gpt-4o-mini-transcribe`
* Pipecat services: `OpenAISTTService`, `OpenAIRealtimeSTTService` ([reference docs](https://docs.pipecat.ai/api-reference/server/services/stt/openai.md))
* OpenAI endpoint: `/v1/audio/transcriptions` ([docs](https://platform.openai.com/docs/api-reference/audio/createTranscription))

### Chat Completions API

* Models: `gpt-4o`, `gpt-4o-mini`, `gpt-4o-audio-preview`
* Pipecat service: `OpenAILLMService` ([reference docs](https://docs.pipecat.ai/api-reference/server/services/llm/openai.md))
* OpenAI endpoint: `/v1/chat/completions` ([docs](https://platform.openai.com/docs/api-reference/chat))

### Realtime API

* Models: `gpt-realtime-2`, `gpt-realtime-1.5`, `gpt-realtime`
* Pipecat service: `OpenAIRealtimeLLMService` ([reference docs](https://docs.pipecat.ai/api-reference/server/services/s2s/openai.md))
* OpenAI docs ([overview](https://platform.openai.com/docs/guides/realtime))

### Live API

* Model: `gpt-live-1`
* Pipecat service: `OpenAILiveLLMService` ([reference docs](https://docs.pipecat.ai/api-reference/server/services/s2s/openai-live.md))
* OpenAI docs ([overview](https://developers.openai.com/api/docs/guides/live))
* Full-duplex speech-to-speech with delegation to backend models for tools and reasoning

### Speech API

* Models: `gpt-4o-mini-tts`
* Pipecat service: `OpenAITTSService`, deprecated ([reference docs](https://docs.pipecat.ai/api-reference/server/services/tts/openai.md)). Use `OpenAIRealtimeTTSService` instead.
* OpenAI endpoint: `/v1/audio/speech` ([docs](https://platform.openai.com/docs/api-reference/audio/createSpeech))

## Sample code and starter kits

*If you have a code example or starter kit you would like this doc to link to, please let us know. We can add examples that help people get started with the OpenAI audio models and APIs.*

### Single-file examples

> [card] [OpenAI STT → LLM → TTS](https://github.com/pipecat-ai/pipecat/blob/main/examples/voice/voice-openai.py)
>
> A complete implementation demonstrating the cascaded approach with OpenAI services

> [card] [OpenAI Realtime API](https://github.com/pipecat-ai/pipecat/blob/main/examples/realtime/realtime-openai.py)
>
> A speech-to-speech implementation using OpenAI's Realtime API

> [card] [OpenAI Live API (Responses Delegation)](https://github.com/pipecat-ai/pipecat/blob/main/examples/realtime/realtime-openai-live-responses-delegation.py)
>
> OpenAI Live with OpenAI-hosted backend for tools and reasoning

> [card] [OpenAI Live API (Client Delegation)](https://github.com/pipecat-ai/pipecat/blob/main/examples/realtime/realtime-openai-live-client-delegation.py)
>
> OpenAI Live delegating to a Pipecat backend worker running any LLM

### OpenAI + Twilio + Pipecat Cloud

[This starter kit](https://github.com/daily-co/pcc-openai-twilio/) is a complete telephone voice agent that can talk about the NCAA March Madness basketball tournaments and look up realtime game information using function calls.

![OpenAI Twilio](https://mintcdn.com/daily/2bYrACcmgvvzC075/images/openai-twilio.png?fit=max\&auto=format\&n=2bYrACcmgvvzC075\&q=85\&s=fcde44430a2b87c8467af8de0871fb24)

The starter kit includes two bot configurations: cascaded model and speech-to-speech. The code can be packaged for deployment to Pipecat Cloud, a commercial platform for Pipecat agent hosting.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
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

# ThunderPhone

> Speech-to-speech service that runs a ThunderPhone voice agent (speech recognition, LLM, voice, turn-taking, 62 languages and tools) inside a Pipecat pipeline

> [!NOTE]
>
> **Community-maintained integration.** This service is built and
> maintained by
> [ThunderPhone](https://github.com/autophonix)
> . Pipecat does not test or officially support it. Please report issues and
> request changes on the
> [source repository](https://github.com/autophonix/pipecat-thunderphone)
> . Learn more about
> [community integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
> .

## Overview

`ThunderPhoneRealtimeLLMService` connects a Pipecat pipeline to
[ThunderPhone](https://thunderphone.com), a platform for AI phone agents. It
is a speech-to-speech service: Pipecat sends caller audio, ThunderPhone
returns the agent's voice, transcripts and function calls. Speech
recognition, the language model, the voice, turn-taking, 62 languages and
built-in tools all run on ThunderPhone; the pipeline supplies the transport
(Daily, LiveKit, Twilio, WebRTC, a local microphone).

Two ways to use it:

* **Saved agent** — pass `agent_id`. The agent's prompt, voice, engine,
  languages, tools, greeting and silence handling are configured on
  ThunderPhone, in its dashboard or by Zeus, ThunderPhone's agent that builds,
  tests and tunes voice agents.
* **Inline** — instructions and tools come from the Pipecat context, as with
  the OpenAI Realtime service. `product` picks the engine (`bolt`; the
  older `spark` and `storm` are still accepted) and `voice` the ThunderPhone
  voice. Function calls run in your Pipecat handlers.

The integration supports server-side turn detection, interruption handling,
user transcriptions, function calling (inline sessions), and ThunderPhone's
`call.*` platform events (hang-up, transfer, keypad).

## Installation

Install the community-maintained package from PyPI:

```bash theme={null}
uv add pipecat-thunderphone
```

## Prerequisites

* A ThunderPhone account and a secret API key (`sk_live_...`) from the
  dashboard under **Developer → API keys**.
* Optionally a saved agent id, if you want the agent configured on
  ThunderPhone rather than in your pipeline.

Pricing is cost-plus and pay as you go, from about 2¢ a minute; there is no
subscription.

## Configuration

Set your ThunderPhone API key in the server environment:

```bash theme={null}
export THUNDERPHONE_API_KEY=sk_live_...
```

Create the service and add it to your pipeline in place of separate STT, LLM
and TTS services:

```python theme={null}
from pipecat_thunderphone import ThunderPhoneRealtimeLLMService

# Run a saved ThunderPhone agent
llm = ThunderPhoneRealtimeLLMService(agent_id=12)

# ...or configure the session inline
llm = ThunderPhoneRealtimeLLMService(product="bolt", voice="olivia", language="es")
```

### Common parameters

**api\_key** `str`

ThunderPhone secret key (`sk_live_...`). Defaults to the
`THUNDERPHONE_API_KEY` environment variable.

**agent\_id** `int | str`

Id of a saved ThunderPhone agent. Mutually exclusive with `product` and
`voice`.

**product** `str`

Engine for inline sessions: `"bolt"` (the older `"spark"` and `"storm"` are
still accepted).

**voice** `str`

ThunderPhone voice name for inline sessions.

**language** `str`

Primary language hint for inline sessions, for example `"es"`.

**live\_transcripts** `bool` (default: False)

Stream caller transcript fragments while the caller is still speaking (billed
extra). Off by default: one transcript per turn.

**greet\_on\_connect** `bool`

Request a first response as soon as the session is ready. Defaults to `True`
for inline sessions and `False` for saved agents, which greet on their own.

**end\_task\_on\_call\_ended** `bool` (default: True)

Push an `EndWorkerFrame` upstream when ThunderPhone ends the call, so the
pipeline finishes cleanly.

Function tools for inline sessions are declared on the `LLMContext` and
registered with `llm.register_function(...)`, exactly as for the OpenAI
Realtime service.

### Minimal pipeline

The following example assumes `transport` is an existing Pipecat audio
transport:

```python theme={null}
from pipecat.pipeline.pipeline import Pipeline
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
)

context = LLMContext(
    messages=[{"role": "system", "content": "You are Acme Dental's receptionist."}]
)
aggregators = LLMContextAggregatorPair(context)

pipeline = Pipeline(
    [
        transport.input(),
        aggregators.user(),
        llm,
        aggregators.assistant(),
        transport.output(),
    ]
)
```

### Events

ThunderPhone adds platform events on top of the realtime protocol. The
service delivers them to handlers, and `llm.call_id` identifies the call for
fetching the recording, transcript and grade afterwards:

```python theme={null}
@llm.event_handler("on_call_ended")
async def on_call_ended(service, event):
    print("call ended:", event["reason"], "call id:", service.call_id)
```

## Compatibility

The package requires `pipecat-ai>=1.8,<2` and is tested with Pipecat v1.8.1
through v1.13.0 on Python 3.11 to 3.13. Turn detection is server-side and always on;
Pipecat-driven turns (`turn_detection=False`) are not supported. Audio is
16-bit mono PCM at 24 kHz in both directions.

## Resources

> [card] [Integration guide](https://github.com/autophonix/pipecat-thunderphone#readme)
>
> Setup instructions, the example bot, configuration options and limits

> [card] [PyPI package](https://pypi.org/project/pipecat-thunderphone/)
>
> Package releases and installation metadata

> [card] [ThunderPhone documentation](https://thunderphone.com/docs/guides/use-with-pipecat)
>
> Using ThunderPhone from Pipecat, and the Realtime WebSocket API reference

> [card] [ThunderPhone API keys](https://thunderphone.com/docs/guides/api-keys)
>
> Create a secret API key


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
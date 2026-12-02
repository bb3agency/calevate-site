> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Multilingual agent quickstart

> Build a two-language voice agent via the API — start from a single-language agent, add a second language, and confirm the switch works.

This guide builds a working **English + Hindi** agent over the API in a few steps. Prefer clicking through a UI instead? Use the [dashboard guide](https://www.bolna.ai/docs/customizations/multilingual-languages-support) — it covers the exact same setup without any code.

> [!NOTE]
>
> Don't have a key yet? Follow [Generate an API key](https://www.bolna.ai/docs/api-reference/introduction.md) first. Telephone calls consume wallet credits, so keep a test number handy.

## Prerequisites

* A Bolna API key (`export BOLNA_API_KEY="bn-xxxx"`)
* A recipient phone number in [E.164](https://en.wikipedia.org/wiki/E.164) format, e.g. `+919876543210`
* A voice and transcription provider for each language — this guide uses ElevenLabs (English) and Sarvam (Hindi); see [supported providers](https://www.bolna.ai/docs/providers.md) for other options

**1. Start from a single-language agent**

This is the same minimal body as the [API Quickstart](https://www.bolna.ai/docs/quickstarts/api.md) — nothing multilingual yet:

```json theme={"system"}
{
  "agent_config": {
    "agent_name": "Support Agent",
    "agent_welcome_message": "Hi! How can I help you today?",
    "tasks": [{
      "task_type": "conversation",
      "toolchain": { "execution": "sequential", "pipelines": [["transcriber", "llm", "synthesizer"]] },
      "tools_config": {
        "llm_agent": {
          "agent_type": "simple_llm_agent",
          "agent_flow_type": "streaming",
          "llm_config": { "provider": "openai", "model": "gpt-4.1-mini", "max_tokens": 150, "temperature": 0.2 }
        },
        "transcriber": { "provider": "deepgram", "model": "nova-3", "language": "en", "stream": true, "encoding": "linear16", "sampling_rate": 16000, "endpointing": 250 },
        "synthesizer": { "provider": "elevenlabs", "provider_config": { "voice_id": "IkSv4tkouLJ6kYsQA7XD", "model": "eleven_turbo_v2_5" }, "stream": true, "buffer_size": 250, "audio_format": "wav" },
        "input": { "provider": "plivo", "format": "wav" },
        "output": { "provider": "plivo", "format": "wav" }
      },
      "task_config": { "call_terminate": 90, "hangup_after_silence": 10 }
    }]
  },
  "agent_prompts": { "task_1": { "system_prompt": "You are a helpful support assistant. Keep replies short." } }
}
```

**2. Add a multilingual\_config block**

Add `multilingual_config` inside the same `tools_config`, with an entry for each language. The top-level `transcriber`/`synthesizer` from Step 1 become the English entry's base:

```json theme={"system"}
"multilingual_config": {
  "enabled": true,
  "active_language": "en",
  "languages": {
    "en": {
      "system_prompt": "You are a helpful support assistant. Keep replies short."
    },
    "hi": {
      "transcriber": { "language": "hi" },
      "synthesizer": { "provider": "sarvam", "provider_config": { "voice_id": "suhani", "model": "bulbul:v3" } },
      "system_prompt": "आप एक सहायक सपोर्ट एजेंट हैं। संक्षेप में उत्तर दें।",
      "handoff_message": "ठीक है, मैं हिंदी में बात करता हूँ।",
      "agent_name": "राज"
    }
  }
}
```

`enabled: true` and at least two entries in `languages` are required. See the [Config Reference](https://www.bolna.ai/docs/customizations/multilingual-config-reference.md) for every field, how per-language overrides layer onto the base, and `language_switch_trigger`.

**3. Create the agent**

Nest the block from Step 2 into Step 1's `tools_config` and create the agent:

```bash curl theme={"system"}
curl https://api.bolna.ai/v2/agent \
  -H "Authorization: Bearer $BOLNA_API_KEY" \
  -H "Content-Type: application/json" \
  -d @agent.json
```

```python Python theme={"system"}
import os, urllib.request, json

with open("agent.json") as f:
    body = json.load(f)

req = urllib.request.Request(
    "https://api.bolna.ai/v2/agent",
    data=json.dumps(body).encode(),
    headers={"Authorization": f"Bearer {os.environ['BOLNA_API_KEY']}",
             "Content-Type": "application/json"},
)
print(json.load(urllib.request.urlopen(req)))
```

```json 201 Response theme={"system"}
{ "agent_id": "123e4567-e89b-12d3-a456-426655440000", "state": "created" }
```

**4. Place a test call**

Call it exactly as in the [API Quickstart](https://www.bolna.ai/docs/quickstarts/api.md), using this `agent_id`. Answer in English, then reply in Hindi — the agent should switch recognition, voice, and replies together within that turn. See [How Language Switching Works](https://www.bolna.ai/docs/customizations/language-switching-behavior.md) for exactly what should (and shouldn't) trigger a switch, and pull the transcript from [`GET /executions/{id}`](https://www.bolna.ai/docs/api-reference/executions/get_execution) to confirm.

## Adding this to an existing agent

`multilingual_config` lives under `tools_config`, which isn't in the [`PATCH`](https://www.bolna.ai/docs/api-reference/agent/v2/patch_update) endpoint's updatable-attributes list. To add multilingual support to an agent you already have, use [`PUT /v2/agent/{agent_id}`](https://www.bolna.ai/docs/api-reference/agent/v2/update) with your full existing config plus the `multilingual_config` block from Step 2 — `PUT` replaces the whole agent, so include everything, not just what changed.

## Next steps

> [card] [How language switching works](https://www.bolna.ai/docs/customizations/language-switching-behavior.md)
>
> The decision engine behind mid-call switching, and what triggers it

> [card] [Config reference (API)](https://www.bolna.ai/docs/customizations/multilingual-config-reference.md)
>
> Every `multilingual_config` field, in depth

> [card] [Auto-switch system messages](https://www.bolna.ai/docs/customizations/auto-switch-multilingual-messages.md)
>
> Localize the hangup, user-online, and tool-call messages too

> [card] [Non-English prompts](https://www.bolna.ai/docs/writing-prompts-in-non-english-languages.md)
>
> Write each language's prompt well — native script, code-mixing, register


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
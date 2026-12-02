> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Multilingual config reference

> Reference for the multilingual_config object used to build multilingual Bolna voice agents over the API: per-language transcriber, synthesizer, and prompts.

When you build an agent through the [dashboard](https://www.bolna.ai/docs/customizations/multilingual-languages-support), Bolna generates the multilingual configuration for you. If you create or update agents over the API instead, you provide that configuration directly through the `multilingual_config` object.

This page documents the object: where it lives, every field, its validation rules, and how Bolna expands it for the call.

***

## Where it lives

`multilingual_config` sits inside `tools_config` on the first task of the agent payload you send to `POST /v2/agent`:

```json theme={"system"}
{
  "agent_config": {
    "tasks": [
      {
        "tools_config": {
          "transcriber": { "provider": "deepgram", "model": "nova-3", "language": "en" },
          "synthesizer": { "provider": "elevenlabs", "provider_config": { "voice_id": "..." } },
          "multilingual_config": {
            "enabled": true,
            "active_language": "en",
            "languages": { }
          }
        }
      }
    ]
  }
}
```

The top-level `transcriber` and `synthesizer` act as the **base**. Each language in `multilingual_config.languages` starts from that base and applies its own overrides on top. The agent opens the call in `active_language`.

***

## Top-level fields

| Field | Type | Required | Default | Description |
| - | - | - | - | - |
| `enabled` | boolean | yes | `false` | Must be `true` for multilingual to take effect. When `false` (or omitted), the object is dropped and the agent runs single-language. |
| `active_language` | string | no | `"en"` | Language code the agent starts the call in by default. Must be a key in `languages`. A single call can start in another configured language instead; see [Start a call in a chosen language](https://www.bolna.ai/docs/customizations/start-call-in-language.md). |
| `languages` | object | yes | — | Map of language code to a per-language config. Minimum **2** languages. |
| `language_switch_trigger` | string | no | `"requested_or_auto_detected"` | When the agent may change language. `"requested_or_auto_detected"` allows both caller requests and automatic detection; `"caller_requested"` restricts switching to explicit caller requests. This is what the dashboard's language switching dropdown sets. |

> [!WARNING]
>
> Two validation rules are enforced on agent create and update:
>
> 1. `languages` must contain at least **2** entries.
> 2. `active_language` must be one of the keys in `languages`.
>
> Failing either returns `Invalid multilingual config` and the agent is not saved.

***

## Per-language entry

Each value in `languages` is keyed by an [ISO 639-1 code](#supported-languages) and has this shape:

```json theme={"system"}
{
  "hi": {
    "transcriber": {
      "language": "hi"
    },
    "synthesizer": {
      "provider": "sarvam",
      "provider_config": {
        "voice_id": "suhani",
        "model": "bulbul:v3"
      }
    },
    "system_prompt": "आप एक सहायक एजेंट हैं। हिंदी में संक्षेप में उत्तर दें।",
    "handoff_message": "ठीक है, मैं हिंदी में बात करता हूँ।",
    "agent_name": "राज",
    "welcome_message": "नमस्ते {{name}}, मैं राज बोल रहा हूँ।"
  }
}
```

| Field | Type | Required | Description |
| - | - | - | - |
| `transcriber` | object | no | Speech-to-text override for this language. If omitted, the base transcriber is used with the language code applied. Must include `language`; extra provider fields are allowed (for example `model`, `language_hints`). For Deepgram, use a plain language code such as `hi`. |
| `synthesizer` | object | yes | Text-to-speech config for this language. Requires `provider` and `provider_config`. Optional `buffer_size`. Extra fields are allowed. |
| `system_prompt` | string | no | Prompt activated while the agent speaks this language. Write it in the language's native script. |
| `handoff_message` | string | no | Message played when the agent switches to this language. Shown as **Hand-in message** in the dashboard. |
| `agent_name` | string | no | Agent name used while speaking this language. |
| `welcome_message` | string | no | Welcome message for calls that start in this language. Supports variables. When omitted or blank, the agent's `agent_welcome_message` is used. See [Welcome message per language](https://www.bolna.ai/docs/customizations/start-call-in-language.md#welcome-message-per-language). |

### How overrides layer onto the base

* **Transcriber**: the per-language `transcriber` is merged onto the base transcriber, then the `language` field is resolved to the provider's expected format (for example Sarvam `hi` becomes `hi-IN`). If you omit `transcriber`, the base transcriber is reused with the language code set to the entry's key.
* **Synthesizer**: if the per-language `provider` matches the base, only the differing keys (including a shallow merge of `provider_config`) are applied. If the `provider` differs, the per-language synthesizer replaces the base entirely. For `sarvam`, `smallest`, `cartesia`, `openai`, and `polly`, the language is resolved into `provider_config.language` automatically.

This lets each language use a different STT and TTS provider — see [Per-Language Configuration](https://www.bolna.ai/docs/customizations/multilingual-languages-support#per-language-configuration) for a worked example.

***

## Full example

A two-language agent (English default, Hindi additional) with a different STT and TTS provider per language:

```json theme={"system"}
{
  "agent_config": {
    "tasks": [
      {
        "tools_config": {
          "transcriber": {
            "provider": "deepgram",
            "model": "nova-3",
            "language": "en"
          },
          "synthesizer": {
            "provider": "elevenlabs",
            "provider_config": {
              "voice_id": "IkSv4tkouLJ6kYsQA7XD",
              "model": "eleven_turbo_v2_5"
            }
          },
          "multilingual_config": {
            "enabled": true,
            "active_language": "en",
            "language_switch_trigger": "requested_or_auto_detected",
            "languages": {
              "en": {
                "synthesizer": {
                  "provider": "elevenlabs",
                  "provider_config": {
                    "voice_id": "IkSv4tkouLJ6kYsQA7XD",
                    "model": "eleven_turbo_v2_5"
                  }
                },
                "system_prompt": "You are a helpful assistant. Keep replies short.",
                "agent_name": "Alex"
              },
              "hi": {
                "transcriber": {
                  "language": "hi"
                },
                "synthesizer": {
                  "provider": "sarvam",
                  "provider_config": {
                    "voice_id": "suhani",
                    "model": "bulbul:v3"
                  }
                },
                "system_prompt": "आप एक सहायक एजेंट हैं। हिंदी में संक्षेप में उत्तर दें।",
                "handoff_message": "ठीक है, मैं हिंदी में बात करता हूँ।",
                "agent_name": "राज",
                "welcome_message": "नमस्ते {{name}}, मैं राज बोल रहा हूँ।"
              }
            }
          }
        }
      }
    ]
  }
}
```

***

## Supported languages

See the [Supported languages](https://www.bolna.ai/docs/customizations/supported-languages) page for the full list of language codes valid as keys in `languages`.

Provider support varies by language. Pick an STT and TTS provider per language that covers it. For Indian languages, Sarvam covers the widest set.

***

## Next steps

> [card] [Multilingual support](https://www.bolna.ai/docs/customizations/multilingual-languages-support)
>
> Set up the same agent from the dashboard

> [card] [How language switching works](https://www.bolna.ai/docs/customizations/language-switching-behavior.md)
>
> The detection engine behind `language_switch_trigger`

> [card] [Auto-switch languages](https://www.bolna.ai/docs/customizations/auto-switch-multilingual-messages.md)
>
> Auto-detect and switch system messages by language

> [card] [Non-English prompts](https://www.bolna.ai/docs/writing-prompts-in-non-english-languages.md)
>
> Write per-language prompts in native scripts

> [card] [Multilingual agent quickstart](https://www.bolna.ai/docs/quickstarts/multilingual.md)
>
> Build a two-language agent over the API step by step

> [card] [Starting language per call](https://www.bolna.ai/docs/customizations/start-call-in-language.md)
>
> Start a call in any configured language with `agent_data.language` or `agent_language`


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
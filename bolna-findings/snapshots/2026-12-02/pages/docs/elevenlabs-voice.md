> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# ElevenLabs voice synthesis for Bolna agents

> Configure ElevenLabs text-to-speech in Bolna voice agents, including Turbo v2.5, Flash v2.5, Eleven v3 and Eleven v4 Turbo: models, voices, streaming, cloning.

[ElevenLabs](https://elevenlabs.io/) is Bolna's default voice synthesizer. The `eleven_turbo_v2_5` model delivers natural-sounding English speech with the lowest latency of any ElevenLabs model.

***

## Quick config

```json theme={"system"}
"synthesizer": {
  "provider": "elevenlabs",
  "provider_config": {
    "voice": "Angelica",
    "voice_id": "IkSv4tkouLJ6kYsQA7XD",
    "model": "eleven_turbo_v2_5"
  },
  "stream": true,
  "buffer_size": 250,
  "audio_format": "wav"
}
```

To use your own ElevenLabs account (for voice cloning or custom voices), connect it at [platform.bolna.ai/auth/elevenlabs](https://platform.bolna.ai/auth/elevenlabs).

***

## Supported models

| Model | Best for |
| - | - |
| `eleven_turbo_v2_5` | Low-latency English (recommended) |
| `eleven_flash_v2_5` | Fastest option; slightly lower quality |
| `eleven_v3_conversational` | Most expressive; 74 languages |
| `eleven_v4_turbo` | ElevenLabs' newest model; expressive at low latency; 74 languages |

`eleven_turbo_v2_5` is the standard choice for production agents. Use `eleven_flash_v2_5` when you need the absolute lowest time-to-first-audio.

`eleven_v3_conversational` is ElevenLabs' most expressive model and supports 74 languages. It ignores `speed`, `style` and `similarity_boost`, and accepts only three `temperature` values (see below).

`eleven_v4_turbo` is ElevenLabs' newest model, built for real-time conversation at a median inference latency of about 100 ms. It supports 74 languages in Bolna and takes the same settings as v3, plus `clone_strength` for professional voice clones. Almost every ElevenLabs voice in Bolna works with it; the few that do not render on v4 are left out of its voice list.

***

## Key settings

| Setting | Type | Default | Description |
| - | - | - | - |
| `voice` | string | none | Display name of the voice |
| `voice_id` | string | none | ElevenLabs voice ID (stable; use this, not the name) |
| `model` | string | none | ElevenLabs model (`eleven_turbo_v2_5`, `eleven_flash_v2_5`, `eleven_v3_conversational` or `eleven_v4_turbo`) |
| `stream` | bool | `true` | Enable streaming; always `true` for real-time calls |
| `buffer_size` | integer | `250` | Characters to buffer before sending first audio chunk |
| `audio_format` | string | `wav` | Output format — match your telephony provider |

### Eleven v3 and v4 Turbo settings

`eleven_v3_conversational` and `eleven_v4_turbo` take a narrower set of voice settings than the Turbo v2.5 and Flash models:

| Setting | Behavior on v3 and v4 Turbo |
| - | - |
| `temperature` | Maps to stability, treated as three presets: `0.0` creative, `0.5` natural, `1.0` robust. Other values are rounded to the nearest preset. |
| `speed` | Ignored |
| `style` | Ignored |
| `similarity_boost` | Ignored |
| `clone_strength` | v4 Turbo only, from `0` to `1`. Unset by default. Ignored on v3. |

`clone_strength` sets how closely a professional voice clone follows its training recordings. Higher values stay closer to them, and lower values sound more versatile. ElevenLabs recommends `0`, with `0.5` as a fallback if the voice sounds off. It only affects professional voice clones fine-tuned for v4, such as one [imported](https://www.bolna.ai/docs/import-voices.md) from your ElevenLabs account. Other voices ignore it.

Leaving `clone_strength` out is not the same as setting it to `0`. When it is left out, ElevenLabs uses the strength saved on the voice in your ElevenLabs account. Any value you set, `0` included, overrides that.

```json theme={"system"}
"provider_config": {
  "voice": "My Voice Clone",
  "voice_id": "<your voice id>",
  "model": "eleven_v4_turbo",
  "clone_strength": 0
}
```

### buffer\_size guidance

`buffer_size` controls the trade-off between first-word latency and audio smoothness:

* **100–150** — fastest first word; can sound choppy if ElevenLabs response is slow
* **250** — balanced default; works well for most agents
* **400+** — smoothest speech; higher latency to first word

***

## Choosing a voice

ElevenLabs voices are identified by a `voice_id`. The `voice` name field is for reference only — Bolna uses `voice_id` to select the voice.

Browse voices in the [ElevenLabs Voice Library](https://elevenlabs.io/voice-library). Copy the voice ID from the URL or the voice details panel.

**Example voices:**

| Voice | voice\_id | Accent |
| - | - | - |
| Angelica | `IkSv4tkouLJ6kYsQA7XD` | American, female |
| John | `z9bdYNSNQZi0g3cHsgzF` | American, male |
| Anika - Customer Care Agent | `90ipbRoKi4CpHXvKVtl0` | Indian, female |
| Raju - Natural Conversationalist | `pzxut4zZz4GImZNlqQ3H` | Indian, male |

Pass the `name` exactly as [List voices](https://www.bolna.ai/docs/api-reference/voice/get_all.md) returns it, suffixes included,
as `voice`, along with the matching `voice_id`. A retired voice fails agent creation with
`400 The voice_id '<id>' does not exist in voice_profiles`.

For a custom or cloned voice, use the voice\_id from your ElevenLabs account. See [Clone Voices](https://www.bolna.ai/docs/clone-voices.md) and [Import Voices](https://www.bolna.ai/docs/import-voices.md).

***

## audio\_format by telephony provider

| Telephony | audio\_format |
| - | - |
| Plivo | `wav` |
| Exotel | `wav` |
| Twilio | `mp3` or `wav` |
| Custom SIP | match codec negotiated |

***

## FAQ

> [accordion] Which model should I use: Turbo, Flash, v3 or v4 Turbo?
>
> Use `eleven_turbo_v2_5` for most production agents. It has the better quality/latency balance. Use `eleven_flash_v2_5` only if your primary constraint is time-to-first-audio and you've measured that Turbo is too slow. Use `eleven_v3_conversational` or `eleven_v4_turbo` when expressiveness is the priority. `eleven_v4_turbo` is ElevenLabs' newest model; Turbo v2.5 remains the lower-latency option.

> [accordion] Why doesn't speed change anything on Eleven v3 or v4 Turbo?
>
> `eleven_v3_conversational` and `eleven_v4_turbo` ignore `speed`, `style` and `similarity_boost`; the models do not act on them. Only `temperature` (stability) has an effect, along with `clone_strength` for professional voice clones on v4 Turbo. `temperature` accepts three values: `0.0`, `0.5` and `1.0`. Anything else is rounded to the nearest of those. Use Turbo v2.5 or Flash if you need speed control.

> [accordion] Why is a voice missing when I pick Eleven v4 Turbo?
>
> A small number of ElevenLabs voices do not render on v4, so they are left out of the v4 Turbo voice list. They still work on the other ElevenLabs models. Pick another voice, or keep that voice on `eleven_v3_conversational` or `eleven_turbo_v2_5`.

> [accordion] How do I find a voice\_id?
>
> In the ElevenLabs dashboard, open any voice and look at the URL — the ID is the path component after `/voice/`. Alternatively, list voices via the ElevenLabs API. Always store the `voice_id`, not just the name; names can change.

> [accordion] Can I use a cloned voice?
>
> Yes. Clone your voice in ElevenLabs, connect your ElevenLabs account to Bolna, then set `voice_id` to your cloned voice's ID. See [Clone Voices](https://www.bolna.ai/docs/clone-voices.md).

> [accordion] The audio sounds choppy. What should I do?
>
> Increase `buffer_size` to 350–400. Choppy audio usually means the first audio chunk starts before ElevenLabs has generated enough audio to stream smoothly.

***

## Related

* [Languages Tab](https://www.bolna.ai/docs/agent-setup/audio-tab.md) — configure synthesizer in the dashboard
* [Clone Voices](https://www.bolna.ai/docs/clone-voices.md) — create a custom voice
* [Import Voices](https://www.bolna.ai/docs/import-voices.md) — use existing ElevenLabs voices
* [Cartesia](https://www.bolna.ai/docs/cartesia.md) — alternative low-latency synthesizer
* [Latency](https://www.bolna.ai/docs/concepts/latency) — how synthesis affects response time


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
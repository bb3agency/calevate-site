> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Soniox transcriber (speech to text)

> Integrate Soniox real-time STT with your Bolna Voice AI agents for multilingual transcription with native code-switching and low-latency turn detection.

## What is Soniox STT?

[Soniox](https://soniox.com/) Speech-to-Text is a real-time automatic speech recognition (ASR) platform built around a single multilingual model. Instead of running a separate recognizer per language, one Soniox model transcribes whatever is spoken — including mid-sentence switches between languages (for example Hinglish) — in a single streaming connection.

Bolna offers two Soniox real-time models: `stt-rt-v6`, Soniox's newest, and `stt-rt-v5`. Both combine high accuracy across 60+ languages, per-token language identification, and semantic endpoint detection for natural turn-taking.

## Why choose Soniox for voice AI transcription?

* **Native multilingual, one connection**: A single model handles all supported languages and code-switches between them automatically. There is no per-language switching — the agent simply understands the caller, even when they mix languages.

* **Code-switching (Hinglish and more)**: Soniox is built for real-world speech where callers move between English and a regional language within the same sentence, which is common across Indian markets.

* **Semantic endpoint detection**: Soniox detects when a speaker has actually finished their turn (rather than waiting on a fixed silence timer) and signals it immediately, so Bolna can respond sooner without cutting people off.

* **Per-token language identification**: Each transcribed token carries its detected language, giving downstream logic an accurate, real-time view of what the caller is speaking.

## How Bolna uses Soniox for STT

Bolna connects to Soniox over a single streaming WebSocket and biases it using **language hints**:

* **Multilingual (auto-detect)**: Select the multilingual option and Bolna hints the supported set, letting Soniox detect and code-switch on its own — ideal for callers who mix English and a regional language.

* **Single language**: Select a specific language (for example Hindi) and Bolna hints that language so Soniox does its best for it throughout the call, while still handling the occasional English word naturally.

Both telephony (8 kHz) and web calls (16 kHz) are supported, and interim results stream continuously so barge-in stays responsive.

## Which Soniox models are supported on Bolna AI?

| Model | Description |
| - | - |
| `Soniox v6` (`stt-rt-v6`) | Soniox's newest real-time model. Same languages, language hints, endpointing, keywords and context as `stt-rt-v5` |
| `Soniox v5` (`stt-rt-v5`) | Real-time multilingual model with code-switching, language identification, and semantic endpoint detection |

Over the API, set `transcriber.provider` to `soniox` and `transcriber.model` to `stt-rt-v6` or `stt-rt-v5`.

## Supported languages

Both Soniox models on Bolna support multilingual auto-detect plus the following languages:

* **English** — `en`
* **English (India)** — `en-IN`
* **Hindi** — `hi`
* **Bengali** — `bn`
* **Tamil** — `ta`
* **Telugu** — `te`
* **Gujarati** — `gu`
* **Kannada** — `kn`
* **Malayalam** — `ml`
* **Marathi** — `mr`
* **Punjabi** — `pa`

`stt-rt-v6` also supports **Chinese (Mandarin)**, code `zh`.

> [!TIP]
>
> For callers who naturally mix English with a regional language, select the **multilingual** option rather than a single language — Soniox identifies and code-switches in one stream, so you do not need to pre-configure a language.

## Keyword and context biasing

Soniox accepts both of Bolna's biasing fields and sends them together in a single context object.

```json theme={"system"}
"keywords": "Bolna, Plivo, Exotel",
"context": "Inbound support line for a voice AI platform. Callers ask about telephony setup and billing."
```

* `keywords` becomes the context term list. Per-term weights are not supported, so Bolna strips any `term:number` suffix.
* `context` is free-form prose, up to about 10,000 characters.

See [Keywords and context](https://www.bolna.ai/docs/customizations/asr-keywords-and-context.md) for how to write both well.

## Next steps

Ready to use Soniox for your voice AI agent? Open the **Languages** tab in [Agent Studio](https://www.bolna.ai/docs/agent-setup/audio-tab.md), select `Soniox v6` or `Soniox v5` as your transcriber, and choose multilingual or a specific language.

For related integrations:

* You can connect your own Soniox account by adding your `SONIOX` key in [Settings → Integrations](https://www.bolna.ai/docs/providers.md), under the **STT** filter
* Compare with [Sarvam](https://www.bolna.ai/docs/sarvam-transcriber.md) for Indian-language transcription
* Learn about [multilingual support](https://www.bolna.ai/docs/customizations/multilingual-languages-support) for global agents


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
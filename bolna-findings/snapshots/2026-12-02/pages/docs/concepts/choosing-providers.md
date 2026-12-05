> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Choosing providers

> How to pick the right transcriber, LLM, and voice synthesizer for your Bolna agent based on language, latency, and quality requirements.

Every Bolna agent uses three provider categories: a **transcriber** (speech-to-text), an **LLM** (language model), and a **synthesizer** (text-to-speech), plus a **telephony provider** to carry the call. Read the provider guides first to see what each one offers, then use this page to pick a combination for your use case.

> [!NOTE]
>
> Provider model lineups change frequently. The specific model names here are current examples — always check the relevant [LLM provider page](https://www.bolna.ai/docs/language-models) or the provider's own docs for the latest recommended model.

***

## Quick decision guide

| Primary concern | Transcriber | LLM | Synthesizer |
| - | - | - | - |
| English, lowest latency | Deepgram Nova-3 | `gpt-5.4-mini` | ElevenLabs Turbo v2.5 |
| Indian languages (Hindi, Tamil, etc.) | Sarvam | `gpt-5.4-mini` | Sarvam |
| European multilingual | Azure Speech | `gpt-5.4` | Azure TTS |
| Enterprise / data residency | Azure Speech | Azure OpenAI | Azure TTS |
| Cost-sensitive high volume | Deepgram Nova-2 | `deepseek-v4-flash` | AWS Polly |
| Complex reasoning or sensitive domain | Deepgram Nova-3 | `gpt-5.4` or `claude-sonnet-5` | ElevenLabs |

***

## Compare providers by category

> [card] [Choose a transcriber](https://www.bolna.ai/docs/concepts/choosing-speech-to-text.md)
>
> Speech-to-text providers compared by language and latency

> [card] [Choose an LLM](https://www.bolna.ai/docs/concepts/choosing-llm.md)
>
> Model tiers for cost, quality and data residency

> [card] [Choose a voice](https://www.bolna.ai/docs/concepts/choosing-text-to-speech.md)
>
> Text-to-speech providers compared by latency and language

> [card] [Choose telephony](https://www.bolna.ai/docs/concepts/choosing-telephony.md)
>
> Telephony providers by region, or your own SIP trunk

***

## Related

* [Connect provider credentials](https://www.bolna.ai/docs/providers.md) — connect any of these from **Settings → Integrations**
* [Supported Telephony Providers](https://www.bolna.ai/docs/supported-telephony-providers)
* [Latency tuning](https://www.bolna.ai/docs/concepts/latency)
* [Custom LLM setup](https://www.bolna.ai/docs/custom-llm-inference)
* [Multilingual Voice Agents](https://www.bolna.ai/docs/customizations/multilingual-languages-support)


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
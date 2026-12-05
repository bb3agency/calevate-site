> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Choosing a speech-to-text provider

> How to pick a speech-to-text provider for your Bolna agent based on language support, latency and accuracy, comparing Deepgram, Azure and more.

The transcriber turns the caller's audio into text. Language support is the primary selection factor — most transcribers are optimized for specific language families.

| Provider | Best for | Notes |
| - | - | - |
| **Deepgram Nova-3** | English | Fastest; best accuracy for English |
| **Deepgram Nova-2** | Many languages | Broader language coverage |
| **ElevenLabs** | English | High accuracy; slightly higher latency |
| **Azure Speech** | Enterprise, many languages | Strong multilingual; good for EU |
| **AssemblyAI** | English | High accuracy; async features |
| **Sarvam** | Indian languages | Best for Hindi, Tamil, Bengali, Telugu, Marathi, etc. |
| **Gladia** | European languages | Good multilingual coverage |
| **Soniox** | Code-switching | One model auto-detects and switches language mid-sentence |
| **Smallest AI** | Ultra-low latency | Pulse model; sub-100ms first-token latency |
| **Gemini 3.5 Transcribe** | Multilingual | High accuracy and low latency across many languages |
| **Deepgram Flux** | Lowest latency | Turn detection inside the model; speculative responses and instant barge-in |
| **OpenAI Realtime** | Clean or accented audio | Built-in VAD; `delay` trades latency against accuracy |
| **Google** | Broad language coverage | Google Cloud Speech-to-Text |

**Key settings**

* `endpointing`: silence detection before a transcript is final
* `language`: always set explicitly, because auto-detection adds latency
* `encoding` / `sampling_rate`: must match your telephony provider

For the exact `provider` and `model` values each takes, see [Create Agent](https://www.bolna.ai/docs/api-reference/agent/v2/create.md#transcriber).

***

## Next steps

> [card] [Speech-to-text providers](https://www.bolna.ai/docs/speech-to-text)
>
> Setup guides for every transcriber Bolna supports

> [card] [Supported languages](https://www.bolna.ai/docs/customizations/supported-languages)
>
> Languages and codes you can configure

> [card] [Choose an LLM](https://www.bolna.ai/docs/concepts/choosing-llm.md)
>
> The next provider in the pipeline

> [card] [Back to the decision guide](https://www.bolna.ai/docs/concepts/choosing-providers.md)
>
> Compare all provider categories side by side


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
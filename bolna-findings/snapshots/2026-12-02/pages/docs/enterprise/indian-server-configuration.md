> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Routing calls through Indian servers

> Configure your voice agent to process calls on Indian servers for data residency compliance and lower latency.

## Overview

If your business requires data residency in India or you want to achieve the lowest possible latency for calls to Indian phone numbers, you can configure your agent to route calls through Bolna's Indian servers.

This guide explains the configuration requirements to ensure your calls are processed entirely on Indian infrastructure.

## Requirements

To route calls through Indian servers, your agent configuration must meet **all** of the following requirements:

### 1. Telephony provider

Use **Plivo** as your telephony provider.

> [!NOTE]
>
> Twilio is not supported for Indian server routing. If you use Twilio, calls will be processed on US servers.

### 2. Transcriber (speech-to-text)

Use one of these transcription providers:

* Deepgram
* Azure
* Sarvam
* ElevenLabs
* Smallest

**If using Deepgram**, additional requirements apply:

| Requirement | Supported Values |
| - | - |
| **Model** | `nova-2`, `nova-3`, and their variants (e.g., `nova-2-phonecall`, `nova-3-general`) |
| **Language** | `hi` (Hindi), `multi-hi` (Multilingual Hindi), `en-IN` (Indian English) |

### 3. Synthesizer (text-to-speech)

Use one of these voice synthesis providers:

* ElevenLabs
* Sarvam
* Azure TTS
* Cartesia

> [!NOTE]
>
> Some ElevenLabs voices may not be available in the India region. If you encounter issues, try selecting a different voice.

### 4. LLM (language model)

Use one of these LLM providers:

* Azure OpenAI
* [AWS Bedrock](https://www.bolna.ai/docs/bedrock-llm.md) (gpt-5.6-luna)

### 5. Provider API keys

Use Bolna's default provider integrations. Do not connect your own API keys for the transcriber, synthesizer, or LLM providers.

> [!WARNING]
>
> If you connect your own API keys for any provider (transcriber, synthesizer, or LLM), calls will automatically route through US servers regardless of other configuration settings.

## Quick checklist

Before deploying your agent for Indian server routing, verify:

| Component | Requirement | Status |
| - | - | - |
| Telephony | Plivo | Required |
| Transcriber | Deepgram, Azure, Sarvam, ElevenLabs, or Smallest | Required |
| Deepgram Language | `hi`, `multi-hi`, or `en-IN` (if using Deepgram) | Required |
| Synthesizer | ElevenLabs, Sarvam, Azure TTS, or Cartesia | Required |
| LLM | Azure OpenAI or AWS Bedrock | Required |
| Custom API Keys | None connected | Required |

## Troubleshooting

If your calls are not routing through Indian servers, check the following:

1. **Telephony Provider**: Ensure you're using Plivo, not Twilio
2. **Deepgram Language**: If using Deepgram, verify the language is set to `hi`, `multi-hi`, or `en-IN`
3. **Custom API Keys**: Check that you haven't connected your own API keys for any provider under **Settings → Integrations**
4. **Provider Selection**: Verify all providers (transcriber, synthesizer, LLM) are from the supported lists above

## Related resources

* [Supported Telephony Providers](https://www.bolna.ai/docs/supported-telephony-providers)
* [Plivo Setup Guide](https://www.bolna.ai/docs/plivo)
* [Understanding Latency Metrics](https://www.bolna.ai/docs/concepts/call-latencies.md)


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
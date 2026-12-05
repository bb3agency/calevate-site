> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Choosing an LLM

> How to pick the right language model for your Bolna voice agent based on quality tier, latency and data residency, with examples for each tier.

The LLM decides what the agent says. Quality tier and latency are the primary selection factors. See each provider's page for current model names.

> [!NOTE]
>
> Provider model lineups change frequently. The specific model names here are current examples — always check the relevant [LLM provider page](https://www.bolna.ai/docs/language-models) or the provider's own docs for the latest recommended model.

| Tier | When to use | Examples |
| - | - | - |
| **Fast / cost-efficient** | Most agents — lead qualification, reminders, scheduling, FAQs | `gpt-5.4-mini`, `gemini-2.5-flash`, `deepseek-v4-flash` |
| **High quality** | Complex reasoning, financial/medical, sensitive conversations | `gpt-5.4`, `gpt-5.5`, `claude-sonnet-5` |
| **Enterprise** | Data residency requirements | Azure OpenAI, or [AWS Bedrock](https://www.bolna.ai/docs/bedrock-llm.md) for gpt-5.6-luna in India |
| **Custom / self-hosted** | Open-weight, fine-tuned or self-hosted models, or very low latency from fast inference providers | [Custom LLM inference](https://www.bolna.ai/docs/custom-llm-inference): Groq, Cerebras, Together AI, Fireworks AI, Baseten, Nebius, Simplismart, Modal or any OpenAI-compatible server |

**LLM provider pages:**

> [card] [OpenAI](https://www.bolna.ai/docs/openai-llm.md)
>
> GPT-5.4-mini, GPT-5.4, GPT-5.5

> [card] [Anthropic](https://www.bolna.ai/docs/anthropic.md)
>
> Claude Sonnet 5, Haiku 4.5, Opus 4.8

> [card] [Google Gemini](https://www.bolna.ai/docs/gemini-llm.md)
>
> Gemini 2.5 Flash, Gemini 3.x

> [card] [Azure OpenAI](https://www.bolna.ai/docs/azure-openai.md)
>
> GPT-5.x via Azure infrastructure

> [card] [DeepSeek](https://www.bolna.ai/docs/deepseek.md)
>
> DeepSeek V4 Flash, V4 Pro

> [card] [Sarvam](https://www.bolna.ai/docs/sarvam-llm.md)
>
> Sarvam 105B Chat, for Indian languages

> [card] [AWS Bedrock](https://www.bolna.ai/docs/bedrock-llm.md)
>
> gpt-5.6-luna served in India

> [card] [OpenRouter](https://www.bolna.ai/docs/openrouter.md)
>
> Unified gateway — all providers

***

## Next steps

> [card] [LLM providers](https://www.bolna.ai/docs/language-models)
>
> Setup guides for every LLM provider

> [card] [Custom LLM inference](https://www.bolna.ai/docs/custom-llm-inference)
>
> Connect an inference provider or your own self-hosted LLM

> [card] [Choose a voice](https://www.bolna.ai/docs/concepts/choosing-text-to-speech.md)
>
> The next provider in the pipeline

> [card] [Back to the decision guide](https://www.bolna.ai/docs/concepts/choosing-providers.md)
>
> Compare all provider categories side by side


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
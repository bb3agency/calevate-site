> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Choose and configure LLM models for voice AI

> Select and configure the language model for your Bolna Voice AI agent. Choose from OpenAI, Azure, Anthropic, and connect knowledge bases.

## What is the Intelligence tab?

The **Intelligence** tab (previously labeled **LLM**) is where you select and configure the intelligence behind your voice AI agent. Choose your language model provider, adjust response parameters, and connect knowledge bases for enhanced conversations.

![Intelligence Tab in Agent Studio showing Choose LLM model with openai and gpt-4.1-mini, Model Parameters with token and temperature sliders, and a Knowledge Base multi-select](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/getting-started/agent-setup/llm-tab.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=9f3dd00913976c617e7551f19ad8832a)

Intelligence Tab with the Choose LLM model, Model Parameters and Knowledge Base cards

***

## Configuration options

### Choose LLM model

Select your AI provider and model for conversation intelligence.

![Choose LLM model card with Provider set to openai and Model set to gpt-4.1-mini](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/getting-started/agent-setup/llm-model.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=5b3fb8beee849224b76b3d5b201c96a4)

Choose LLM model card with the Provider and Model dropdowns

> [card] Provider selection
>
> Choose from Azure, OpenAI, Anthropic, Groq, and more

> [card] Model selection
>
> Pick the specific model (e.g., `gpt-4.1-mini`)

> [!TIP]
>
> Connect your own provider keys in [Settings → Integrations](https://www.bolna.ai/docs/providers.md) to reduce costs and access more models.

To run the agent on your own model or an inference provider such as Groq, Cerebras or Together AI, pick **+ Add custom LLM** at the bottom of the **Provider** dropdown. The new model is selected on the agent as soon as it's added. See [Custom LLM inference](https://www.bolna.ai/docs/custom-llm-inference).

***

### Model parameters

Fine-tune how your agent generates responses.

![Model Parameters card with Tokens generated on each LLM output set to 370 and Temperature set to 0.35, each with a slider and numeric input](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/getting-started/agent-setup/llm-parameters.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=b90d2f3c2314c7326a725c7256cfb677)

Model Parameters card with the token limit and temperature sliders

| Parameter | Description | Recommended |
| - | - | - |
| **Tokens generated on each LLM output** | Maximum tokens per LLM output | 300-500 for concise responses |
| **Temperature** | Controls creativity/randomness | 0.3-0.5 for balanced responses |
| **Verbosity** | Controls how detailed the visible answer is. Appears only for supported reasoning models | Low for concise voice responses |
| **Reasoning effort** | How much the model reasons before answering. Shown for models that support it | Lowest available setting for voice |

> [!WARNING]
>
> **Keep temperature low** (0.3-0.5) if you want consistent, controlled responses. Higher temperature increases creativity but may cause deviation from your prompt instructions.
>
> GPT-5 models are the exception: they accept only `1`, so the temperature control has no effect on them. Constrain those agents through the prompt instead.

> [!NOTE]
>
> On GPT-5 models, reasoning tokens are drawn from the same budget as **Tokens generated on each LLM output**, so raise the cap whenever you raise reasoning effort. The effort control lists only the values the selected model accepts, and the options change when you switch models. See [OpenAI](https://www.bolna.ai/docs/openai-llm.md#reasoning-effort) for the per-model values.

#### Extra request params

With a [custom model](https://www.bolna.ai/docs/custom-llm-inference) selected, the tab also shows **Extra request params**. Switch it on to send your server parameters beyond the OpenAI standard as JSON, for example `{"chat_template_kwargs": {"enable_thinking": false}}` to turn Qwen3's thinking off on vLLM. The example buttons fill in common ones. See [Extra request params](https://www.bolna.ai/docs/custom-llm-inference#extra-request-params).

![Model Parameters card with the Extra request params toggle switched on, a JSON box containing chat\_template\_kwargs with enable\_thinking set to false, and example buttons for Thinking off (vLLM / SGLang) and Reasoning off (OpenRouter)](https://mintcdn.com/bolna-54a2d4fe/JNheqYsqZS7qzqpS/images/getting-started/agent-setup/llm-extra-request-params.png?fit=max\&auto=format\&n=JNheqYsqZS7qzqpS\&q=85\&s=83ad05d113c58bf091c8615f0fbd498f)

Extra request params under Model Parameters, shown when a custom model is selected

***

### Add knowledge base

Connect your knowledge bases to give your agent accurate, contextual information.

![Knowledge Base card with the Select knowledge bases dropdown open, listing a PDF and a URL knowledge base with checkboxes and an Add new knowledgebase link](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/getting-started/agent-setup/llm-knowledge-base.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=94395e3bea0b6ef1c799546ffc404455)

Knowledge Base card with the multi-select dropdown open

**1. Click the Dropdown**

Open the **"Select knowledge bases"** multi-select dropdown.

**2. Select Knowledge Bases**

Check one or more knowledge bases (PDFs, URLs) to connect.

**3. Create New (Optional)**

Click **"Add new knowledgebase"** to create and upload new content.

> [!NOTE]
>
> Knowledge bases enable your agent to answer questions with accurate, up-to-date information from your documents and URLs. Connect multiple knowledge bases for comprehensive coverage.

> [!TIP]
>
> Create knowledge bases in the [Knowledge Base](https://www.bolna.ai/docs/knowledge-base) section by uploading PDFs or adding URLs.

***

## Next steps

> [card] [Knowledge base](https://www.bolna.ai/docs/knowledge-base)
>
> Create and manage knowledge bases

> [card] [Agent tab](https://www.bolna.ai/docs/agent-setup/agent-tab.md)
>
> Configure prompts and welcome message

> [card] [Languages tab](https://www.bolna.ai/docs/agent-setup/audio-tab.md)
>
> Set up voice, transcription, and languages

> [card] [LLM providers](https://www.bolna.ai/docs/providers.md)
>
> Connect your own LLM provider


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
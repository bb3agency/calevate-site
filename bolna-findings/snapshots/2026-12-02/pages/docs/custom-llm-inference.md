> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Custom LLM inference for Bolna voice agents

> Run a Bolna voice agent on your own model or an inference provider like Baseten, Cerebras, Fireworks AI, Groq, Modal, Nebius, Simplismart or Together AI.

Bring your own model by pointing Bolna at any endpoint that speaks the OpenAI chat completions API. The endpoint can be an inference provider such as Groq or Together AI, or a server you run yourself with vLLM, SGLang, TGI, Ollama or a LiteLLM proxy. Bolna calls it exactly as it calls OpenAI, only at your URL and with your key.

Use a custom LLM when:

* you want an open-weight or fine-tuned model that Bolna's built-in providers don't offer
* you want the lowest possible reply latency from fast inference hardware such as Groq or Cerebras
* the weights or the traffic have to stay on infrastructure, or in a region, you control
* you already pay an inference provider and want the tokens billed there

***

## Inference providers

The **Add custom model** dialog has a **Provider** dropdown with presets for the providers below. Each guide covers that provider's console, its endpoint URL, its model ID format, and the problems most likely to affect a live call.

| Provider | Best for | Endpoint URL |
| - | - | - |
| [Baseten](https://www.bolna.ai/docs/custom-llm-inference/baseten.md) | Model APIs, or your own Truss deployment on dedicated GPUs | `https://inference.baseten.co/v1` |
| [Cerebras](https://www.bolna.ai/docs/custom-llm-inference/cerebras.md) | Wafer-scale hardware, around 3,000 tokens/s on `gpt-oss-120b` | `https://api.cerebras.ai/v1` |
| [Fireworks AI](https://www.bolna.ai/docs/custom-llm-inference/fireworks.md) | Serverless open models plus on-demand GPU deployments | `https://api.fireworks.ai/inference/v1` |
| [Groq](https://www.bolna.ai/docs/custom-llm-inference/groq.md) | Fast LPU inference for Llama and GPT-OSS | `https://api.groq.com/openai/v1` |
| [Modal](https://www.bolna.ai/docs/custom-llm-inference/modal.md) | Your own vLLM server on serverless GPUs, in a region close to your callers | The URL `modal deploy` prints, plus `/v1` |
| [Nebius](https://www.bolna.ai/docs/custom-llm-inference/nebius.md) | Token Factory models, with dedicated endpoints in a region you choose | `https://api.tokenfactory.nebius.com/v1` |
| [Simplismart](https://www.bolna.ai/docs/custom-llm-inference/simplismart.md) | Optimised open models on shared or dedicated endpoints, including in India | `https://api.simplismart.live` |
| [Together AI](https://www.bolna.ai/docs/custom-llm-inference/together.md) | A large serverless catalog of open models | `https://api.together.ai/v1` |

For any other OpenAI-compatible server, choose **Other (OpenAI-compatible)** and follow [Add a custom model in the dashboard](#add-a-custom-model-in-the-dashboard).

### Which one should I pick?

| If you need | Start with |
| - | - |
| The shortest silence before the agent speaks | [Groq](https://www.bolna.ai/docs/custom-llm-inference/groq.md) or [Cerebras](https://www.bolna.ai/docs/custom-llm-inference/cerebras.md) |
| To try many open models quickly, paying per token | [Together AI](https://www.bolna.ai/docs/custom-llm-inference/together.md) or [Fireworks AI](https://www.bolna.ai/docs/custom-llm-inference/fireworks.md) |
| A fine-tuned or private model, without running the server yourself | [Baseten](https://www.bolna.ai/docs/custom-llm-inference/baseten.md) dedicated deployments or [Fireworks AI](https://www.bolna.ai/docs/custom-llm-inference/fireworks.md) on-demand |
| Full control over the serving engine, GPU and region | [Modal](https://www.bolna.ai/docs/custom-llm-inference/modal.md) |
| Inference in a fixed region, for data residency or lower latency to your callers | [Nebius](https://www.bolna.ai/docs/custom-llm-inference/nebius.md) dedicated endpoints, [Simplismart](https://www.bolna.ai/docs/custom-llm-inference/simplismart.md) dedicated deployments, or [Modal](https://www.bolna.ai/docs/custom-llm-inference/modal.md) with `routing_region` |

> [!TIP]
>
> Network distance adds to every reply. If most of your callers are in India, measure the first reply on a web call before you commit to a provider whose servers are in the US or Europe.

***

## Quick config

```json theme={"system"}
"llm_agent": {
  "agent_type": "simple_llm_agent",
  "agent_flow_type": "streaming",
  "llm_config": {
    "provider": "custom",
    "model": "Qwen/Qwen2.5-3B-Instruct",
    "base_url": "https://your-host/v1",
    "family": "qwen",
    "max_tokens": 150,
    "temperature": 0.2
  }
}
```

Register the model once, under **Settings → Integrations → LLM → Custom LLM** or from **+ Add custom LLM** in an agent's **LLM Provider** dropdown, then select it on the agent's **Intelligence** tab. See [Add a custom model in the dashboard](#add-a-custom-model-in-the-dashboard) for the walkthrough and [Add a custom model over the API](#add-a-custom-model-over-the-api) for the API.

***

## What your endpoint must support

> [!NOTE]
>
> Bolna sends requests with the OpenAI SDK, so the endpoint has to behave like OpenAI's chat completions API.

| Requirement | Detail |
| - | - |
| `POST {base_url}/chat/completions` | Give Bolna the base URL that `/chat/completions` follows, usually ending in the version segment, for example `https://your-host/v1`. Leave off the trailing slash. Bolna appends the rest of the path. |
| Streaming responses | OpenAI delta format, terminated by `data: [DONE]`. Tokens stream straight into speech synthesis, so an endpoint that only replies once the full answer is ready adds audible silence before the agent speaks. |
| Bearer authentication | Your key is sent as `Authorization: Bearer <key>`. This is the only auth header Bolna sends, so an endpoint that also needs a custom header, such as an account or deployment ID, can't be used. |
| A publicly resolvable host | Private, loopback and link-local addresses are refused, both at registration and on every call. |
| Streamed `tool_calls` | Only if your agent uses tools. Support varies between providers, models and self-hosted servers, so test it before relying on it. |
| `GET {base_url}/models` (optional) | When the endpoint serves a model list, Bolna uses it to check your key and model name when you save. Without one, mistakes only show up on the first call. |

Your model id is passed through unchanged, so it must match whatever your server expects.

### Test your endpoint before you register it

One `curl` with your own URL, key and model shows whether Bolna will be able to call the endpoint. It also shows roughly how long a caller would wait before hearing the first word.

```bash theme={"system"}
curl -N "$BASE_URL/chat/completions" \
  -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  -w "\n\ntime to first byte: %{time_starttransfer}s\n" \
  -d '{
    "model": "'"$MODEL"'",
    "stream": true,
    "max_tokens": 60,
    "messages": [{"role": "user", "content": "Say hello in one short sentence."}]
  }'
```

You should see a series of `data: {...}` chunks ending in `data: [DONE]`. A `401` means the key is wrong, a `404` usually means the base URL is missing a path segment such as `/v1`, `/openai/v1` or `/inference/v1`, and a model error means the model name doesn't match what the endpoint serves. If the first byte takes more than about a second, callers will notice the pause.

***

## Add a custom model in the dashboard

**1. Open Integrations**

Go to **Settings → Integrations** in the dashboard and filter by **LLM**. Find the **Custom LLM** card and click **Add model**.

You can also add a model without leaving an agent: on the agent's **Intelligence** tab, open the **LLM Provider** dropdown and pick **+ Add custom LLM** at the bottom. The new model is then selected on that agent, and you save the agent as usual.

![Integrations page filtered to LLM providers, showing the Custom LLM card with an Add model button](https://mintcdn.com/bolna-54a2d4fe/MjMIHsb5frEJdgoD/images/custom-llm/integrations-custom-llm-card.png?fit=max\&auto=format\&n=MjMIHsb5frEJdgoD\&q=85\&s=0cbe9a9db6a4fe6fccebc9f3bc56640d)

The Custom LLM card on Settings → Integrations, under the LLM filter

**2. Fill in the details**

* **Provider**: one of the [inference providers](#inference-providers), or **Other (OpenAI-compatible)** for any other server. Picking a provider only changes the placeholder and the hints under the fields. It never fills in the URL for you, because URLs differ by account, deployment and region, and what Bolna stores is the same either way.
* **Model name**: the model id your endpoint serves, for example `Qwen/Qwen2.5-3B-Instruct`
* **Endpoint URL**: your OpenAI-compatible base URL, usually ending in `/v1`
* **API key**: the bearer token your endpoint expects
* **Family**: the model family, for example `qwen`, `llama` or `mistral`

![Add custom model dialog with the Provider dropdown open, listing Baseten, Cerebras, Fireworks AI, Groq, Modal, Nebius, Simplismart, Together AI and Other (OpenAI-compatible)](https://mintcdn.com/bolna-54a2d4fe/0EXypen329Eb5XE2/images/custom-llm/providers/provider-dropdown.png?fit=max\&auto=format\&n=0EXypen329Eb5XE2\&q=85\&s=59d180e02c75f36fab875ac07d536f42)

The Add custom model dialog, with its Provider list open

**3. Save**

Bolna checks the endpoint before saving it. Your key is stored encrypted and is never shown again.

Each model you add appears as its own card on the Integrations page, showing its endpoint, with a delete action.

![Integrations page showing a registered custom model card with its model name, family tag, endpoint URL and a delete action](https://mintcdn.com/bolna-54a2d4fe/MjMIHsb5frEJdgoD/images/custom-llm/integrations-custom-llm-registered.png?fit=max\&auto=format\&n=MjMIHsb5frEJdgoD\&q=85\&s=472ae61a3ea2de6aceababb3b711ed66)

A registered custom model, shown as its own card alongside the built-in providers

### What is checked when you save

Registration is refused when Bolna can prove the configuration is wrong:

* The endpoint URL must resolve to a public address. Private, loopback and link-local addresses are rejected.
* If the endpoint rejects the API key, you get `The endpoint rejected this API key.`
* If the endpoint publishes a model list that does not include your model name, the error names what it does serve.
* A model name must be unique within the scope that owns it, because an agent resolves its custom model by name. A duplicate is refused before the endpoint is contacted.

If the endpoint cannot be reached at all, for example because a serverless deployment has scaled to zero, the model is still saved. Verification is best effort and cannot guarantee that a model will be reachable later.

***

## Use it on an agent

Open the agent, go to the **Intelligence** tab, choose **custom** as the provider, then pick your model. Save the agent. If you added the model from the agent's **+ Add custom LLM** entry, it is already selected; you only need to save.

If your server needs parameters beyond the OpenAI standard, such as turning a model's thinking off, switch on **Extra request params** on the same tab and enter them as JSON. They are sent on every request to your endpoint. See [Extra request params](#extra-request-params) for examples and the rules.

### Before you go live

Calls fail differently on a custom LLM than on a built-in provider: when your endpoint errors, the caller hears silence. Check these before you put an agent on live traffic or start a batch.

* **Place a web call.** Registration can't catch every mistake, especially on endpoints without a model list. Hold a full conversation, including any tool calls.
* **Keep capacity warm.** A serverless deployment that has scaled to zero either makes the first caller wait for a cold start or rejects the request outright. Keep at least one replica running for live agents.
* **Check rate limits against your concurrency.** Shared, per-token endpoints rate-limit by requests and tokens per minute. A batch that runs many calls at once can hit those limits, and every request that gets a `429` is a turn with no reply. Raise your limits, pace the batch, or move to dedicated capacity.
* **Turn thinking off.** Reasoning models think before every reply, which callers hear as dead air. Use an instruct model, or turn thinking off with [Extra request params](#extra-request-params).
* **Watch for expiring keys and retired models.** Some providers issue keys with an expiry date or retire serverless models on a schedule. Either one breaks every call from that point on. Set a reminder or pick keys that don't expire.

***

## Key settings

| Setting | Type | Recommended | Description |
| - | - | - | - |
| `provider` | string | `"custom"` | Provider name |
| `model` | string | e.g. `"Qwen/Qwen2.5-3B-Instruct"` | The model id your endpoint serves, passed through as-is |
| `base_url` | string | e.g. `"https://your-host/v1"` | Your OpenAI-compatible base URL, including the version segment |
| `family` | string | e.g. `"qwen"` | Model family, used for prompt formatting hints |
| `max_tokens` | integer | `150` | Cap on response length, keep it short for voice |
| `temperature` | float | `0.2` | Lower is more consistent |
| `agent_flow_type` | string | `"streaming"` | Always `"streaming"` for voice |
| `extra_body` | object | e.g. `{"chat_template_kwargs": {"enable_thinking": false}}` | Extra fields your server accepts beyond the OpenAI standard, sent on every request. See [Extra request params](#extra-request-params) |

***

## Extra request params

Many servers accept parameters that are not part of the OpenAI API, such as turning a model's thinking off. Set them in `extra_body` and Bolna adds them to every request it sends to your endpoint.

```json theme={"system"}
"llm_config": {
  "provider": "custom",
  "model": "Qwen/Qwen3-8B",
  "base_url": "https://your-host/v1",
  "extra_body": {
    "chat_template_kwargs": { "enable_thinking": false }
  }
}
```

Each key is sent as a top-level field of the request body, exactly as the OpenAI SDK's `extra_body` does, so the request above reaches your server as `{"model": "Qwen/Qwen3-8B", "messages": [...], "chat_template_kwargs": {"enable_thinking": false}, ...}`.

Common examples:

| Server | Goal | `extra_body` |
| - | - | - |
| vLLM or SGLang with Qwen3 | Turn thinking off | `{"chat_template_kwargs": {"enable_thinking": false}}` |
| OpenRouter | Turn reasoning off | `{"reasoning": {"enabled": false}}` |
| vLLM | Sampling beyond the OpenAI set | `{"top_k": 20, "repetition_penalty": 1.05}` |

It is set per agent, so two agents on the same model can differ. The params go on every request to your endpoint: conversation turns, graph agent routing, and the end-of-call and voicemail checks. Turning thinking off therefore speeds up routing as well as replies.

In the dashboard, open the agent's **Intelligence** tab with your custom model selected and switch on **Extra request params**. Type the JSON, or start from one of the example buttons.

![Model Parameters card with the Extra request params toggle switched on, a JSON box containing chat\_template\_kwargs with enable\_thinking set to false, and example buttons for Thinking off (vLLM / SGLang) and Reasoning off (OpenRouter)](https://mintcdn.com/bolna-54a2d4fe/JNheqYsqZS7qzqpS/images/getting-started/agent-setup/llm-extra-request-params.png?fit=max\&auto=format\&n=JNheqYsqZS7qzqpS\&q=85\&s=83ad05d113c58bf091c8615f0fbd498f)

Extra request params under Model Parameters, shown when a custom model is selected

Saving the agent is refused when:

* `extra_body` is not a JSON object
* the agent's provider is not `custom`, since hosted providers never receive extra params
* it sets a field Bolna controls: `model`, `messages`, `stream`, `stream_options`, `tools`, `tool_choice`, `parallel_tool_calls` or `response_format`

> [!WARNING]
>
> Bolna cannot know which params your server accepts. A misspelled or unsupported key is saved, and your server then either ignores it or rejects every request with a `400`, which leaves the agent silent. Test a new `extra_body` with a web call before putting the agent on live traffic.

***

## Manage your models

Delete a model from its card on the Integrations page. A model that is still selected on an agent cannot be deleted: the error names the agents using it, so you can point them at another model first. This applies to every agent config, including graph agent nodes.

Deleting a model also removes the stored API key.

## Sub-accounts

A custom model belongs to the scope it was created in:

* A model added on your main account is available to the account and to all of its sub-accounts.
* A model added inside a sub-account is available only in that sub-account. It is not visible to the main account or to other sub-accounts, and neither can delete it.

## Add a custom model over the API

```bash Add theme={"system"}
curl --request POST \
  --url https://api.bolna.ai/user/model/custom \
  --header 'Authorization: Bearer <BOLNA_API_KEY>' \
  --header 'Content-Type: application/json' \
  --data '{
    "custom_model_name": "Qwen/Qwen2.5-3B-Instruct",
    "custom_model_url": "https://your-host/v1",
    "custom_model_key": "<YOUR_ENDPOINT_KEY>",
    "custom_model_family": "qwen"
  }'
```

```bash List theme={"system"}
curl --request GET \
  --url https://api.bolna.ai/user/model/custom \
  --header 'Authorization: Bearer <BOLNA_API_KEY>'
```

```bash Delete theme={"system"}
curl --request DELETE \
  --url https://api.bolna.ai/user/model/custom/<MODEL_ID> \
  --header 'Authorization: Bearer <BOLNA_API_KEY>'
```

See [Add a custom model](https://www.bolna.ai/docs/api-reference/user/add_model.md) for the full request and response schema.

***

## When to use a custom LLM vs a hosted provider

Use a **custom LLM** when:

* You run a fine-tuned or open-weight model that no hosted provider offers
* The weights or the traffic have to stay on your own infrastructure
* You already have a contract with a provider and want the tokens billed to it directly

Use a **hosted provider integration** when:

* You want a frontier model without operating an inference server
* You need Bolna's per-provider features, such as Azure data residency or provisioned throughput
* You would rather not own capacity planning, cold starts and upgrades

***

## FAQ

> [accordion] Does Bolna use the OpenAI Responses API for custom models?
>
> No. Custom models always use chat completions, because the Responses API's server-side conversation chaining is specific to OpenAI and a self-hosted server cannot resolve a previous response id.

> [accordion] How do I turn thinking off on my reasoning model?
>
> Set it in [`extra_body`](#extra-request-params) with the parameter your server uses. On vLLM or SGLang with Qwen3 that is `{"chat_template_kwargs": {"enable_thinking": false}}`. Thinking adds silence before every reply, so voice agents usually want it off.

> [accordion] Does Bolna send `service_tier` to my endpoint?
>
> No. `service_tier` is an OpenAI-only field that strict OpenAI-compatible servers reject, so it is never sent to a custom endpoint.

> [accordion] What happens if my endpoint has scaled to zero?
>
> The first call pays the cold start, which the caller hears as silence before the agent speaks. Keep a warm instance if first-token latency matters. Registration tolerates an unreachable endpoint, so scaling to zero does not block you from adding the model.

> [accordion] Who bills me for the tokens?
>
> Your provider. Bolna records a custom model's token usage against your own endpoint, so that model's inference is not billed by Bolna.

> [accordion] Can a sub-account have its own custom model?
>
> Yes. A model added on the account is available to it and to all of its sub-accounts. A model added inside a sub-account stays in that sub-account, invisible to the main account and to sibling sub-accounts.

> [accordion] My agent is silent on calls but the model saved fine. Why?
>
> Bolna saves a model even when it can't fully check the endpoint, so the first call is often where problems show up. The usual causes are: a deployment that scaled to zero, a `429` rate limit, a misspelled model name on an endpoint without a model list, an expired key, or an `extra_body` field the server rejects. Run the [`curl` test](#test-your-endpoint-before-you-register-it) with the same values to see the error.

> [accordion] Can I switch an agent to a different provider later?
>
> Yes. Register the new endpoint as its own custom model, select it on the agent's **Intelligence** tab and save. Delete the old model once no agent uses it.

> [accordion] Does the Provider I pick in the dialog change how Bolna calls my endpoint?
>
> No. The Provider dropdown only changes the hints in the dialog. Bolna stores the same four fields, and calls the endpoint the same way, whichever preset you choose.

> [accordion] Can I point an agent at a model on a private network?
>
> No. The endpoint must resolve to a public address. Expose it through a public hostname, with your key as the bearer token.

***

## Related

* [Groq](https://www.bolna.ai/docs/custom-llm-inference/groq.md), [Cerebras](https://www.bolna.ai/docs/custom-llm-inference/cerebras.md), [Together AI](https://www.bolna.ai/docs/custom-llm-inference/together.md), [Fireworks AI](https://www.bolna.ai/docs/custom-llm-inference/fireworks.md), [Baseten](https://www.bolna.ai/docs/custom-llm-inference/baseten.md), [Nebius](https://www.bolna.ai/docs/custom-llm-inference/nebius.md), [Simplismart](https://www.bolna.ai/docs/custom-llm-inference/simplismart.md), [Modal](https://www.bolna.ai/docs/custom-llm-inference/modal.md): provider setup guides
* [Intelligence Tab](https://www.bolna.ai/docs/agent-setup/llm-tab.md): configure LLM in the dashboard
* [OpenAI](https://www.bolna.ai/docs/openai-llm.md): direct OpenAI integration
* [OpenRouter](https://www.bolna.ai/docs/openrouter.md): one key for many hosted providers
* [Bring your own TTS](https://www.bolna.ai/docs/custom-tts.md): use your own OpenAI-compatible text-to-speech server
* [Prompting Guide](https://www.bolna.ai/docs/prompting/introduction): write effective prompts for voice


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Preferred models included in the flat rate

> See exactly which ASR, LLM, and TTS models are bundled into Bolna's flat per-minute rate, versus which ones trigger variable provider costs.

## What are preferred models?

Every Bolna workspace ships with a **flat per-minute rate** — **\$0.06/min** at standard wallet tiers (INR prices use the live daily exchange rate) — that already includes a curated set of transcriber (ASR), LLM, and voice (TTS) models. As long as your agent uses only these models, your Voice AI cost is the flat rate — you don't see separate line items for STT, LLM, or TTS usage.

If you pick a model outside this list (a premium model, a [BYOK provider](https://www.bolna.ai/docs/pricing/call-pricing.md#how-can-i-reduce-my-voice-ai-costs), or a model not yet marked as preferred), that component is billed at variable, usage-based rates instead of the flat rate. This is the single biggest reason two agents with the same call volume can see very different bills.

> [!NOTE]
>
> Preferred models change over time as Bolna negotiates provider rates and adds new options. This page is a snapshot — always check the **Preferred models** link in your dashboard's **Add Funds** dialog for the current list on your account.

> [!NOTE]
>
> Larger wallet top-ups earn bonus minutes, starting at $300 (10%), then $600 (15%), $1,500 (20%) and $3,000 (33%), for a lower effective per-minute rate. The preferred model bundle itself is the same across tiers.

***

## Where to see your preferred models

**1. Open Agent Studio and click the wallet '+' button**

Go to [platform.bolna.ai/dashboard](https://platform.bolna.ai/dashboard) and click the **+** button next to your wallet balance and remaining minutes in the top-right corner of the Agent Studio header.

![Bolna Agent Studio header showing the wallet balance, remaining minutes and the + button used to open the Add Funds dialog](https://mintcdn.com/bolna-54a2d4fe/yntfm5NKe3Jcvkqp/images/pricing/preferred-models-add-funds-button.png?fit=max\&auto=format\&n=yntfm5NKe3Jcvkqp\&q=85\&s=9a7b5ae899fd7a26c9dce23ad164dd5b)

The + button next to your wallet balance in Agent Studio opens the Add Funds dialog

**2. Click the Preferred models link**

In the **Add Funds** dialog, click the inline **Preferred models** link:

* **Pay as you go:** next to the per-minute rate, for accounts with preferential pricing.
* **Pilot plan:** at the end of the Pilot plan subtitle.

**3. Read the list**

A popover titled **Rates apply to these preferred models** lists every model bundled into the rate, grouped as **Speech-to-text**, **LLM** and **Voice**.

![Add Funds dialog on Pay as you go with the Preferred models link next to the per-minute rate open, showing the Rates apply to these preferred models popover with Speech-to-text, LLM and Voice models](https://mintcdn.com/bolna-54a2d4fe/Kj8cMkJZmOyAOPcM/images/pricing/preferred-models-panel.png?fit=max\&auto=format\&n=Kj8cMkJZmOyAOPcM\&q=85\&s=3fefc3c83566d060f2f972741f4fb892)

The Preferred models popover, listing the Speech-to-text, LLM and Voice models included in the flat rate

**4. Cross-check against your agent config**

Compare this list with the transcriber, LLM, and voice selected on your agent's [Languages Tab](https://www.bolna.ai/docs/agent-setup/audio-tab.md) and [Intelligence Tab](https://www.bolna.ai/docs/agent-setup/llm-tab.md). If your agent uses a model not on this list, expect variable pricing for that component.

***

## Current preferred model list

> [tab] ASR (Speech-to-Text)
>
> | Provider | Preferred models |
> | - | - |
> | Deepgram | `nova-2`, `nova-3` |
> | Azure | `azure` |
> | Sarvam | `saarika:v2.5`, `saaras:v2.5`, `saaras:v3`, `saaras:v4` |
> | ElevenLabs | `scribe_v2_realtime` |
> | Other | `stt-rt-v5` |
>
> See the [Transcriber providers](https://www.bolna.ai/docs/deepgram-transcriber.md) for setup details on each.

> [tab] LLM
>
> | Provider | Preferred models |
> | - | - |
> | OpenAI | `gpt-4.1-mini`, `gpt-4o-mini`, `gpt-5-mini`, `gpt-5.4-mini`, `gpt-5-nano`, `gpt-5.4-nano`, `gpt-5.6-luna` |
> | Azure OpenAI | `azure/gpt-4.1-mini`, `azure/gpt-4o-mini`, `azure/gpt-5-mini`, `azure/gpt-5.4-mini`, `azure/gpt-5.4-nano` |
>
> See the [LLM providers](https://www.bolna.ai/docs/openai-llm.md) for setup details on each.

> [tab] TTS (Text-to-Speech)
>
> | Provider | Preferred models |
> | - | - |
> | ElevenLabs | `eleven_flash_v2`, `eleven_flash_v2_5`, `eleven_turbo_v2`, `eleven_turbo_v2_5`, `eleven_multilingual_v2`, `eleven_v3_conversational` |
> | Sarvam | `bulbul:v2`, `bulbul:v3`, `bulbul:v4-flash` |
> | Cartesia | `sonic-english`, `sonic-3`, `sonic-3.5`, `sonic-3.6` |
> | Azure | `neural` |
> | Other | `maya` |
>
> See the [Voice providers](https://www.bolna.ai/docs/elevenlabs-voice.md) for setup details on each.

> [!NOTE]
>
> Model names above match what's shown in the dashboard exactly (including casing and version suffixes like `:v2.5`). Selecting a similarly-named model from a different provider, or a newer/older version of the same model, may fall outside the preferred list.

***

## Why does this matter for my bill?

> [card] On the flat rate
>
> Agent uses only preferred ASR + LLM + TTS models → you pay the flat per-minute rate plus telephony and platform fee. No separate Voice AI usage line items.

> [card] Off the flat rate
>
> Agent uses any non-preferred model → that component (STT, LLM, or TTS) is billed at variable, usage-based rates on top of telephony and platform fee. See the [call pricing breakdown](https://www.bolna.ai/docs/pricing/call-pricing.md#what-does-call-pricing-depend-on).

> [!TIP]
>
> You can mix and match: for example, run a preferred LLM with a non-preferred TTS voice. Only the non-preferred component is billed separately — everything else stays on the flat rate.

***

## Related

* [Call pricing breakdown](https://www.bolna.ai/docs/pricing/call-pricing.md) — how the flat rate, telephony, and platform fee fit together
* [Choosing providers](https://www.bolna.ai/docs/concepts/choosing-providers.md) — pick the right model for latency, language, and quality
* [Bring your own keys](https://www.bolna.ai/docs/pricing/call-pricing.md#how-can-i-reduce-my-voice-ai-costs) — connect your own provider accounts instead
* [Enterprise plan](https://www.bolna.ai/docs/enterprise/plan) — custom rates and preferred model lists for high-volume accounts


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
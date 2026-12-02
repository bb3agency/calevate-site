> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Frequently asked questions

> Find answers to common questions about Bolna Voice AI — setup, pricing, APIs, phone numbers, multilingual agents, sub-accounts, and on-premise deployment.

## Building agents

> [accordion] Why is my agent restricted or marked as disallowed content?
>
> All agents created on Bolna undergo internal compliance and safety checks.
>
> If you see a message such as **“Agent is restricted due to disallowed content. Please review and update it.”**, it means your agent’s configuration or prompt may have triggered a violation of Bolna’s content safety policies.
>
> Disallowed content includes (but is not limited to):
>
> * Political campaigns
> * Illegal activities or solicitation
> * Scam or fraud-related behavior
> * Profanity or hate speech
> * NSFW, adult, or sexually explicit content
> * Harmful or misleading information
>
> To resolve this, please review and modify your agent’s prompt, instructions, or behavior to ensure it adheres to a valid use-case.
> Once updated, you can re-save the agent to re-trigger validation.

> [accordion] What type of voice AI agents can I create on Bolna?
>
> Bolna supports a wide range of customizable voice agents. From free-flowing conversational assistants to structured IVR-style bots.
>
> You can build agents for use cases like [lead qualification](https://www.bolna.ai/docs/agent-templates), customer support, interviews, [appointment bookings](https://www.bolna.ai/docs/tool-calling/book-calendar-slots.md), [call transfers](https://www.bolna.ai/docs/tool-calling/transfer-calls.md), and more.
>
> Get started with our [Agent template library](https://www.bolna.ai/docs/agent-templates) or explore the [Agent Studio setup guide](https://www.bolna.ai/docs/agent-setup/agent-tab.md).

> [accordion] Does Bolna support multilingual Voice agents?
>
> Yes. Bolna supports multiple languages and voices. You can create agents in various languages (e.g., English, Hindi) using built-in multilingual support across [speech-to-text](https://www.bolna.ai/docs/deepgram-transcriber.md), [LLM](https://www.bolna.ai/docs/openai-llm.md), and [text-to-speech](https://www.bolna.ai/docs/elevenlabs-voice.md) components.
>
> Find the [list of all supported languages](https://www.bolna.ai/docs/customizations/multilingual-languages-support) and learn how to [write prompts for multilingual agents](https://www.bolna.ai/docs/writing-prompts-in-non-english-languages.md).

> [accordion] Can I build my own application using Bolna APIs?
>
> Yes, definitely. Bolna AI is an API-first platform providing a comprehensive API suite to:
>
> * Create, update, list, and delete voice agents via [Agent APIs](https://www.bolna.ai/docs/api-reference/agent/v2/overview).
> * Trigger calls via [Call APIs](https://www.bolna.ai/docs/api-reference/calls/overview).
> * Manage executions and logs via [Executions APIs](https://www.bolna.ai/docs/api-reference/executions/overview).
> * Do bulk calls using batches via [Batches APIs](https://www.bolna.ai/docs/api-reference/batches/overview).
> * Manage phone numbers via [Phone numbers APIs](https://www.bolna.ai/docs/api-reference/phone-numbers/overview).
> * Create, list and manage sub‑accounts via [Sub-Account APIs](https://www.bolna.ai/docs/api-reference/sub-accounts/overview).

## Pricing and concurrency

> [accordion] What is the pricing for Bolna Voice AI?
>
> Bolna offers transparent usage-based pricing:
>
> * **Call pricing**: \$0.02/min platform fee (plus provider charges).
>
> Please refer to the [cost & pricing documentation](https://www.bolna.ai/docs/pricing/call-pricing.md) for detailed information. For high-volume usage, explore our [Enterprise Plan](https://www.bolna.ai/docs/enterprise/plan) with customized volume-based discounts.

> [accordion] Can I pay in INR?
>
> Yes. Every wallet top-up and pilot can be paid in rupees with UPI, Indian cards or netbanking. Click the **+** next to your wallet balance in [Agent Studio](https://platform.bolna.ai/dashboard) and switch **Add Funds** to **INR**. Prices show in ₹ at the day's exchange rate plus 18% GST. See [Pay in INR](https://www.bolna.ai/docs/pricing/call-pricing.md#pay-in-inr).

> [accordion] Why is my bill higher than the flat per-minute rate?
>
> Your flat rate only covers a specific set of **preferred ASR, LLM, and TTS models**. If your agent uses a model outside that list, that component is billed separately at variable, usage-based rates instead of being included in the flat rate.
>
> Click the **+** next to your wallet balance in [Agent Studio](https://platform.bolna.ai/dashboard), then the **Preferred models** link in the Add Funds dialog for the current list, or see [Preferred models](https://www.bolna.ai/docs/pricing/preferred-models.md) for the full breakdown.

> [accordion] How many parallel calls can I make in Bolna?
>
> By default, Bolna allows up to **10 concurrent calls** for paid users. Learn more about [outbound calling concurrency](https://www.bolna.ai/docs/pricing/outbound-calling-concurrency.md) or request higher limits via the [Enterprise Plan](https://www.bolna.ai/docs/enterprise/plan) for large-scale deployments and [batch calling](https://www.bolna.ai/docs/outbound/batch-calling.md) capabilities.

## Phone numbers and telephony

> [accordion] Can I purchase my own phone numbers?
>
> **Yes**. You can either:
>
> * **Buy phone numbers directly** from the [Bolna Dashboard](https://www.bolna.ai/docs/buying-phone-numbers).
> * **Use your own telephony account** (e.g., [Twilio](https://www.bolna.ai/docs/twilio/connect-provider.md) or [Plivo](https://www.bolna.ai/docs/plivo/connect-provider.md)) to connect and use your own managed dedicated phone numbers.

> [accordion] Can the purchased phone numbers be used on other platforms?
>
> No - Phone numbers purchased on Bolna can only be used with Bolna Voice AI agents.

> [accordion] Can I use my existing Airtel DLT registration to buy 140-series numbers?
>
> No. 140-series numbers on Bolna are provisioned through Vobiz, which requires a DLT registration on the **TATA Teleservices DLT portal**. A DLT registration with another operator, such as Airtel, cannot be reused, so you need a separate Principal Entity registration on the TATA Teleservices portal. It involves Digital KYC, a signed Letter of Authorization (LOA), and a **₹5,900** registration fee. See [How to get 140 & 160-series phone numbers in India](https://www.bolna.ai/docs/obtaining-regulated-phone-numbers.md) for the full process.

> [accordion] I have my own Twilio account. Can I connect and use it with Bolna Voice AI agents?
>
> Absolutely. Bolna integrates seamlessly with third-party telephony providers like [Twilio](https://www.bolna.ai/docs/twilio/connect-provider.md) and [Plivo](https://www.bolna.ai/docs/plivo/connect-provider.md), allowing you to use your own account and phone numbers.

> [accordion] Does Bolna support SIP connectivity?
>
> Yes. You can [bring your own SIP trunk](https://www.bolna.ai/docs/sip-trunking/overview) to Bolna and use your existing SIP carrier and phone numbers for inbound and outbound calls. See [Connect your carrier](https://www.bolna.ai/docs/sip-trunking/connect-carrier.md) to get started.
>
> You can also use [Twilio](https://www.bolna.ai/docs/twilio/connect-provider.md), [Plivo](https://www.bolna.ai/docs/plivo/connect-provider.md), [Exotel](https://www.bolna.ai/docs/exotel/connect-provider.md) or [Vobiz](https://www.bolna.ai/docs/vobiz/connect-provider.md) for telephony.

## Account, team and deployment

> [accordion] Can I add my team members to collaborate?
>
> Yes. The platform supports shared access where you can add your team (developers, operators, analysts, etc.) to collaborate within the Bolna dashboard. APIs also allow scoped access through sub‑accounts.

> [accordion] Can I create multiple sub-accounts?
>
> Yes. Bolna supports multiple sub-accounts, designed for enterprise-level teams to isolate projects, billing, and permissions—fully manageable via the API.

> [accordion] Do you support on-premise deployments?
>
> Yes - Bolna AI supports on-premise deployments.
>
> You can run the complete Bolna platform on your own infrastructure (e.g., private cloud or on-premise servers) instead of the hosted Bolna service.
>
> > [!TIP]
> >
> > On-premise is available only for enterprise customers. Please reach out to us at [enterprise@bolna.ai](mailto:enterprise@bolna.ai) or schedule a call [https://www.bolna.ai/book-demo](https://www.bolna.ai/book-demo) for more information.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
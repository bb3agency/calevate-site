> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Deploy your voice agent

> Put a Bolna Voice AI agent in front of callers: get phone numbers, place outbound and batch calls, answer inbound calls, connect telephony, or embed web calls.

Once your agent is configured, choose how people reach it. Most teams start with a Bolna phone number and outbound calls, then add inbound calling, batch campaigns, or their own telephony as they scale.

## Get a phone number

> [card] [Buy a number](https://www.bolna.ai/docs/buying-phone-numbers)
>
> Purchase a US or Indian number from the dashboard and attach it to an agent.

> [card] [140 & 160-series](https://www.bolna.ai/docs/obtaining-regulated-phone-numbers.md)
>
> Get regulated series numbers for promotional and transactional calling in India.

> [card] [Truecaller verification](https://www.bolna.ai/docs/truecaller-verification.md)
>
> Show your business name and logo to the people you call.

Before buying numbers on Bolna, submit a one-time [compliance application](https://www.bolna.ai/docs/compliance-application/introduction). See the documents required and [how to submit them](https://www.bolna.ai/docs/compliance-application/how-to-submit-guide.md).

## Make and receive calls

> [card] [Outbound calls](https://www.bolna.ai/docs/outbound/making-calls)
>
> Place a single call from the dashboard or `POST /call`.

> [card] [Batch calls](https://www.bolna.ai/docs/outbound/batch-calling.md)
>
> Upload a CSV and schedule a calling campaign.

> [card] [Workflows (beta)](https://www.bolna.ai/docs/workflows/introduction)
>
> Run multi-step sequences such as call, retry, then follow up on WhatsApp, over a contact list as a campaign.

> [card] [Inbound calls](https://www.bolna.ai/docs/inbound/receiving-calls)
>
> Link a number to an agent so it answers every incoming call.

> [card] [Web calls](https://www.bolna.ai/docs/developer-resources/sdks/web-call)
>
> Let users talk to your agent from the browser over WebRTC. See the [starter templates](https://www.bolna.ai/docs/developer-resources/sdks/web-call-templates.md) and [SDK reference](https://www.bolna.ai/docs/developer-resources/sdks/web-call-api.md).

New to calling? Follow the [inbound quickstart](https://www.bolna.ai/docs/quickstarts/inbound.md) or the [batch calling API quickstart](https://www.bolna.ai/docs/quickstarts/batch.md). Inbound agents can also [route callers through an IVR](https://www.bolna.ai/docs/inbound/ivr.md), [identify callers](https://www.bolna.ai/docs/customizations/identify-incoming-callers.md) and [block unwanted numbers](https://www.bolna.ai/docs/customizations/block-incoming-callers.md).

Keep campaigns healthy with [auto-retry](https://www.bolna.ai/docs/outbound/auto-retry.md) for calls that did not connect and [calling guardrails](https://www.bolna.ai/docs/outbound/calling-guardrails.md) to restrict calls to allowed hours. During a call you can [hang up programmatically](https://www.bolna.ai/docs/outbound/hangup-calls.md) or collect [keypad input](https://www.bolna.ai/docs/inbound/dtmf.md).

## Connect your own telephony

Use your existing carrier account instead of a Bolna number. See [telephony setup](https://www.bolna.ai/docs/supported-telephony-providers) to compare the options.

> [card] [Twilio](https://www.bolna.ai/docs/twilio)
>
> Connect your Twilio account.

> [card] [Plivo](https://www.bolna.ai/docs/plivo)
>
> Connect your Plivo account.

> [card] [Exotel](https://www.bolna.ai/docs/exotel)
>
> Connect your Exotel account.

> [card] [Vobiz](https://www.bolna.ai/docs/vobiz)
>
> Connect your Vobiz account.

> [card] [SIP trunk](https://www.bolna.ai/docs/sip-trunking/overview)
>
> Bring your own SIP carrier.

For a SIP trunk, start with [Connect your carrier](https://www.bolna.ai/docs/sip-trunking/connect-carrier.md), then [assign an agent to a number](https://www.bolna.ai/docs/sip-trunking/inbound-calls.md) or [place outbound calls](https://www.bolna.ai/docs/sip-trunking/outbound-calls.md) on it.

## Before you go live

Work through the [launch checklist](https://www.bolna.ai/docs/production/readiness-checklist) and [test your agent](https://www.bolna.ai/docs/production/test-before-calling-customers.md) before it calls real customers.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
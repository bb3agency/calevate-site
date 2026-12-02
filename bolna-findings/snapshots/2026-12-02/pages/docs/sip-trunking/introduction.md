> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Bring your own SIP trunk to Bolna voice AI

> Connect your own SIP trunk to Bolna and use your existing telephony relationships and phone numbers for AI-powered inbound and outbound voice calls.

> [!WARNING]
>
> **Legacy SIP trunks (deprecated).** This page covers legacy SIP trunks: the `sip-trunk` telephony provider and the `/sip-trunks` API. Existing legacy trunks keep working. For new setups, use [SIP trunks](https://www.bolna.ai/docs/sip-trunking/overview). To move an existing trunk, see [Migrate to SIP trunks](https://www.bolna.ai/docs/migrating-to-sip-trunks/overview.md).

## What is bring your own telephony (BYOT)?

Bring Your Own Telephony (BYOT) lets you connect any standards-compliant SIP trunk to the Bolna platform. Instead of using Bolna's built-in telephony providers (Twilio, Plivo, etc.), you can use your existing SIP trunk provider, your own phone numbers, and your own calling rates.

Once connected, Bolna can:

* **Receive inbound calls** on your DID numbers and route them to AI agents
* **Place outbound calls** from your DID numbers using your trunk's minutes and rates

Learn more about [supported telephony providers](https://www.bolna.ai/docs/supported-telephony-providers).

## How to get started with your SIP trunk

> [card] [Set up your SIP trunk](https://www.bolna.ai/docs/sip-trunking/byot-setup)
>
> Configure your SIP provider and create a trunk on Bolna

> [card] [Make outbound calls](https://www.bolna.ai/docs/sip-trunking/byot-outbound-calls.md)
>
> Place outbound calls through your SIP trunk

> [card] [Receive inbound calls](https://www.bolna.ai/docs/sip-trunking/byot-inbound-calls.md)
>
> Route incoming calls to your Bolna AI agents

> [card] [SIP trunk API reference](https://www.bolna.ai/docs/api-reference/sip-trunks/overview)
>
> Full API reference for managing SIP trunks

## Supported authentication methods

| Method | How it works |
| - | - |
| `userpass` | Bolna authenticates to your SIP trunk using a username and password (SIP REGISTER or INVITE auth). |
| `ip-based` | Your SIP trunk identifies Bolna by source IP address; no username/password required. You must whitelist Bolna's IP on your trunk. |

## Why bring your own SIP trunk?

* **Use existing relationships**: Keep your current SIP provider and phone numbers
* **Cost control**: Use your own negotiated rates and minutes
* **Provider flexibility**: Works with any standards-compliant SIP trunk (Twilio Elastic SIP, Plivo, Zadarma, Telnyx, Vonage, DIDWW, and more)
* **Number portability**: No need to port numbers to a new provider

> [!NOTE]
>
> **Media encryption (SRTP via SDES) is supported on TLS trunks.** By default, BYOT trunks use plain RTP and that works on every transport. To turn on SDES, set the transport to TLS and `media_encryption` to `sdes` -- see [SIP Trunk setup](https://www.bolna.ai/docs/sip-trunking/byot-setup#prerequisites) for details. Your carrier must also be configured for SRTP.

## Next steps

Ready to connect your SIP trunk? Start with the [setup guide](https://www.bolna.ai/docs/sip-trunking/byot-setup) to configure your provider and create a trunk on Bolna.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Explore telephony integrations with Bolna voice AI

> Review the telephony providers compatible with Bolna agents, including Twilio and Plivo. Integrate seamlessly to initiate inbound and outbound Voice AI calls.

## What telephony providers does Bolna support?

Bolna Voice AI integrates with leading telephony providers to enable inbound and outbound voice calls for your AI agents, and with WhatsApp to answer the voice calls customers place to your WhatsApp Business number.

## Supported use cases

You can create your agents on Bolna and use them to initiate calls for a variety of use-cases:

* 24x7 AI Front desk
* Automated scheduling
* Lead qualifications
* Recruitments
* Customer support
* Sales and outreach
* And many more

## How to set up telephony for your Bolna agents

We have the following telephony integrations available for **inbound** calls. All of them except WhatsApp also make **outbound** calls:

| Provider | Supported Countries | Inbound | Outbound | Bring Your Own Account |
| - | - | - | - | - |
| [Plivo](https://www.bolna.ai/docs/plivo) | India | ✅ Yes | ✅ Yes | ✅ Yes |
| [Exotel](https://www.bolna.ai/docs/exotel) | India | ✅ Yes | ✅ Yes | ✅ Yes |
| [Vobiz](https://www.bolna.ai/docs/vobiz) | India | ✅ Yes | ✅ Yes | ✅ Yes |
| [Twilio](https://www.bolna.ai/docs/twilio) | United States, United Kingdom, Singapore, Australia, etc. | ✅ Yes | ✅ Yes | ✅ Yes |
| [Your Own SIP Trunk](https://www.bolna.ai/docs/sip-trunking/overview) | Any (depends on your SIP carrier) | ✅ Yes | ✅ Yes | ✅ Yes |
| [WhatsApp](https://www.bolna.ai/docs/whatsapp.md) (Beta) | Where Meta offers WhatsApp Business Calling | ✅ Yes | ❌ No | ✅ Yes |

In the API, an agent on a SIP trunk uses the telephony provider `trunk`. `sip-trunk` is the provider for Legacy SIP trunks (deprecated).

## What's the difference between Twilio, Plivo, Vobiz & Exotel ?

All above telephony providers except WhatsApp support inbound and outbound calls with Bolna agents. Choose based on your requirements:

* **Twilio**: if you're making or receiving calls outside India
* **Plivo**: if you're making or receiving calls within India
* **Vobiz**: if you're making or receiving calls within India
* **Exotel**: if you're making or receiving calls within India
* **[Your Own SIP Trunk (BYOT)](https://www.bolna.ai/docs/sip-trunking/overview)**: if you want to use your existing SIP carrier, phone numbers, and rates with Bolna. Plivo, Telnyx, Twilio, Exotel, Vobiz, Vonage and any standards-based SIP carrier work.
* **[WhatsApp](https://www.bolna.ai/docs/whatsapp.md)**: if you want your agent to answer WhatsApp voice calls placed to your WhatsApp Business number (inbound only, no telephony provider account needed)

## Next steps

Ready to set up telephony? [Connect your Twilio account](https://www.bolna.ai/docs/twilio) or [set up Plivo integration](https://www.bolna.ai/docs/plivo). Already have a SIP carrier? [Connect it over a SIP trunk](https://www.bolna.ai/docs/sip-trunking/connect-carrier.md) to use your existing numbers. Need phone numbers? Learn how to [purchase dedicated phone numbers](https://www.bolna.ai/docs/buying-phone-numbers) directly from Bolna or [make your first outbound call](https://www.bolna.ai/docs/outbound/making-calls).


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# SIP trunks: connect your own carrier to Bolna

> Connect your own SIP carrier to Bolna with a SIP trunk, then answer and place AI agent calls on your own numbers at your own carrier rates.

A SIP trunk connects the carrier you already use to Bolna. Your numbers stay with your carrier, your carrier bills you for the minutes, and Bolna's agents answer the calls that arrive on those numbers and place calls from them.

You configure each direction once:

* **Inbound.** Your carrier sends calls for your numbers to Bolna's SIP edge. Bolna accepts a call only from the carrier IP addresses you list on the trunk, then hands it to the agent assigned to the number that was called.
* **Outbound.** Bolna sends calls to your carrier's gateway, presenting one of your trunk numbers as the caller ID. Your carrier authenticates Bolna by its IP address, by a username and password it issued to you, or both.

## How a call flows

```mermaid theme={"system"}
sequenceDiagram
    participant Carrier as Your carrier
    participant Edge as Bolna SIP edge (trunk.bolna.ai)
    participant Agent as Bolna agent
    Carrier->>Edge: INVITE for one of your numbers
    Note over Edge: Source IP is on the trunk's carrier IPs?<br/>Called number is on the trunk?
    Edge->>Agent: Call handed to the number's agent
    Agent-->>Carrier: Two-way audio, relayed through the edge
    Agent->>Edge: Outbound call (POST /call)
    Edge->>Carrier: INVITE to your gateway, caller ID = your trunk number
```

Signalling and audio both pass through Bolna's edge. Your carrier never needs to reach Bolna's internal media servers, so the addresses below are the only ones to configure.

| | Value |
| - | - |
| Point your numbers at (inbound) | `sip:trunk.bolna.ai:5060` |
| Transport | UDP or TCP on port `5060` |
| Bolna IPs to allowlist at your carrier | `15.252.21.46` and `13.206.230.198` |
| Audio (RTP) | UDP `30000`-`40000`, to and from `15.252.21.46` |
| Codecs | G.711 μ-law (`PCMU`) and A-law (`PCMA`) |
| DTMF | RFC 2833 telephone events |

> [!NOTE]
>
> Allowlist both Bolna IPs now. `13.206.230.198` is reserved for a second edge, and listing it today means no carrier change when it starts carrying calls. The dashboard shows these values on every trunk, and [`GET /trunk/pop`](https://www.bolna.ai/docs/api-reference/trunks/connection_details) returns them.

## Supported carriers

Any carrier that speaks standard SIP over UDP or TCP works. The dashboard has presets for **Plivo**, **Telnyx**, **Twilio**, **Exotel**, **Vobiz** and **Vonage**, plus **Custom** for any other carrier. A preset fills in the carrier's gateway, port and transport where they are the same for every account, and shows a short checklist of what to set in that carrier's console. The Plivo and Exotel presets also prefill the signalling IPs those carriers publish.

[Carrier guides](https://www.bolna.ai/docs/sip-trunking/carriers) lists the preset to pick for each carrier, and step-by-step guides cover [Acefone](https://www.bolna.ai/docs/sip-trunking/acefone.md), [Airtel](https://www.bolna.ai/docs/sip-trunking/airtel.md), [Plivo](https://www.bolna.ai/docs/sip-trunking/plivo.md), [Telnyx](https://www.bolna.ai/docs/sip-trunking/telnyx.md), [Twilio](https://www.bolna.ai/docs/sip-trunking/twilio.md), [Vobiz](https://www.bolna.ai/docs/sip-trunking/vobiz.md) and [VoiceLink](https://www.bolna.ai/docs/sip-trunking/voicelink.md).

## Using SIP trunks in India

To run Bolna agents on Indian numbers from your own carrier, connect the carrier with one of these. Enter Indian numbers on the trunk in E.164 format, for example `+91XXXXXXXXXX`.

| Carrier | How to connect | Notes |
| - | - | - |
| [Airtel](https://www.bolna.ai/docs/sip-trunking/airtel.md) | **Custom** trunk | Airtel does not publish its SIP trunk settings, so your Airtel Business account team sets up their side. |
| Exotel | **Exotel** preset | The preset fills in the gateway and prefills Exotel's signalling IPs. Follow [Connect your carrier](https://www.bolna.ai/docs/sip-trunking/connect-carrier.md). |
| [Plivo](https://www.bolna.ai/docs/sip-trunking/plivo.md) | **Plivo** preset | For calls to or from Indian numbers, Plivo requires an account in its India data region. |
| [Vobiz](https://www.bolna.ai/docs/sip-trunking/vobiz.md) | **Vobiz** preset | Create an inbound and an outbound trunk in the Vobiz Console, then one trunk in Bolna. |
| [Acefone](https://www.bolna.ai/docs/sip-trunking/acefone.md) | **Custom** trunk | Acefone support sets up their side. |
| [VoiceLink](https://www.bolna.ai/docs/sip-trunking/voicelink.md) | **Custom** trunk | VoiceLink's documentation portal may not load from outside India. |

For commercial or telemarketing calls in India, TRAI guidelines require regulated numbers registered on the DLT platform: 140-series for telemarketing and promotional calls, and 160-series for transactional and service calls. See [How to get 140 & 160-series phone numbers in India](https://www.bolna.ai/docs/obtaining-regulated-phone-numbers.md) for registration and the documents you need.

Building an agent for Hindi-speaking callers? See [Build a Hindi voice agent](https://www.bolna.ai/docs/customizations/hindi-voice-agent.md).

## Limits

| | Limit |
| - | - |
| Channels (simultaneous calls) per trunk | 1 to 1,000, default 10. Inbound, outbound, transfer and test calls all count. |
| Gateways per trunk | 8 |
| Carrier IPs per trunk | 32 IPv4 addresses or ranges, each `/16` or narrower and public |
| Numbers | Each number can be on one trunk at a time, across all of Bolna |
| Inbound SIP headers passed to the agent | `P-Asserted-Identity`, `Diversion`, `Call-ID` and up to 20 custom `X-` headers |
| Transport | UDP or TCP |
| Codecs | `PCMU` and `PCMA` only |
| Call setup | The INVITE must carry an SDP offer. Delayed offer is refused. |

When every channel is in use, a new inbound call is refused with a `486` response, and a new outbound call waits in the queue until a channel frees up. See [Troubleshooting](https://www.bolna.ai/docs/sip-trunking/troubleshooting.md) for every SIP response Bolna can send.

A trunk belongs to your account, which is your organization if you are in one, or to a sub-account when you create it with that sub-account's API key. Its numbers can only be assigned to agents in the same scope. Organization members can view trunks; owners and admins can change them.

## Get started

> [card] [Connect your carrier](https://www.bolna.ai/docs/sip-trunking/connect-carrier.md)
>
> Create a trunk, give your carrier Bolna's values, add numbers and place a test call.

> [card] [Carrier guides](https://www.bolna.ai/docs/sip-trunking/carriers)
>
> The preset to pick for your carrier, with step-by-step guides for Plivo, Twilio, Airtel and more.

> [card] [Receive inbound calls](https://www.bolna.ai/docs/sip-trunking/inbound-calls.md)
>
> Assign agents to your numbers and read caller details in the prompt.

> [card] [Make outbound calls](https://www.bolna.ai/docs/sip-trunking/outbound-calls.md)
>
> Switch an agent to the trunk and call from your own numbers.

> [card] [SIP headers](https://www.bolna.ai/docs/sip-trunking/sip-headers.md)
>
> Read carrier headers on inbound calls and send your own on outbound calls.

> [card] [Call transfer](https://www.bolna.ai/docs/sip-trunking/call-transfer.md)
>
> Hand a live trunk call to a person through the same trunk.

> [card] [Troubleshooting](https://www.bolna.ai/docs/sip-trunking/troubleshooting.md)
>
> SIP responses, audio problems and failed calls.

> [!NOTE]
>
> Already on a legacy SIP trunk? Those trunks keep working. See [Migrate to SIP trunks](https://www.bolna.ai/docs/migrating-to-sip-trunks/overview.md) for what changes and how to move.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
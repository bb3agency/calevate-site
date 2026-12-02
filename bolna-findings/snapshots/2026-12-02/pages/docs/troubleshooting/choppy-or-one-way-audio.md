> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Audio is choppy, robotic, or only one side can hear

> Diagnose choppy, robotic or one-way audio on Bolna Voice AI calls across buffer size, telephony provider and SIP trunk configuration.

Audio faults are almost always carrier or transport problems, not agent configuration. Establish which of the three symptoms you have before changing settings.

## First, classify the symptom

| Symptom | Most likely cause |
| - | - |
| Agent audio stutters or drops syllables | Buffer size too low, or packet loss on the carrier leg |
| Agent sounds robotic or metallic throughout | Voice model or codec, not the network |
| Caller hears the agent but the agent hears nothing (or vice versa) | One-way media — SIP or NAT configuration |
| Audio is fine on some calls and bad on others, in one region | Carrier routing for that region |

***

## Choppy or stuttering agent audio

**1. Raise buffer size**

On the [Languages tab](https://www.bolna.ai/docs/agent-setup/audio-tab.md), increase **Buffer Size**. Values between **150 and 250** work for real-time conversation; lower values start playback sooner but break up under any jitter.

**2. Check whether it correlates with a provider**

Compare recent calls in [Call history](https://www.bolna.ai/docs/agent-setup/call-history). If choppiness clusters on one telephony provider or one destination country, it is a carrier issue — see [Choose a telephony setup](https://www.bolna.ai/docs/supported-telephony-providers).

**3. Try a lower-latency voice model**

Heavier TTS models are more sensitive to timing. A turbo or low-latency model from the same provider usually removes the stutter.

> [!WARNING]
>
> Raising buffer size trades delay for smoothness. If callers then complain the agent is slow to reply, you have moved the problem — see [Responses feel slow](https://www.bolna.ai/docs/concepts/latency).

***

## One-way audio

One-way audio on a **bring-your-own-trunk** setup is nearly always media negotiation. Work through:

**1. Check your carrier's settings against the trunk**

Compare your carrier's settings with the values on the trunk's **Overview** tab in the dashboard, also returned by `GET /trunk/pop`: the address your numbers point at, the Bolna IPs your carrier must allowlist, and the media port range. See [Connect your carrier](https://www.bolna.ai/docs/sip-trunking/connect-carrier.md). For Legacy SIP trunks (deprecated), re-check the trunk against [Set up and register your trunk](https://www.bolna.ai/docs/sip-trunking/byot-setup).

**2. Confirm media is allowed in both directions**

Firewalls that permit SIP signalling but not RTP produce exactly this symptom. Open the media ports your SBC uses, in both directions. On a SIP trunk, Bolna sends and receives RTP over UDP on the media port range shown on the trunk's Overview tab, so allow it between your carrier or SBC and Bolna's IPs.

**3. Check codec overlap**

If the two sides share no codec, the call can connect and stay silent. SIP trunks use PCMU and PCMA (G.711) only, so make sure your carrier offers at least one of the codecs set on the trunk.

**4. Run the trunk's echo test**

On the trunk's **Activity** tab, **Test outbound** calls a phone of yours and **Test inbound** answers when you dial one of the trunk's numbers. Both play your voice back about a second later, with no agent involved, so hearing yourself means media flows both ways. See [Troubleshoot SIP trunks](https://www.bolna.ai/docs/sip-trunking/troubleshooting.md).

**5. Test the same agent on a Bolna-managed number**

If audio is clean there, the agent is fine and the trunk is the variable. See [Place calls on a SIP trunk](https://www.bolna.ai/docs/sip-trunking/outbound-calls.md) and [Receive calls on a SIP trunk](https://www.bolna.ai/docs/sip-trunking/inbound-calls.md).

***

## Background noise, not audio faults

If callers complain the agent's line "sounds noisy", check whether **ambient noise** is enabled on the [Call tab](https://www.bolna.ai/docs/agent-setup/call-tab.md) — it plays a background track deliberately, and is available on Plivo and Vobiz telephony and on SIP trunks. Set it to **None** to remove it.

***

## What to collect before contacting support

* The `execution_id` of two bad calls and one good one
* The telephony provider and destination country
* Whether the fault is inbound, outbound, or both
* For SIP trunks, a SIP trace covering the failing call

Then reach out through [Get help](https://www.bolna.ai/docs/getting-help.md).


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
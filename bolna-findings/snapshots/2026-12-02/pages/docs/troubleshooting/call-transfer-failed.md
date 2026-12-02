> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# The call transfer did not work

> Fix Bolna call transfers that never fire, fail to connect or drop the caller: tool descriptions, destination format, SIP URI support and provider limits.

Split the problem in two before changing anything: did the **agent try** to transfer, or did the **transfer fail**? The transcript in [Call history](https://www.bolna.ai/docs/agent-setup/call-history) answers this — if the pre-tool message ("I'll transfer you now") was spoken, the tool fired.

## The agent never tried to transfer

**1. Sharpen the tool description**

The **Description (Prompt)** on the transfer tool is what the LLM matches against. Vague text produces missed transfers. Be explicit: *"Transfer when the caller asks for a human, a manager, or the sales team, or when they are angry."* See [Transfer a call to a human](https://www.bolna.ai/docs/tool-calling/transfer-calls.md).

**2. Confirm the tool is attached to this agent**

Tools are configured per agent on the [Tools tab](https://www.bolna.ai/docs/agent-setup/tools-tab.md). An agent copied before the tool was added will not have it.

**3. Check the prompt is not fighting the tool**

A system prompt instructing the agent to "always resolve the query yourself" will suppress transfers. Say when to hand off, not only when to help.

## The transfer fired but the call did not connect

**1. Check the destination format**

A phone number must be in international format — `+19876543210`. A national-format number is the most common failure.

**2. If transferring to a SIP URI, check the provider**

SIP-URI transfer (`sip:1234@sbc.example.com`) is supported on **Plivo** telephony and on [SIP trunks](https://www.bolna.ai/docs/sip-trunking/overview). On a SIP trunk the URI must use `sip:` and its host must be one of the trunk's gateway hosts; any other host is refused. On other telephony providers a transfer tool with a SIP destination does not fire, and the agent dashboard marks the tool accordingly. See [Transfer to a SIP trunk](https://www.bolna.ai/docs/tool-calling/transfer-calls.md#transfer-to-a-sip-trunk).

**3. On a SIP trunk, check channels and your carrier**

A transfer on a SIP trunk call is dialled through your carrier on a second channel of the same trunk. It is refused when the trunk has no free channel, so raise the trunk's channel count if transfers fail at busy times, and confirm your carrier accepts outbound calls to the destination. If the target is busy or does not answer in time (30 seconds by default), the call ends. See [Transfer calls on a SIP trunk](https://www.bolna.ai/docs/sip-trunking/call-transfer.md).

**4. Verify the destination can actually receive the call**

Call the destination number directly from an ordinary phone. A number that is out of hours, unregistered, or blocked by the carrier fails the same way regardless of Bolna.

**5. Read the transfer leg's termination reason**

`transfer_call_data.termination_reason` on the execution says how the transfer leg ended, for example `busy`, `declined` or `network_error`. See [Termination reasons](https://www.bolna.ai/docs/post-call/termination-reasons.md), and [Hangup codes](https://www.bolna.ai/docs/post-call/list-phone-call-hangup-status.md) for the transfer leg's hangup fields.

***

## The caller heard silence during the transfer

Set a **pre-tool message** on the transfer tool so the agent explains what is happening, and add one per language for multilingual agents. Transfers take a few seconds to bridge; without a message, callers hang up first. On a SIP trunk call the caller hears ringback while the target rings.

***

## Getting the transfer reason into your systems

Use the **pre-call webhook** on the transfer tool to notify your own URL *before* the transfer bridges, and custom **SIP headers** to carry context onto the outgoing INVITE for your trunk to route on. Both are documented in [Transfer a call to a human](https://www.bolna.ai/docs/tool-calling/transfer-calls.md).

***

## Next steps

> [card] [Transfer a call to a human](https://www.bolna.ai/docs/tool-calling/transfer-calls.md)
>
> Full configuration

> [card] [Hangup codes](https://www.bolna.ai/docs/post-call/list-phone-call-hangup-status.md)
>
> Why the leg failed

> [card] [Connect tools and APIs](https://www.bolna.ai/docs/agent-setup/tools-tab.md)
>
> Where tools are attached


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
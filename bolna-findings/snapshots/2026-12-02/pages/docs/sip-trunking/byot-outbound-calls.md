> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Make outbound calls via your SIP trunk

> Place outbound calls from your own SIP trunk phone numbers using Bolna AI agents. Configure your agent and start calling through your trunk.

> [!WARNING]
>
> **Legacy SIP trunks (deprecated).** This page covers legacy SIP trunks: the `sip-trunk` telephony provider and the `/sip-trunks` API. Existing legacy trunks keep working. For new setups, use [SIP trunks](https://www.bolna.ai/docs/sip-trunking/overview). To move an existing trunk, see [Migrate to SIP trunks](https://www.bolna.ai/docs/migrating-to-sip-trunks/overview.md).

## How outbound calls work with BYOT

Outbound calls from your SIP trunk are placed via the standard Bolna call API. Bolna looks up the `from_number`, resolves the associated trunk and gateway, and places the call via Asterisk's PJSIP channel driver using your trunk's credentials.

## Prerequisites

Before making outbound calls, ensure:

1. You have [created a SIP trunk](https://www.bolna.ai/docs/sip-trunking/byot-setup) on Bolna
2. You have [added your phone numbers](https://www.bolna.ai/docs/sip-trunking/byot-setup#add-phone-numbers-to-your-trunk) to the trunk
3. `is_active` is `true` on the trunk
4. You have a Bolna agent created

## Step 1. Configure the agent's telephony provider

Set `telephony_provider` to `"sip-trunk"` in your agent's configuration. This tells Bolna to route outbound calls through your SIP trunk and use ulaw audio encoding.

```bash theme={"system"}
curl -X PATCH https://api.bolna.ai/v2/agent/{agent_id} \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{
    "agent_config": {
      "telephony_provider": "sip-trunk"
    }
  }'
```

## Step 2. Place an outbound call

Use the standard [call API](https://www.bolna.ai/docs/api-reference/calls/make.md), specifying the `from_number` as a DID registered on your trunk:

```bash request theme={"system"}
curl -X POST https://api.bolna.ai/call \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{
    "agent_id": "agt-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx",
    "recipient": {
      "phone_number": "+918800001234",
      "name": "Rahul Sharma"
    },
    "from_number": "+919876543210"
  }'
```

> [!NOTE]
>
> The `from_number` must be a phone number you have registered on your SIP trunk. Bolna will use the trunk's gateway and credentials to place the call.

## Step 3. Verify call status

The call request returns an `execution_id`. Use it with the [Get Execution API](https://www.bolna.ai/docs/api-reference/executions/get_execution.md) to check the call's [status](https://www.bolna.ai/docs/post-call/list-phone-call-status.md):

```bash theme={"system"}
curl -X GET https://api.bolna.ai/executions/<execution-id> \
  -H "Authorization: Bearer <your-bolna-api-key>"
```

You can also set up [webhooks](https://www.bolna.ai/docs/post-call/polling-call-status-webhooks) to receive real-time status updates as the call progresses through different stages (ringing, answered, completed, etc.).

## Batch outbound calling

For high-volume outbound campaigns where you need to call many people automatically, Bolna supports batch calling through your SIP trunk. Use the [Batch API](https://www.bolna.ai/docs/api-reference/batches/create.md) to schedule and manage large call campaigns.

Key points for batch calling with SIP trunks:

* Ensure the agent's `telephony_provider` is set to `"sip-trunk"` as described in Step 1
* Each call in the batch should use a `from_number` that is registered on your trunk
* Monitor concurrency limits, which depend on your SIP trunk provider's capacity and plan

For detailed batch calling instructions, see the [Batch Calling guide](https://www.bolna.ai/docs/outbound/batch-calling.md).

## Troubleshooting outbound calls

If outbound calls are failing or not being placed:

1. Confirm `is_active` is `true` on the trunk
2. Confirm the `from_number` used in the call request is registered on the trunk
3. Confirm the gateway address and credentials are correct -- check your provider portal for authentication errors
4. For `ip-based` trunks, ensure `13.200.45.61` is in your provider's IP whitelist
5. Confirm `outbound_leading_plus_enabled` matches what your carrier expects (some carriers reject `+`, others require it)

### No audio / call connects but no voice

A common cause is an SRTP mismatch with your carrier. If the trunk has `media_encryption="sdes"` but the carrier has SRTP disabled (or vice versa), the SIP call sets up but the media path never establishes. Either align both sides on SDES, or set `media_encryption="no"` and use UDP/TCP transport. See [SIP Trunk setup](https://www.bolna.ai/docs/sip-trunking/byot-setup#prerequisites) for details.

### Audio quality issues / one-way audio

* Ensure `rtp_symmetric` and `force_rport` are both `true` (the defaults)
* Confirm your SIP provider's RTP IP ranges are reachable from `13.200.45.61`
* Verify `allow` includes `ulaw`
* Avoid enabling `direct_media` unless explicitly advised by Bolna support

## Next steps

* [Set up inbound calls](https://www.bolna.ai/docs/sip-trunking/byot-inbound-calls.md) to receive calls on your SIP trunk numbers
* [Batch calling](https://www.bolna.ai/docs/outbound/batch-calling.md) for high-volume outbound campaigns
* [Monitor call status](https://www.bolna.ai/docs/post-call/list-phone-call-status.md) and [call hangup statuses](https://www.bolna.ai/docs/post-call/list-phone-call-hangup-status.md)


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
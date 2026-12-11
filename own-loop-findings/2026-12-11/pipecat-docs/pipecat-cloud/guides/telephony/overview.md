---
agent:
  instructions: Use this search API to find relevant content across this site with keywords or natural-language queries, instead of crawling individual pages. Results are returned in Markdown.
  endpoint: https://docs.pipecat.ai/.well-known/search?q={query}
  method: GET
  documentation: https://developers.cloudflare.com/ai-search/how-to/search-for-agents/
---

> ## Documentation Index
> Fetch the complete documentation index at: https://docs.pipecat.ai/llms.txt
> Use this file to discover all available pages before exploring further.

# Pipecat Cloud Telephony

> Connect telephony providers to Pipecat Cloud agents: Twilio, Telnyx, Plivo, Exotel WebSockets and Daily PSTN dial-in and dial-out.

Pipecat Cloud supports telephony through two broad approaches: **WebSocket streaming** from a telephony provider, or **Daily PSTN**. Pick the approach that matches how your phone numbers are provisioned and what call-control features you need.

## WebSocket Providers

Telephony providers stream real-time audio to and from your Pipecat Cloud agent over a WebSocket connection. Pipecat Cloud ships dedicated endpoints for the major providers, each with protocol validation for added reliability.

All provider integrations follow a common setup pattern:

1. Get your organization name with `pipecat cloud organizations list`.
2. Configure the provider's call flow to connect to `wss://{region}.api.pipecat.daily.co/ws/{provider}?serviceHost={agentName}.{organizationName}`.
3. Assign the configuration to your phone number.

> [card] [Twilio](https://docs.pipecat.ai/pipecat-cloud/guides/telephony/twilio-websocket.md)
>
> Connect Twilio numbers via Media Streams and a TwiML Bin.

> [card] [Telnyx](https://docs.pipecat.ai/pipecat-cloud/guides/telephony/telnyx-websocket.md)
>
> Connect Telnyx numbers via a TeXML Application.

> [card] [Plivo](https://docs.pipecat.ai/pipecat-cloud/guides/telephony/plivo-websocket.md)
>
> Connect Plivo numbers via XML responses from your own server.

> [card] [Exotel](https://docs.pipecat.ai/pipecat-cloud/guides/telephony/exotel-websocket.md)
>
> Connect Exotel numbers via an App Bazaar Voicebot flow.

## Custom Telephony Providers

If your provider isn't listed above, use the **generic WebSocket endpoint**. It relays messages directly without protocol validation, so your bot is responsible for parsing the provider's format.

> [card] [Generic WebSocket](https://docs.pipecat.ai/pipecat-cloud/guides/generic-websocket.md)
>
> Protocol-agnostic WebSocket endpoint for custom telephony providers and other
> integrations.

## Daily PSTN

Daily provisions phone numbers and delivers calls to your Pipecat Cloud agent through a Daily room — no WebSocket integration required. This approach uses WebRTC under the hood and supports advanced call-control features like transfers.

> [card] [Daily Dial-In](https://docs.pipecat.ai/pipecat-cloud/guides/telephony/daily-dial-in.md)
>
> Receive incoming PSTN calls on a Daily-provisioned number.

> [card] [Daily Dial-Out](https://docs.pipecat.ai/pipecat-cloud/guides/telephony/daily-dial-out.md)
>
> Have your agent place outbound PSTN calls.

## Common Topics

* **[Regional endpoints](https://docs.pipecat.ai/pipecat-cloud/guides/regions.md#regional-websocket-endpoints)**: Reduce latency by connecting to the region closest to your agent.
* **[WebSocket authentication](https://docs.pipecat.ai/pipecat-cloud/guides/websocket-authentication.md)**: Require HMAC tokens to prevent unauthorized connections to your agent.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
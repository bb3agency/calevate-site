---
title: Connect Applet for Agent handover
slug: exotel-agentstream/connect-applet-for-agent-handover
createdAt: 2026-08-07T08:17:42.579Z
---

Connect Applet: Configuration, Dynamic URL, and Escalation via Passthru for Agent handover

## Overview

You can configure the Connect applet's parameters in one of two ways:

![](https://images.archbee.com/SK2urIgCC2ml99YyqWOSl/3FlGiMpxcYj6jLMTa6pcv_.blob?format=webp)

1. **Flow Builder** — set parameters directly in the applet's UI.
2. **Dynamic URL** — control parameters at runtime via your own application endpoint.

Regardless of which method you choose, you must still configure the **transitions** (which applet runs next) while building the flow.

If you configure parameters dynamically, you set:

- A **Primary URL**, which handles the requests.
- An optional **Fallback URL**, contacted if something goes wrong with the Primary URL.

## Request (Exotel → Your Application)

If an application URL is set for the Connect applet, Exotel makes a **GET** request to that URL with call details as URL-encoded HTTP query parameters. Only some parameters may be passed, depending on where the Connect applet sits in the flow.

### Header

| **Header**     | **Description**                                                                                                      |
| -------------- | -------------------------------------------------------------------------------------------------------------------- |
| Exotel-Version | Version of Connect applet parameters against which your endpoint's response will be validated. Current version: 1.0. |

### Query Parameters

| **Parameter**    | **Description**                                                                                                                                                            |
| ---------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| CallSid          | Unique identifier of the call.                                                                                                                                             |
| CallFrom         | Outgoing call: number the call is made from. Incoming call: number the call is received from.                                                                              |
| CallTo           | Outgoing call: number being dialed out. Incoming call: number where the call landed.                                                                                       |
| Direction        | incoming or outbound-dial.                                                                                                                                                 |
| Created          | Timestamp when the call is created (yyyy-mm-dd hh\:mm\:ss).                                                                                                                |
| DialCallDuration | Seconds from when the call is triggered to when the second leg ends (including conversation time). Can be 0 depending on the previous applet and if there's no second leg. |
| StartTime        | Timestamp when the call started (yyyy-mm-dd hh\:mm\:ss).                                                                                                                   |
| EndTime          | Constant value 1970-01-01 05:30:00 (Unix epoch). Use the Call Details API a few minutes after the call ends to get accurate end time.                                      |
| CallType         | See table below.                                                                                                                                                           |
| DialWhomNumber   | Number of the agent who was dialed last.                                                                                                                                   |
| flow\_id         | Flow ID associated with the call.                                                                                                                                          |
| From             | Incoming call: caller's number. Outgoing call: number of the first leg.                                                                                                    |
| To               | Incoming call: the ExoPhone the call came into. Outgoing call: the number dialed.                                                                                          |
| CurrentTime      | Current server time (yyyy-mm-dd hh\:mm\:ss).                                                                                                                               |



**CallType values:**



| **Scenario**                         | **Value**     |
| ------------------------------------ | ------------- |
| IVR only, no Connect applet          | call-attempt  |
| Call conversation happened           | completed     |
| Client hung up during Connect applet | client-hangup |
| Connect applet, no agent picked up   | incomplete    |
| Went to voicemail applet             | voicemail     |

### Conditional Parameters

Passed only if certain conditions are met:



| **Parameter**  | **Description**                                                                                                                                                     |
| -------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| DialCallStatus | What happened on the second leg if the previous applet was "Connect". Values: completed, busy, no-answer, failed, canceled.                                         |
| digits         | Passed if a Gather or IVR applet preceded this one; equals the digits entered. Note: comes wrapped in double quotes (") — trim them to get the actual digits.       |
| CustomField    | If the call was initiated via API, the value passed as CustomField in that API call.                                                                                |
| RecordingUrl   | Populated if the previous applet was "voicemail"; contains the voicemail recording URL. There may be a delay before it's accessible, depending on recording length. |







## Response (Your Application → Exotel)

This is what Exotel expects back from your GET request. It decides how Connect executes during the call.

**Response header:** Content-Type: application/json

### Sample response

```json
{
  "fetch_after_attempt": false,
  "destination": {
    "numbers": ["+919812345678"]
  },
  "outgoing_phone_number": "+918047115777",
  "record": true,
  "recording_channels": "dual",
  "max_ringing_duration": 45,
  "max_conversation_duration": 3600,
  "music_on_hold": {
    "type": "operator_tone"
  },
  "start_call_playback": {
    "playback_to": "both",
    "type": "text",
    "value": "This text would be spoken out to the callee"
  }
}
```



### Response parameters

| **Parameter**               | **Mandatory/Optional**                | **Description**                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| --------------------------- | ------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| fetch\_after\_attempt       | Optional; default false               | Whether to re-fetch parameters (including destination numbers) after each unsuccessful dial attempt. false: dial happens based on the initial response only, no subsequent hits to the URL. true: Connect re-fetches parameters (hits the URL again) if a dial attempt fails. If two consecutive fetches return the exact same destination numbers, Exotel will not retry further even if this is true. Re-fetch request includes standard params plus \<connect> params from previous dial attempts; response format is the same as above. |
| destination                 | Mandatory                             | The destination(s) to dial. See sub-parameters below.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| destination.numbers         | —                                     | Array of E.164-format numbers to dial, in the order they appear. Example: "destination": \{"numbers": \["+622131921111", "+622131921112"]}.                                                                                                                                                                                                                                                                                                                                                                                                 |
| destination.trunk           | —                                     | Route the call to a SIP trunk instead of a number, e.g. "destination": \{"trunk": "trunk-2134"}. Used for SIP Transfer to agents/contact centers (see <u>Escalation via Passthru Applet</u> below).                                                                                                                                                                                                                                                                                                                                         |
| outgoing\_phone\_number     | Optional; default = incoming ExoPhone | ExoPhone to dial out from (E.164 format). Must exist in your account. Subject to telecom circle/region restrictions (e.g., outgoing ExoPhone in Delhi can't be used if the incoming ExoPhone is in Bangalore). Both legs' ExoPhones can be on the same server. If the ExoPhone isn't in your account or fails validation, Exotel falls back to using the same ExoPhone as the first leg. Consult Exotel support before using this.                                                                                                          |
| record                      | Optional; default false               | Whether to record the call.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| recording\_channels         | Optional; default single              | single or dual (caller and callee in separate channels).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| max\_ringing\_duration      | Optional; default 30                  | Ringing duration limit, in seconds. Can be increased up to 60.                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| max\_conversation\_duration | Optional; default 900 (15 min)        | Conversation duration limit, in seconds. Can be increased up to 4500 (75 min).                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| music\_on\_hold             | Optional; default default\_tone       | default\_tone (Exotel's default), operator\_tone (audio returned by the operator on the dialing channel as-is), or custom\_tone (audio URL provided in the response). Example: \{"type": "custom\_tone", "value": "\<audio\_url>"}.                                                                                                                                                                                                                                                                                                         |
| parallel\_ringing           | Optional                              | Dial all destination numbers simultaneously: \{"activate": true, "max\_parallel\_attempts": 5}. max\_parallel\_attempts range 1–10, default 5. Chargeable feature — confirm with your Account Manager or <u>hello\@exotel.in</u> before use.                                                                                                                                                                                                                                                                                                |
| dial\_passthru\_event\_url  | Optional                              | URL requested for dial start and dial end events.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| start\_call\_playback       | Optional                              | Play a recording or TTS to the called number. playback\_to: both or callee. type: audio\_url or text. Example: \{"playback\_to": "both", "type": "text", "value": "hello, this is a sample text"}. Audio file requirements: 8 kHz sample rate, 16-bit depth, 128 kbps bit rate, mono channel, .wav format. If reusing the same audio\_url filename, it will be cached by Exotel servers — use dynamic filenames if the audio content changes each time.                                                                                     |
| custom\_params              | Optional                              | Custom SIP headers passed with a trunk-routed call, e.g. "custom\_params": "param1=value1\&param2=value2". Up to 10 custom headers, max 800 bytes each(overall 4KB). Headers prefixed with Exotel- or Veeno- are platform-reserved.                                                                                                                                                                                                                                                                                                         |



All of the above can also be set via the dashboard if you configure the Connect applet through the Flow Builder instead of a Dynamic URL.

### Fallback URL triggers

The Fallback URL is called when:

- The Primary URL doesn't return HTTP 200 OK.
- The Primary URL doesn't respond within the timeout period (5 seconds).
- The Primary URL returns an invalid response:
  - Content-Type is not application/json.
  - Mandatory parameters are missing.
  - audio\_url / text isn't a valid HTTP/HTTPS URL returning 200.

## Transition to Next Applet

Set these transitions in the Flow Builder to decide what runs next:



| **Scenario**                     | **Behavior**                                                                                                                                                                                                                                         |
| -------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| After the call conversation ends | Triggered if a conversation occurred.                                                                                                                                                                                                                |
| If nobody answers                | Triggered if the number was dialed but no conversation occurred. Falls back to "We didn't dial anyone" if not set.                                                                                                                                   |
| We didn't dial anyone            | Triggered if no dial occurred at all, including: both Primary and Fallback URLs timed out or returned a non-2xx response; both URLs returned an invalid payload; the returned number was in an invalid format; or an empty destination was returned. |



## Notify or Escalate via Passthru Applet

Use the **Passthru Applet** to notify your contact center or escalate a call to an agent. Two modes are supported:

1. **Notification Mode** — the bot triggers a webhook via the <u>Passthru Applet</u>.
2. **Transfer Mode** — the bot requests a SIP Transfer to hand the call to an agent, by creating a trunk in Exotel and routing the Connect applet's destination to it (using destination.trunk, above).

### Setting up SIP Transfer

1. Follow the <u>SIP Trunking API Reference</u> to create a trunk for inbound calls.
2. Create a flow using the **Connect Applet** in App Bazaar.
3. In the **Dial Whom** field, use sip:\<TrunkID>.
4. For custom routing, use a **Dynamic URL** to fetch the destination URI and pass headers, as described above.

- Supports **up to 10 custom SIP headers**, e.g.,X-\*=value, X-param1=value1 (max 800 bytes each)- max 4000 bytes total)
- Headers prefixed with Exotel- or Veeno- are platform-reserved

**Connect Applet — Dynamic URL response example for SIP Transfer:**

```json
{
  "fetch_after_attempt": false,
  "destination": { "trunk": "trunk-2134" },
  "custom_params": "param1=value1&param2=value2",
  "record": true,
  "recording_channels": "dual"
}
```

### References

- <u>[Programmable Connect: Working with Connect Applet (Dynamic URL)](https://docs.exotel.com/voice-apis/programmable-connect-working-with-connect-applet-dynamic-url)</u>
- [Passthru Applet](https://docs.exotel.com/exotel-agentstream/passthru-applet)


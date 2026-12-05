> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Configure telephony, noise, and call timing for voice AI

> Set up telephony providers like Plivo and Twilio, noise cancellation, voicemail detection, DTMF input, inbound calls and outbound calling hours.

## What is the Calling tab?

The Calling Tab is where you configure how your agent handles phone calls. Set up your telephony provider, enable call features like noise cancellation and voicemail detection, turn on **Inbound Calling** for this agent, and restrict outbound calling hours.

> [!NOTE]
>
> Final call message and hangup timers moved to the [Engine Tab](https://www.bolna.ai/docs/agent-setup/engine-tab.md#final-call-message-%26-call-management).

![Calling Tab with a Call Configuration card showing Telephony Provider Plivo, Ambient Noise None, Noise Cancellation at 75, Voicemail Detection at 2.5, Keypad Input DTMF and Auto Reschedule toggles, an Inbound Calling card and an Outbound call timing restrictions card with an Allowed Time Window](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/getting-started/agent-setup/call-tab-full.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=ea676d3d2a32c1cdfe92ccd5bdf27e3a)

Calling Tab showing Call Configuration, Inbound Calling and Outbound call timing restrictions

***

## Configuration options

The settings below follow the order they appear in the **Call Configuration** card, top to bottom, followed by the Inbound Calling and Outbound call timing restrictions cards.

![Call Configuration card with Telephony Provider set to Plivo, an Ambient Noise dropdown, and Noise Cancellation, Voicemail Detection, Keypad Input DTMF and Auto Reschedule toggles](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/getting-started/agent-setup/call-telephony.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=fbfe8ad605a2e9fc0c394e27e81172c4)

Call Configuration card with the telephony provider and call feature toggles

***

### Telephony provider

Pick the provider this agent uses to place and receive phone calls: **Twilio**, **Plivo**, **Vobiz** or **Exotel**.

Once your account has a [SIP trunk](https://www.bolna.ai/docs/sip-trunking/overview), the **Telephony Provider** dropdown also lists **SIP Trunk**. If the account also has a Legacy SIP trunk (deprecated), that one is listed as **SIP Trunk (previous)**.

> [!TIP]
>
> Connect your own telephony provider in [Settings → Integrations](https://www.bolna.ai/docs/providers.md) for more control and cost savings.

***

### Ambient noise

Add background ambient noise to your calls for a more natural, human-like experience. Ambient noise is available for **Plivo** and **Vobiz** telephony providers and for [SIP trunks](https://www.bolna.ai/docs/sip-trunking/overview).

![Ambient Noise dropdown open next to the Telephony Provider field, listing None, office-ambience, call-center and coffee-shop, with add and preview buttons beside the dropdown](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/getting-started/agent-setup/call-ambient-noise.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=945f5f53a31c94d96a7f5f227a5f567e)

Ambient Noise dropdown listing the preset tracks

Bolna supports both **preset** and **custom** ambient noise tracks. Select a preset or upload your own custom track to use as background noise during calls.

#### Preset Tracks

Three preset tracks are available to all users out of the box:

| Track | Description |
| - | - |
| **office-ambience** | Subtle office background noise |
| **call-center** | Call center ambient sounds |
| **coffee-shop** | Background sounds of a coffee shop environment |

Set ambient noise to **None** to disable it (default).

#### Custom Tracks

Use the **+** button next to the dropdown to upload your own ambient noise track, and the play button to preview the selected track:

* **Supported formats**: `wav`, `mp3`
* **Maximum file size**: 10 MB
* You can upload, list, and delete your custom tracks from the dashboard or via the API
* Custom tracks are private to your account, while presets are available to everyone

> [!NOTE]
>
> Ambient noise is only supported with **Plivo** and **Vobiz** telephony providers and on SIP trunks.

***

### Noise cancellation

Filters background noise during the conversation, so the agent hears the caller more clearly in noisy places like streets, shops or offices.

* **Off by default.** Turning it on sets the level to **85%**.
* Drag the slider to set the level anywhere from **60%** to **100%**.

***

### Voicemail detection

Detects when a call is answered by a voicemail system or answering machine and disconnects the call automatically, so your agent doesn't speak to a recording.

* **Off by default.**
* On **Twilio**, you can also set how long Bolna waits to detect a machine: **2** to **10** seconds in 0.5-second steps (default **2.5** seconds). On other providers the duration field is shown but cannot be edited.

> [!NOTE]
>
> If real people are being disconnected, turn voicemail detection off for this agent. See [calls failing or dropping early](https://www.bolna.ai/docs/troubleshooting/calls-fail-or-drop-early.md).

***

### Keypad input (DTMF)

Lets the caller type digits on their phone keypad, such as an OTP, PIN or order number, and press **#** to submit. The digits reach the agent as text it can read and respond to.

* **Off by default.**
* Available with **Twilio**, **Plivo** and SIP trunks. The toggle is disabled for other providers.

> [!NOTE]
>
> Prompting tips and provider details are in the [DTMF (keypad input)](https://www.bolna.ai/docs/inbound/dtmf.md) guide.

***

### Auto reschedule

Calls the recipient back at the time they ask for. If someone on the call says something like "I'm busy now, call me tomorrow at 4 PM", Bolna schedules a new call to them at that time.

**Off by default.** This is a **Beta** feature and is still being improved.

**How it works:**

1. After the call ends, Bolna reads the transcript to find the date and time the recipient asked to be called back.
2. If a valid time is found, a new call is scheduled to the same phone number with the same agent, caller number and call details. It shows up with the `scheduled` status, and the original call's `rescheduled_at` field is set to the callback time.
3. If no callback time was discussed, nothing is scheduled.

**A callback is not scheduled when:**

* The recipient never spoke during the call
* The requested time is in the past or more than **14 days** away
* The requested time falls outside your allowed calling hours. The request is dropped, not moved to the nearest allowed time. See [in-call reschedule validation](https://www.bolna.ai/docs/outbound/calling-guardrails.md#in-call-reschedule-validation) for how the allowed hours are decided.

> [!NOTE]
>
> Auto reschedule is not the same as retrying unanswered calls. To redial calls that end as `no-answer`, `busy` or `failed`, use [Auto-retry](https://www.bolna.ai/docs/outbound/auto-retry.md).

***

### Inbound calling

Inbound settings live inside the Calling tab. Toggle on **Inbound Calling** to assign an inbound number to this agent, match callers against a database, and set spam limits.

![Inbound Calling section with Inbound number selector, Database for inbound phone numbers, and Spam Prevention Settings](https://mintcdn.com/bolna-54a2d4fe/qVTfW-uCbuCJNYsK/images/getting-started/agent-setup/inbound-tab.png?fit=max\&auto=format\&n=qVTfW-uCbuCJNYsK\&q=85\&s=926d372ef83b0b0d36d416c56c2fcb2d)

Inbound Calling section toggled on

| Setting | Description |
| - | - |
| **Inbound number** | Pick one of your [phone numbers](https://www.bolna.ai/docs/buying-phone-numbers) to route incoming calls to this agent |
| **Database for inbound phone numbers** | Match callers to a CSV, Google Sheet or API and preload their data |
| **Spam Prevention Settings** | Cap calls per phone number and maintain an always-allow list |

> [!NOTE]
>
> The full walkthrough is in [Inbound Calling settings](https://www.bolna.ai/docs/agent-setup/inbound-tab.md).

***

### Outbound call timing restrictions

Restrict outbound calls to a specific time window. This is **off by default**. Toggle it on to set an allowed calling window.

![Outbound call timing restrictions card with the toggle enabled and an Allowed Time Window with start and end time pickers](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/getting-started/agent-setup/call-outbound-restrictions.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=5288302c3717f3e49071a5ba77440122)

Outbound call timing restrictions toggled on with an allowed time window

| Field | Description |
| - | - |
| **Allowed Time Window** | Set a start and end time (e.g., 9:00 AM to 9:00 PM). Calls outside this window are automatically rescheduled to the next allowed time. |

The time window is validated against the **recipient's local timezone**, detected automatically from their phone number. For example, a 9 AM start means 9 AM in the recipient's timezone, not yours.

> [!WARNING]
>
> Many regions have laws restricting when you can make outbound calls. Enable timing restrictions to stay compliant with local regulations.

> [!NOTE]
>
> You can also configure call timing restrictions via the API and bypass them for urgent calls. See the full [Calling Guardrails](https://www.bolna.ai/docs/outbound/calling-guardrails.md) guide for details.

***

## Next steps

> [card] [Calling guardrails](https://www.bolna.ai/docs/outbound/calling-guardrails.md)
>
> Set allowed hours, bypass rules, and compliance

> [card] [Engine tab](https://www.bolna.ai/docs/agent-setup/engine-tab.md)
>
> Configure latency and interruptions

> [card] [Tools tab](https://www.bolna.ai/docs/agent-setup/tools-tab.md)
>
> Add function tools and APIs

> [card] [Telephony providers](https://www.bolna.ai/docs/providers.md)
>
> Connect Twilio, Plivo, or Exotel


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
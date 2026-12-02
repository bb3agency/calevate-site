> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Check calendar slots with Bolna and Cal.com

> Integrate Bolna Voice Agents with Cal.com to fetch real-time available calendar slots during live conversations to check appointment availability automatically.

## What is check calendar slots?

The **Check Calendar Slots** function lets your Voice AI agent query available appointment slots from Cal.com in real-time. When callers ask about availability, your agent instantly fetches open slots and presents options.

![Cal.com configuration modal for check\_availability\_of\_slots with a Description (Prompt) box, a Pre-tool message with an English language tab and an Add button, an API key (Cal.com) field, disabled Select Events and Choose Timezone dropdowns, and a Save configuration button](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/tool-calling/fetch_calendar_slots.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=f7a911adde3ff7ca8b40bcdc04554945)

Cal.com configuration for check\_availability\_of\_slots

***

## Configuration options

| Setting | Description |
| - | - |
| **Description (Prompt)** | When to check availability - e.g., *"Fetch available slots before booking an appointment"* |
| **Pre-tool message** | What the agent says while fetching - e.g., *"Just give me a moment, I'll be back with you."* Use the language tabs (**+ Add**) to write one message per language the agent speaks |
| **API Key** | Your [Cal.com API key](https://app.cal.com/settings/developer/api-keys) |
| **Select Events** | Choose event types from your Cal.com account (15 min, 30 min, etc.) |
| **Choose Timezone** | Timezone for accurate slot times |

> [!NOTE]
>
> **Select Events** and **Choose Timezone** dropdowns appear only after entering a valid Cal.com API key.

***

## How to set up

**1. Open Tools Tab**

Navigate to [Tools Tab](https://www.bolna.ai/docs/agent-setup/tools-tab.md) in your agent configuration.

**2. Add Calendar Availability**

Find **Calendar Availability** in the tool catalog and click **Add**.

**3. Enter API Key**

Paste your Cal.com API key. Event types will load automatically once validated.

**4. Select Event Type**

Choose which event to check - *15 min meeting*, *30 min meeting*, or your custom events.

**5. Set Timezone**

Match your Cal.com event timezone for accurate time communication.

**6. Write Description**

Add a clear trigger description - e.g., *"Check available slots when caller wants to schedule a meeting."*

**7. Save configuration**

Click **Save configuration**, then **Save agent** to persist the tool on the agent.

***

## Example conversation

> [accordion] Caller asks about availability
>
> **Caller**: "Hi, I'd like to schedule a meeting with your team."
>
> **Agent**: "Of course! Let me check our available slots for you."
>
> *Agent triggers check\_availability\_of\_slots function*
>
> **Agent**: "I have openings tomorrow at 10 AM, 2 PM, and 4 PM. We also have slots on Friday at 11 AM and 3 PM. Which works best for you?"

***

## Best practices

> [card] Detailed descriptions
>
> Use *"Fetch available slots when caller wants to schedule or asks about times"* instead of just "Check availability"

> [card] Match timezones
>
> Ensure Bolna timezone matches Cal.com event timezone to avoid confusion

> [card] Add pre-tool message
>
> Set a friendly message like *"Just a moment..."* so callers know to wait

> [card] Test before deploying
>
> Verify slots are being fetched correctly with test calls

> [!WARNING]
>
> **Timezone matters!** Mismatched timezones cause the agent to communicate incorrect times to callers.

***

## Next steps

> [card] [Book calendar slots](https://www.bolna.ai/docs/tool-calling/book-calendar-slots.md)
>
> After checking availability, book the appointment

> [card] [Custom functions](https://www.bolna.ai/docs/tool-calling/custom-function-calls)
>
> Build your own API integrations

> [card] [Transfer calls](https://www.bolna.ai/docs/tool-calling/transfer-calls.md)
>
> Route calls to human agents

> [card] [Tools tab guide](https://www.bolna.ai/docs/agent-setup/tools-tab.md)
>
> Complete guide to configuring functions


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
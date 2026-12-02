> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Book calendar slots with Bolna voice AI and Cal.com

> Learn how to book calendar appointments during live calls using Bolna Voice AI integrated with Cal.com. Automate appointment scheduling with your voice agent.

## What is book calendar slots?

The **Book Calendar Slots** function allows your Voice AI agent to schedule appointments directly into your Cal.com calendar during live conversations. After a caller selects a time slot, your agent can book it instantly.

![Cal.com configuration modal for book\_appointment with a Task Name field, a Description (Prompt) box, a Pre-tool message with an English language tab and an Add button, an API key (Cal.com) field and disabled Select Events and Choose Timezone dropdowns](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/tool-calling/book-calendar-slots-config.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=4e2bf761a811aab187d6afe871d22fd2)

Cal.com configuration for book\_appointment

***

## Configuration options

| Setting | Description |
| - | - |
| **Task Name** | Function name the LLM calls, `book_appointment` by default |
| **Description (Prompt)** | When to book - e.g., *"Use this tool to book an appointment with given details and save the appointment in the calendar"* |
| **Pre-tool message** | What the agent says while booking - e.g., *"Just give me a moment, I'll be back with you."* Use the language tabs (**+ Add**) to write one message per language the agent speaks |
| **API Key** | Your [Cal.com API key](https://app.cal.com/settings/developer/api-keys) |
| **Select Events** | Choose event types from your Cal.com account (15 min, 30 min, etc.) |
| **Choose Timezone** | Timezone for accurate slot booking |

> [!NOTE]
>
> **Select Events** and **Choose Timezone** dropdowns appear only after entering a valid Cal.com API key.

***

## How to set up

**1. Open Tools Tab**

Navigate to [Tools Tab](https://www.bolna.ai/docs/agent-setup/tools-tab.md) in your agent configuration.

**2. Add Book Appointment**

Find **Book Appointment** in the tool catalog and click **Add**.

**3. Enter API Key**

Paste your Cal.com API key. Event types will load automatically once validated.

**4. Select Event Type**

Choose which event to book - *15 min meeting*, *30 min meeting*, or your custom events.

**5. Set Timezone**

Match your Cal.com event timezone for accurate booking.

**6. Write Description**

Add a clear trigger description - e.g., *"Book the appointment after the caller confirms their preferred time slot."*

**7. Save Configuration**

Click **Save configuration**, then **Save agent** to persist the tool on the agent.

***

## Example conversation

> [accordion] Caller confirms appointment time
>
> **Caller**: "I'll take the 2 PM slot on Friday."
>
> **Agent**: "Perfect! Let me book that for you. Just give me a moment..."
>
> *Agent triggers book\_appointment function*
>
> **Agent**: "Done! I've booked your appointment for Friday at 2 PM. You'll receive a calendar invite shortly. Is there anything else I can help with?"

***

## Best practices

> [card] Use with check slots
>
> Combine with [Check Calendar Slots](https://www.bolna.ai/docs/tool-calling/fetch-calendar-slots.md) - first fetch availability, then book

> [card] Match timezones
>
> Ensure Bolna timezone matches Cal.com event timezone

> [card] Confirm before booking
>
> Have your agent confirm the slot with the caller before booking

> [card] Collect required info
>
> Ensure agent collects name and email before triggering the booking

> [!TIP]
>
> **Pro workflow:** First use **Check Calendar Slots** to show availability, then use **Book Calendar Slots** after the caller confirms their preferred time.

> [!WARNING]
>
> **Test before deploying!** Verify appointments are being created correctly in your Cal.com calendar.

***

## Next steps

> [card] [Check calendar slots](https://www.bolna.ai/docs/tool-calling/fetch-calendar-slots.md)
>
> Query available slots before booking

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
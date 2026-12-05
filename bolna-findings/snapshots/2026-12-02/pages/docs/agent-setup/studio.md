> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Auto Build: Create a voice AI agent from a description

> Go from a brief description to a production-grade, call-ready voice AI agent in 5 to 8 minutes — no prompt writing required.

## What Auto Build does

Auto Build, in Agent Studio, turns a short description of your use case into a production-grade, call-ready voice AI agent — in 5 to 8 minutes. No prompt engineering, no guesswork. Just fill in a form and get a fully structured agent prompt, auto-selected voice, and a published version ready to make calls.

***

## How to use it

In Agent Studio's **Your Agents** panel, click **New Agent** and choose **Auto Build**.

The form has **3 steps**:

**1. Step 1 — Identity & Goal**

Tell the builder who the agent is and what the call is for.

**2. Step 2 — Conversation**

Define the welcome message, guardrails, and conversation flow.

**3. Step 3 — Closing**

Set the final line the agent says before hanging up.

Once submitted, your agent is production-ready in **5 to 8 minutes**. You can navigate away — the agent will appear in your dashboard when ready.

***

## Step 1 — identity & goal

There are two ways to provide context — and the more context you give, the better your agent will be.

> [card] Upload a document
>
> Upload a PDF, DOCX, TXT, or CSV — a call script, SOP, FAQ sheet, or any business document. The builder reads it and pre-fills the fields automatically.

> [card] Fill in manually
>
> Fill in the fields yourself. Be as detailed as possible — specific goals, flows, and guardrails produce a far better agent than vague inputs.

> [!NOTE]
>
> You can also do both — upload a document **and** add extra details in the fields. More context always means a better agent.

### Fields

| Field | Required | What to enter |
| - | - | - |
| **Agent Name** | ✅ | The name the agent introduces itself with. E.g. *Saanvi* |
| **Industry** | ✅ | Select from the list or choose "Other" to type your own |
| **Agent Designation** | ✅ | The agent's role. E.g. *Recruitment Specialist* |
| **Company Name** | ✅ | The organization the agent represents |
| **Company Description** | Optional | A short description of the company |
| **Languages** | ✅ | One or more languages the agent should speak. Set one as Primary |
| **Gender** | ✅ | Male or Female — used to auto-select the best matching voice |
| **Tone** | ✅ | Pick one or more: *Warm & professional, Formal, Casual, Assertive, Empathetic* |
| **What Should This Call Achieve?** | ✅ | The call goal in 1–2 sentences. E.g. *Screen candidates and book a technical interview if they qualify* |

> [!TIP]
>
> Blended tones work well — e.g. **Warm & professional + Empathetic** for support calls, **Warm + Assertive** for collections. Avoid picking all of them.

***

## Step 2 — conversation

| Field | Required | What to enter |
| - | - | - |
| **Agent Welcome Message** | ✅ | The first thing the agent says when the call connects. Use `{{variable_name}}` for dynamic values |
| **Guardrails** | ✅ | Hard rules the agent must follow — topics to avoid, things it must never say, when to hand off to a human |
| **Conversation Flow** | ✅ | The steps the agent follows in order. Numbered steps work best. E.g. *1. Greet → 2. Ask about experience → 3. Qualify* |

> [!TIP]
>
> Click **"See default guardrails"** on the Guardrails field for a pre-filled set of sensible defaults you can copy and customize.

***

## Step 3 — closing

| Field | Required | What to enter |
| - | - | - |
| **Closing Line** | ✅ | The last message the agent says before disconnecting. E.g. *Thanks for your time. We'll follow up by email.* |
| **Hangup Prompt** | Optional | Toggle on to give the agent a custom instruction for when to end the call — useful for complex call flows |

***

## After generation

Once the prompt is ready, it is automatically saved to your agent. You can:

* **Review and edit** the prompt in the [Agent Tab](https://www.bolna.ai/docs/agent-setup/agent-tab.md)
* **Adjust the voice** in the [Languages Tab](https://www.bolna.ai/docs/agent-setup/audio-tab.md) — a voice is auto-selected based on your language and gender settings
* **Test the agent** from the **Test options** dropdown next to **Save agent** — chat, Web Call, or get a call from the agent

***

## Frequently asked questions

> [accordion] How long does generation take?
>
> **5 to 8 minutes**. You can navigate away; the agent status updates automatically when it's done.

> [accordion] Can I edit the generated prompt afterwards?
>
> Yes. The generated prompt is fully editable in the Agent tab. Agent Studio gives you a strong starting point you can fine-tune from there.

> [accordion] What file types can I upload?
>
> PDF, DOCX, TXT, and CSV files are supported. Upload call scripts, SOPs, FAQ sheets, or any business document relevant to the agent's role.

***

## Next steps

> [card] [Agent tab](https://www.bolna.ai/docs/agent-setup/agent-tab.md)
>
> Review and edit the generated prompt

> [card] [Languages tab](https://www.bolna.ai/docs/agent-setup/audio-tab.md)
>
> Adjust the auto-selected voice if needed

> [card] [Make a call](https://www.bolna.ai/docs/outbound/making-calls)
>
> Start making calls with your new agent

> [card] [Tips & tricks](https://www.bolna.ai/docs/prompting/introduction)
>
> Best practices for prompting voice agents

> [card] [Agent builder overview](https://www.bolna.ai/docs/agent-setup/overview)
>
> Tour Agent Studio and every configuration tab


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
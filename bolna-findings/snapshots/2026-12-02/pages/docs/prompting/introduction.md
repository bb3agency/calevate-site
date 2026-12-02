> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Prompting guide and best practices for Bolna voice AI

> Write effective prompts for Bolna Voice AI agents. Use variables, prompt modules, and best practices to build high-performing conversational agents.

This guide covers how to write effective prompts, use variables and prompt modules, and optimize your agent for performance.

***

## Variables

Variables let you inject dynamic data into your prompts. There are two types:

> [card] User variables
>
> Defined by you. Passed via the API at call time or from CSV rows during [batch calling](https://www.bolna.ai/docs/outbound/batch-calling.md). Examples: `{{customer_name}}`, `{{order_id}}`, `{{city}}`.

> [card] System variables
>
> Predefined by Bolna. Available automatically in every call. Examples: `agent_id`, `call_sid`.

### Using variables in the prompt editor

Type `{` in the prompt editor to open the variable dropdown. It shows both **User Variables** and **System Variables**.

![Canvas with curly brace dropdown open showing User Variables section with referrer\_name, referee\_name, city, user\_number and System Variables section with agent\_id, call\_sid](https://mintcdn.com/bolna-54a2d4fe/OWBQUaHOqqwPitsb/images/tips/variable-dropdown.png?fit=max\&auto=format\&n=OWBQUaHOqqwPitsb\&q=85\&s=096c13adae8b1705d25b984eba6cc418)

Variable dropdown showing User Variables (referrer\_name, city, user\_number) and System Variables (agent\_id, call\_sid)

With `{`, you can:

* **Select** an existing user or system variable
* **Define a new variable** by typing a name that does not exist yet (e.g., `{{appointment_date}}`)

### Testing variables

Any variable you define with `{{variable_name}}` in your prompt **automatically appears** as an editable field in the [Variables panel](https://www.bolna.ai/docs/agent-setup/agent-tab.md#variables-panel). Click **Variables** at the top right of the Canvas to open it, and fill in test values to preview how the prompt behaves before going live.

![Variables panel with the Asia/Kolkata timezone selector, Hindi and English tabs, fields for candidate\_name, role and city, a screening JSON editor, a name field, and Import and Export in the footer](https://mintcdn.com/bolna-54a2d4fe/wRPUSRR7s2gkvTws/images/getting-started/agent-setup/agent-variables-panel.png?fit=max\&auto=format\&n=wRPUSRR7s2gkvTws\&q=85\&s=4b013a34c5b3a4d82c3100efe5e2af0f)

Variables panel with the timezone selector and fields auto-detected from the prompt and welcome message

> [!TIP]
>
> User variables are passed via the API at call time or from CSV rows during [batch calling](https://www.bolna.ai/docs/outbound/batch-calling.md). System variables like `agent_id` and `call_sid` are filled automatically by Bolna.

***

## Using @ to insert modules, functions, and variables

Type `@` in the prompt editor to open a dropdown that lets you select and insert:

* **Prompt Modules** - pre-built prompt blocks for common tasks
* **Custom Functions** - functions defined in the [Tools Tab](https://www.bolna.ai/docs/agent-setup/tools-tab.md)
* **Variables** - existing variables already used in your prompt

![Canvas editor with at-sign dropdown open showing Prompt Modules list including Email Collection, Number Collection, Name Collection, Persuasion, and Variables Reference](https://mintcdn.com/bolna-54a2d4fe/Ds5VD5sKw1pBcsQj/images/tips/prompt-modules-dropdown.png?fit=max\&auto=format\&n=Ds5VD5sKw1pBcsQj\&q=85\&s=010bf1c65f121886fe70d0649ab35c71)

Typing @ shows a list of available prompt modules like Email Collection, Number Collection, Persuasion, and Variables Reference

> [!NOTE]
>
> With `@`, you can only **select** existing items. You cannot create new variables, functions, or modules. To create a new variable, use `{{variable_name}}` instead.

## Prompt modules

Prompt modules are pre-built prompt blocks that handle common tasks like email collection, persuasion, objection handling, and more. Insert a module and customize it instead of writing from scratch.

### Browse modules

Click the **Browse Modules** button in the top-right of the Canvas section to open the **Modules** drawer. Search or scroll the list on the left, read what each module does, and insert it into your prompt with one click.

![Agent Studio with the Modules drawer open, showing a searchable module list on the left and the selected module's tags, What Prompt Does description, full prompt and Insert into editor button on the right](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/tips/browse-modules.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=2c0d92f1859ff5650334e0943acbdb21)

The Modules drawer opened from Browse Modules in the Canvas section

Each module shows:

* **Tags** - labels such as `universal`, `acknowledgement` or `naturalisation` that describe where the module applies
* **What Prompt Does** - a short description of the module's purpose
* **Prompt** - the full prompt text that will be inserted
* **Insert into editor** - click to add it to your current prompt, or use the copy button next to it

![Modules drawer with the searchable module list on the left and the Acknowledgement Style module on the right showing its tags, What Prompt Does description, prompt text and Insert into editor button](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/tips/module-detail.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=e1d9e778bb0cb86ef8743150bc6d8c7f)

Module detail in the Modules drawer with tags, description and full prompt

### Module groups

| Group | What it contains |
| - | - |
| **General** | Reusable building blocks — Email/Name/Number Collection, Guardrails Core, Objection Handling, Pricing and Plans, Knowledge Base, Hang-up Prompt, Handover and Escalation, Tone and Delivery, Variables Reference, and `Flow:` modules for inbound and outbound call flows |
| **Industry Templates** | Vertical-specific prompts such as Automotive Dealer, Healthcare Appointment, Real Estate Lead, SaaS Renewal and Recruitment Screening |
| **Enhancements** | Add-ons layered on top of an existing prompt — Handover & Escalation, Hang Up Prompt, Persuasion |

> [!TIP]
>
> Modules are a great starting point. Insert one, then customize the prompt text to fit your specific use case and tone.

***

## Writing effective prompts

> [card] Start short
>
> Begin with a clear, concise prompt. Add details incrementally as you test and refine.

> [card] Limit response length
>
> Start with: "You will not speak more than 2 sentences at a time." This keeps responses fast and natural.

> [accordion] Recommended Prompt Structure
>
> | Section | Purpose | Example |
> | - | - | - |
> | **Personality** | Tone and feel | "warm, perceptive, and results-driven" |
> | **Context** | Role background | "You are calling on behalf of Acme Corp..." |
> | **Instructions** | Tasks and flow | "Ask for their order number first..." |
> | **Guardrails** | Restrictions | "Never discuss competitor products..." |

> [!WARNING]
>
> Prompt engineering takes iteration. If your agent does not follow instructions as expected, refine the prompt step by step rather than rewriting everything at once.

***

## Choosing the right agent type

> [card] Free flowing
>
> Natural conversations from a plain-English prompt. Creative and flexible, but requires fine-tuning and costs more.

> [card] IVR
>
> Full control over exact sentences. Cheaper with no hallucination risk, but conversations are limited to the defined tree.

| | Free Flowing | IVR |
| - | - | - |
| **Setup** | Write a prompt | Build a conversation tree |
| **Flexibility** | High | Low |
| **Hallucination risk** | Possible | None |
| **Cost** | Higher | Lower |

> [!TIP]
>
> Start with an [agent template](https://www.bolna.ai/docs/agent-templates) and customize it. Templates are built to run on default settings.

***

## Optimizing for performance

For low-latency, high-quality conversations:

| Component | Recommended |
| - | - |
| **LLM** | Azure / gpt-4.1-mini cluster |
| **Voice** | ElevenLabs |
| **Transcriber** | Deepgram |
| **Telephony** | Plivo |

> [card] Match voice to language
>
> Make sure the voice you choose supports the language you have configured.

> [card] Test before deploying
>
> Use [Agent Studio](https://www.bolna.ai/docs/agent-setup/agent-tab.md) to test your agent thoroughly before making live calls. Telephone calling burns credits quickly.

***

## Next steps

> [card] [Agent tab](https://www.bolna.ai/docs/agent-setup/agent-tab.md)
>
> Configure prompts, languages, and advanced settings

> [card] [Agent templates](https://www.bolna.ai/docs/agent-templates)
>
> Start from a pre-built template

> [card] [Using variables](https://www.bolna.ai/docs/prompting/using-context.md)
>
> Pass dynamic data into calls with context variables

> [card] [Non-English prompts](https://www.bolna.ai/docs/writing-prompts-in-non-english-languages.md)
>
> Writing prompts in native scripts


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
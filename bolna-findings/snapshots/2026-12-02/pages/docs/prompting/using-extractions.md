> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Using extractions in Bolna dashboard

> Learn how to create and manage extraction templates in the Bolna dashboard to capture structured data from call transcripts.

## What are extractions?

Extractions allow you to automatically capture structured data from call transcripts. Organize extractions into categories and define custom questions to extract specific information like lead quality, appointment details, customer sentiment, and more.

![Extractions card with Extraction Library and Test buttons, a Call Summary toggle switched on, a Lead Qualification category with a GPT 4.1 Mini model selector and an Add Extraction button, a Lead Quality extraction row with edit and delete icons, and a New Category button](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/extractions/analytics-tab-extractions.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=e43972221efa0be18c2aafa2b16f476f)

Extractions card with a category and one extraction template

> [!NOTE]
>
> Configuring extractions via the API instead of the dashboard? The new Extractions feature is powered by the [Dispositions API](https://www.bolna.ai/docs/api-reference/dispositions/overview).

***

## Getting started with extractions

### Step 1: Access the Extractions tab

Navigate to the **Extractions** tab in your agent configuration to find the **Extractions** section.

![Empty Extractions card with Extraction Library and Test buttons, a Call Summary toggle and a New Category button](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/extractions/empty-state.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=70e07036ae84ee55bb1a8a223315fa55)

Extractions card on an agent with no categories yet

***

## Creating categories

Categories help you organize related extractions together. For example, "Agent Handover", "Visit Details", or "Lead Qualification".

**1. Click New Category**

Start by creating a category to organize your extractions.

**2. Enter Category Name and Model**

Choose a descriptive name like "Agent Handover" or "Visit Details", and pick the LLM model for the category. The model applies to every extraction in the category — each category is evaluated in a single LLM pass.

**3. Click Create Category**

Your category is now ready for extractions.

![New Category modal with a Name field, a Model selector set to GPT 4.1 Mini, a note that all extractions in a category run in one LLM pass on this model, and Cancel and Create Category buttons](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/extractions/create-category.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=3561a08e13d616511cd92ac8103795e8)

New Category dialog with the name and model fields

***

## Creating extractions

Within each category, you can create multiple extraction templates to capture different data points.

![New Extraction in Lead Qualification modal with Name and Extraction Prompt fields, Free Text and Pre-defined answer type checkboxes, and two Possible Answers rows hot\_lead and not\_qualified each with a condition, plus Cancel and Save Extraction buttons](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/extractions/new-extraction.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=536be758d4edaae709f51588478d4165)

New extraction form with pre-defined answers

### Extraction fields

> [accordion] Name
>
> A descriptive name for the extraction (e.g., "Call Outcome", "Customer Sentiment", "Agent Handover Needed").
>
> This name will appear in your extraction results and webhooks.

> [accordion] Extraction Prompt
>
> Instructions that guide the LLM on what to extract from the transcript.
>
> **Example prompts:**
>
> ```
> What was the outcome of the call? Was the customer satisfied?
> Did the agent answer all questions?
> ```
>
> ```
> Determine whether an agent handover is required based on the
> customer's statements.
> ```
>
> > [!TIP]
> >
> > You can use variables like `{{name}}`, `{{candidate_name}}`, `{{email}}` to reference call-specific data from recipient\_data.

> [accordion] Answer Type
>
> Choose how the LLM should structure its response:
>
> **Free Text**
>
> * LLM generates a custom answer based on conversation context
> * Best for open-ended questions and detailed responses
> * Example: "Describe the customer's main concern"
>
> **Pre-defined**
>
> * LLM selects from predefined options you configure
> * Best for categorical data and structured responses
> * Example: Lead quality (hot/warm/cold), Yes/No questions
>
> Both boxes can be ticked — the result then carries a free-text `subjective` value *and* a pre-defined `objective` value.

> [accordion] Expected Format
>
> When creating extractions with Free Text enabled, you can constrain the response format using the **Expected Format** dropdown:
>
> | Format | Description | Example Value |
> | - | - | - |
> | **Text** (default) | Any free-form text | `"Customer was satisfied with the demo"` |
> | **Timestamp** | ISO 8601 date/time | `"2026-04-08T14:30:00"` |
> | **Numeric** | Integer or decimal number | `"42"`, `"3.14"` |
> | **Boolean** | Exactly `true` or `false` | `"true"` |
> | **Email** | Valid email address | `"user@example.com"` |
> | **Custom Regex** | Matches a custom regex pattern | `"1234567890"` |
>
> When **Custom Regex** is selected, two additional fields appear:
>
> * **Pattern (required)** — The regex the response must match (e.g., `^\d{10}$`)
> * **Description (optional)** — Human-readable label (e.g., "10-digit phone number")
>
> Responses are automatically validated against the expected format. Invalid responses are flagged but preserved — the original response is still returned so no data is lost.

> [accordion] Model
>
> The LLM model is set on the category and applies to every extraction in it — each category is evaluated in a single LLM pass.
>
> Default: `gpt-4.1-mini` (recommended for most use cases)
>
> OpenAI, Azure OpenAI (`azure/` models) and Google Gemini models are available. Azure models can run on your own Azure resource; see [Azure OpenAI models](https://www.bolna.ai/docs/api-reference/extraction-categories/overview#azure-openai-models).

***

## Answer types explained

### Free text extractions

Use free text when you want the LLM to generate custom responses based on the conversation.

**Best for:**

* Summarizing customer concerns
* Extracting reasons or explanations
* Capturing qualitative feedback
* Open-ended questions

**Example:**

* Name: "Customer Concern"
* Prompt: "Summarize the main issue the customer raised during the call"
* Answer Type: Free Text

***

### Pre-defined extractions

Use pre-defined options when you want structured, categorical responses.

![Edit Extraction Template modal for Lead Quality with its extraction prompt, an unchecked Free Text box, a checked Pre-defined box and Possible Answers rows hot\_lead and not\_qualified, each with a condition, a Sub-option button and a delete icon, plus Cancel and Save Changes buttons](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/extractions/edit-extraction.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=aa2cfdb4f29cc623043abe081c52eed0)

Edit Extraction Template with pre-defined answers

**Best for:**

* Yes/No questions
* Status classifications
* Lead scoring
* Outcome categorization

#### Configuring pre-defined answers

Each answer option consists of:

1. **Answer Value** - The value to return (e.g., "Yes", "No", "hot", "warm", "cold")
2. **Condition** - Instructions for when to select this answer

Use **Sub-option** to nest a follow-up answer under an option (for example a reason under a `No`), the arrows to reorder options, and **Add Answer** to append a new one.

**Example: Agent Handover Detection**

**Answer 1:**

* Value: `Yes`
* Condition: `yield if any one of the triggers for handover are satisfied`

**Answer 2:**

* Value: `No`
* Condition: `yield if none of the triggers for handover are satisfied`

> [!TIP]
>
> Conditions support variables like `{{name}}`, `{{candidate_name}}` for dynamic evaluation based on recipient data.

***

## Managing extractions

### Edit an extraction

1. Click the **edit icon** (pencil) on any extraction card
2. Modify the name, prompt, answer type, or model
3. Click **Save Changes**

### Delete an extraction

1. Click the **delete icon** (trash) on any extraction card
2. Confirm deletion

***

## Test and read results

> [card] [Test extractions](https://www.bolna.ai/docs/prompting/testing-extractions.md)
>
> Run extractions against sample or real transcripts and refine prompts before going live.

> [card] [Output format & results](https://www.bolna.ai/docs/prompting/extraction-output.md)
>
> The JSON shape of every extraction result and how to read it from the API, webhooks and dashboard.

***

## Reusing extractions from the library

Click **Extraction Library** in the Extractions card to add an existing extraction to a category instead of writing one from scratch.

* **My Extractions** — every extraction already defined across your workspace's agents, grouped by category, with a **Used in** list showing which agents use it
* **Library** — Bolna's ready-made templates grouped by industry (All Industries, Ed Tech, and more)

Select an entry to preview its category, answer type and prompt, choose the target category at the bottom, then click **Add extraction**.

![Extraction Library panel with a search box, My Extractions and Library tabs, a list of workspace extractions grouped by category, and a detail pane showing the selected extraction's category, answer type Timestamp, prompt and Used in list, with a category selector and Add extraction button](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/extractions/extraction-library.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=2ffccf4bca7fc3d5bc5a5965515c928c)

Extraction Library showing extractions already used in the workspace

![Extraction Library panel on the Library tab listing templates grouped by All Industries and Ed Tech, with a detail pane for Customer Name showing answer type Free text, a what this extracts summary and the full prompt](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/extractions/extraction-library-browse.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=113fbd125556600a1407dda609443a7e)

Library tab with Bolna's ready-made extraction templates

***

## Working with categories

### Rename a category

Click the **edit icon** next to the category name to rename it.

### Delete a category

Click the **delete icon** next to the category name. This will remove the category and all extractions within it.

> [!WARNING]
>
> Deleting a category is permanent and cannot be undone. All extractions in the category will be deleted.

### Add extractions to a category

Click **Add Extraction to \[Category Name]** button at the bottom of each category section.

***

## Choose when a category runs

By default every category runs after every call. To change that, set a category's run rule through the [extraction categories API](https://www.bolna.ai/docs/api-reference/extraction-categories/overview#run-rules): `POST /agent/{agent_id}/extraction-categories` when you create it, `PATCH /extraction-categories/{category_id}` to change it. The [Bolna MCP](https://www.bolna.ai/docs/mcp-server.md) tools `create_extraction_category` and `update_extraction_category` take the same fields. The dashboard doesn't show or edit these rules.

A category is either a **starting category**, which runs first and can carry a start rule, or a **follow-up**, which runs after another category has answered one of its questions.

### Starting categories and start rules

A start rule is up to two conditions a call must meet:

| Field | Skips the category when |
| - | - |
| `min_duration_s` | The call is shorter than this many seconds, measured as the duration shown in [call history](https://www.bolna.ai/docs/agent-setup/call-history) |
| `skip_voicemail: true` | The call ended on voicemail, caught by the agent's [voicemail detection](https://www.bolna.ai/docs/agent-setup/call-tab.md#voicemail-detection) or by the carrier's answering-machine detection |

A call must meet every condition you set. Set none and the category runs on every call.

```json Skip calls under 30 seconds and voicemail theme={"system"}
{
  "name": "Product Feedback",
  "model": "gpt-4.1-mini",
  "min_duration_s": 30,
  "skip_voicemail": true
}
```

> [!WARNING]
>
> Keep `min_duration_s` off categories that capture opt-outs, do-not-contact requests or wrong numbers. Those calls are often over in under 15 seconds, so a minimum length skips exactly the calls you need to catch.

### Follow-ups

A follow-up sets three fields together:

* `parent_disposition_id` — the Pre-defined question (`is_objective: true`) it runs after, in another of the agent's categories. List the agent's categories to find question ids.
* `match_mode` — `not_in` skips the follow-up when the answer is one of `match_values`; `in` runs it only when the answer is one of them.
* `match_values` — answers from that question's options, sub-options included. A listed answer also covers the sub-options under it, which matters because the model usually picks the sub-option, such as a reason under `Not_Interested`.

Here **Lead Qualification** runs after the **Outcome** question in **Call Outcome**, and skips when the answer is `Not_Interested` or `Wrong_Number`:

```json Skip when the earlier answer is Not_Interested or Wrong_Number theme={"system"}
{
  "name": "Lead Qualification",
  "model": "gpt-4.1-mini",
  "parent_disposition_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
  "match_mode": "not_in",
  "match_values": ["Not_Interested", "Wrong_Number"]
}
```

* A follow-up runs after exactly one question. A category can have any number of follow-ups, and follow-ups can have follow-ups of their own, to any depth.
* A follow-up never runs if the earlier category was skipped or failed, gave no answer to that question, or the question was deleted, whichever mode you pick.
* A follow-up can't have a start rule of its own. It only ever runs on calls its earlier category ran on.
* Categories at the same step run in parallel, so each step of follow-ups adds one more LLM call's wait before the call's results reach your webhook.
* To turn an existing category from one kind into the other, clear the old fields in the same `PATCH`. See [Run rules](https://www.bolna.ai/docs/api-reference/extraction-categories/overview#run-rules).

### What a save refuses

A change that would leave a follow-up with nothing to run after is refused with `400`, whether it comes from the API, the MCP tools or the dashboard. The `message` names the follow-up it would break:

| Change | Message |
| - | - |
| Deleting the question a follow-up runs after, or the category that holds it | `Can't delete 'Outcome': 'Lead Qualification' runs after its answers. Change those rules first.` |
| Making that question free text only (`is_objective: false`, or unticking **Pre-defined**) | `'Lead Qualification' runs after 'Outcome', which must keep its answer options` |
| Removing or renaming an answer the follow-up checks | `'Lead Qualification' lists ['Wrong_Number'], which 'Outcome' does not offer as answers` |
| Any change that would make a follow-up run after itself, directly or through other follow-ups | `'Lead Qualification' would run after itself` |

Change or remove the follow-up first, then make the original change again. Every message the API returns is listed under [Refused changes](https://www.bolna.ai/docs/api-reference/extraction-categories/overview#refused-changes).

### Good to know

* A skipped category makes no LLM call and is not billed.
* Changes apply to calls that end after you save. Past calls are not re-extracted.
* The **Test Extractions** button follows follow-ups the same way a real call does, but start rules always pass there: a test transcript has no call length or voicemail result.
* Skipped questions still appear in the results, with a `status` saying why. See [Result status](https://www.bolna.ai/docs/prompting/extraction-output.md#result-status).

***

## Call summary

The call summary is an agent-level toggle (`call_summary_enabled`), off by default. When on, Bolna runs a dedicated platform summary pass after each call and writes the result in two places:

* the execution's `summary` field
* `extracted_data` under `General > Call Summary`, with only a `subjective` value

The Call Summary entry is not a regular extraction: the `objective`, `confidence`, `reasoning_*`, and `validation` fields do not apply to it, and it is not configured through dispositions or categories. Agents with the toggle off produce no call summary. Enable it from the agent's settings in the dashboard or by setting `call_summary_enabled` via the [agent APIs](https://www.bolna.ai/docs/api-reference/agent/overview).

## Common use cases

| Use Case | What to extract | What it enables |
| - | - | - |
| **Agent Handover** | Did the caller ask for a human? | Route to a live agent in real time without manual review |
| **Lead Scoring** | Budget, timeline, decision-maker | Push hot leads to your CRM or Slack before the rep hangs up |
| **Appointment Sync** | Confirmed date, time, location | Write bookings to Google Calendar or Cal.com automatically |
| **Churn Prevention** | Sentiment, unresolved complaints | Flag unhappy customers and trigger a follow-up workflow |
| **Compliance Auditing** | Disclaimer read, consent given | Structured Yes/No record across thousands of calls |
| **Call Intelligence** | Objections, outcomes, cancellation reasons | Spot trends and measure what's working without reading transcripts |

***

## Best practices

1. **Write specific prompts :** Clearly define what to capture and how to interpret the conversation. Avoid vague or multi-part instructions.
2. **Pick the right answer type :** Use Pre-defined for categorical data like Yes/No or status fields, and Free Text for open-ended responses.
3. **Keep extractions focused :** Split complex logic into multiple simple extractions rather than one long prompt.
4. **Test before deploying :** Run your extractions against real or sample transcripts to catch issues early.

***

## Next steps

> [card] [Extractions API](https://www.bolna.ai/docs/api-reference/dispositions/overview)
>
> Access extractions programmatically

> [card] [Webhooks](https://www.bolna.ai/docs/post-call/polling-call-status-webhooks)
>
> Receive extraction data in real-time

> [card] [Call history](https://www.bolna.ai/docs/agent-setup/call-history)
>
> View extraction results for past calls

> [card] [Extractions tab](https://www.bolna.ai/docs/agent-setup/analytics-tab.md)
>
> Configure other post-call tasks


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
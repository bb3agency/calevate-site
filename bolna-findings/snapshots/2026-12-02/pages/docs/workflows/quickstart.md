> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Workflow quickstart

> Create, publish and run your first Bolna workflow from the dashboard or with curl: a qualification call with an automatic retry ladder for unreachable contacts.

This quickstart builds a workflow that calls a contact with one of your agents, ends successfully when the call completes, and retries up to three times with a 2-minute gap when the contact is busy or doesn't answer.

You need an existing agent — grab its `agent_id` from the dashboard or the [List Agents API](https://www.bolna.ai/docs/api-reference/agent/v2/get_all.md).

> [!NOTE]
>
> The **Dashboard** tabs below walk the same workflow through the visual editor. See [Using the Workflow Editor](https://www.bolna.ai/docs/workflows/using-the-editor) for a full tour of the canvas, toolbar and validation. Running a single contact and viewing an execution don't have a dashboard walkthrough here yet — use the API for those two steps.

**1. Create the workflow**

> [tab] Dashboard
>
> In the left sidebar, expand **Build** and click **Workflows**, then click **Create**. It opens directly in the editor with an empty draft and a single `Start` node already on the canvas — name it from the breadcrumb at the top.
>
> ![Bolna Workflows list page with the Create button highlighted in the top right](https://mintcdn.com/bolna-54a2d4fe/8ZNSF6wl5JAecV3m/images/workflows/editor/workflows_list_create.png?fit=max\&auto=format\&n=8ZNSF6wl5JAecV3m\&q=85\&s=1eb0158ac7b2c2b9102fc7a6754be3d1)
>
> Creating a workflow from the Workflows list

> [tab] API
>
> Create the container with the [Create Workflow API](https://www.bolna.ai/docs/api-reference/workflows/create.md). It starts with an empty draft at revision `0`:
>
> ```bash request theme={"system"}
> curl --location 'https://api.bolna.ai/workflows' \
> --header 'Authorization: Bearer <api_key>' \
> --header 'Content-Type: application/json' \
> --data '{
>   "name": "Lead qualification"
> }'
> ```
>
> ```json response theme={"system"}
> {
>   "id": "1f2a3b4c-5d6e-7f80-91a2-b3c4d5e6f708",
>   "name": "Lead qualification",
>   "status": "active",
>   "latest_published_version": null,
>   "created_at": "2026-08-22T10:00:00Z",
>   "updated_at": "2026-08-22T10:00:00Z"
> }
> ```

**2. Save the definition**

> [tab] Dashboard
>
> Click **Add node** to open the node catalog in the Inspector, drop each node on the canvas, connect it, then open it to fill in its config — the same fields documented in [Workflow Nodes](https://www.bolna.ai/docs/workflows/nodes.md). For this workflow: an `Agent` node wired to two branches — a completed call to an `End` node labeled `reached`, and a busy or unanswered call to a `Retry` node targeting the agent call again, with three 2-minute attempts before its own `End` node labeled `unreachable`.
>
> ![Inspector panel listing node types grouped under Core, External and Flow, each with a one-line description](https://mintcdn.com/bolna-54a2d4fe/8ZNSF6wl5JAecV3m/images/workflows/editor/node_type_catalog.png?fit=max\&auto=format\&n=8ZNSF6wl5JAecV3m\&q=85\&s=04ae2fc5c0cdac670a05ac1a6d90fcd4)
>
> The node catalog, opened from Add node
>
> The canvas saves the draft as you edit — there's no separate save action, and no revision number to track; the editor always writes against the current draft.

> [tab] API
>
> Save the graph with the [Save Draft API](https://www.bolna.ai/docs/api-reference/workflows/save-draft.md). `expected_revision` is the revision you last read — `0` for a fresh workflow — and each save returns the next one.
>
> The graph: `start` routes to the `agent` call. A completed call ends as `reached`; a busy or unanswered call goes to the `retry` node, which re-runs the call up to 3 times, 2 minutes apart, before giving up as `unreachable`. Anything unhandled falls through to the workflow-wide `on_no_match` ending.
>
> ```bash request theme={"system"}
> curl --location --request PUT 'https://api.bolna.ai/workflows/1f2a3b4c-5d6e-7f80-91a2-b3c4d5e6f708/draft' \
> --header 'Authorization: Bearer <api_key>' \
> --header 'Content-Type: application/json' \
> --data '{
>   "expected_revision": 0,
>   "definition": {
>     "entry_node_id": "n_start",
>     "on_no_match": "n_end_unhandled",
>     "nodes": [
>       {
>         "id": "n_start",
>         "type": "start",
>         "config": { "trigger": { "kind": "manual" } },
>         "cases": [
>           { "when": { "always": true }, "then": { "to": "n_call" } }
>         ]
>       },
>       {
>         "id": "n_call",
>         "type": "agent",
>         "name": "Qualify",
>         "config": { "agent_id": "<agent_id>", "timeout_s": 3600 },
>         "cases": [
>           {
>             "when": { "cmp": "==", "left": { "var": "call.status" }, "right": { "const": "completed" } },
>             "then": { "to": "n_end_reached" }
>           },
>           {
>             "when": { "cmp": "in", "left": { "var": "call.status" }, "right": { "const": ["busy", "no_answer"] } },
>             "then": { "to": "n_retry" }
>           }
>         ]
>       },
>       {
>         "id": "n_retry",
>         "type": "retry",
>         "config": {
>           "target_node_id": "n_call",
>           "attempts": [
>             { "delay": { "minutes": 2 } },
>             { "delay": { "minutes": 2 } },
>             { "delay": { "minutes": 2 } }
>           ]
>         },
>         "cases": [
>           { "when": { "always": true }, "then": { "to": "n_end_unreachable" } }
>         ]
>       },
>       { "id": "n_end_reached", "type": "end", "config": { "label": "reached", "outcome": "success" } },
>       { "id": "n_end_unreachable", "type": "end", "config": { "label": "unreachable", "outcome": "failure" } },
>       { "id": "n_end_unhandled", "type": "end", "config": { "label": "unhandled", "outcome": "failure" } }
>     ]
>   }
> }'
> ```
>
> ```json response theme={"system"}
> {
>   "revision": 1
> }
> ```
>
> > [!NOTE]
> >
> > A stale `expected_revision` returns `409 revision_conflict` with the `current_revision` — re-read the draft and retry. This protects you when several editors (or the dashboard canvas) touch the same draft.

**3. Validate**

> [tab] Dashboard
>
> Click the checkmark button in the toolbar. It runs the same checks as the API and shows a badge with the number of unresolved issues; fix each one and re-check until the badge clears. See [Validating](https://www.bolna.ai/docs/workflows/using-the-editor#validating) for what it looks like with nothing pending.

> [tab] API
>
> Check the graph without mutating anything using the [Validate API](https://www.bolna.ai/docs/api-reference/workflows/validate.md). Issues with `severity` `error` block publish; warnings do not.
>
> ```bash request theme={"system"}
> curl --location --request POST 'https://api.bolna.ai/workflows/1f2a3b4c-5d6e-7f80-91a2-b3c4d5e6f708/validate' \
> --header 'Authorization: Bearer <api_key>' \
> --header 'Content-Type: application/json' \
> --data '{}'
> ```
>
> ```json response theme={"system"}
> {
>   "issues": []
> }
> ```

**4. Publish**

> [tab] Dashboard
>
> Click **Publish** in the toolbar. This freezes the draft as a new version and reopens a fresh draft for further edits — the same as the API. Past versions are listed under [Version history](https://www.bolna.ai/docs/workflows/using-the-editor#version-history), where you can restore or copy any of them.
>
> ![Workflow editor toolbar with the Publish button in the top right](https://mintcdn.com/bolna-54a2d4fe/8ZNSF6wl5JAecV3m/images/workflows/editor/toolbar_overview_publish.png?fit=max\&auto=format\&n=8ZNSF6wl5JAecV3m\&q=85\&s=1a114df1e388d3623974a02494aab05d)
>
> The toolbar's Publish button

> [tab] API
>
> Freeze the draft as version 1 with the [Publish API](https://www.bolna.ai/docs/api-reference/workflows/publish.md). Publishing opens a fresh draft at revision `0` for future edits:
>
> ```bash request theme={"system"}
> curl --location --request POST 'https://api.bolna.ai/workflows/1f2a3b4c-5d6e-7f80-91a2-b3c4d5e6f708/publish' \
> --header 'Authorization: Bearer <api_key>' \
> --header 'Content-Type: application/json' \
> --data '{}'
> ```
>
> ```json response theme={"system"}
> {
>   "version": 1,
>   "published_at": "2026-08-22T10:05:00Z",
>   "definition": null,
>   "warnings": []
> }
> ```

**5. Run one contact**

Run a contact through the latest published version with the [Run Workflow API](https://www.bolna.ai/docs/api-reference/workflows/run.md). This places a real call.

```bash request theme={"system"}
curl --location 'https://api.bolna.ai/workflows/1f2a3b4c-5d6e-7f80-91a2-b3c4d5e6f708/run' \
--header 'Authorization: Bearer <api_key>' \
--header 'Content-Type: application/json' \
--data '{
  "reference_id": "lead_10442",
  "mobile_number": "+919876543210",
  "name": "Asha"
}'
```

```json response theme={"system"}
{
  "execution_id": "exec:9a8b7c6d-5e4f-3a2b-1c0d-e9f8a7b6c5d4:lead_10442",
  "campaign_id": "9a8b7c6d-5e4f-3a2b-1c0d-e9f8a7b6c5d4",
  "workflow_version": 1,
  "status": "pending"
}
```

> [!NOTE]
>
> `reference_id` is the contact's identity: running it again returns `409 duplicate_run` with the existing `execution_id`, so the call is safely retryable. To run many contacts at once, use a [campaign](https://www.bolna.ai/docs/workflows/campaigns.md) instead.

**6. Poll the execution**

Follow the contact with the [Get Execution API](https://www.bolna.ai/docs/api-reference/workflow-executions/get.md) until `status` is terminal (`completed`, `failed`, `cancelled` or `aborted`):

```bash request theme={"system"}
curl --location 'https://api.bolna.ai/workflow-executions/exec%3A9a8b7c6d-5e4f-3a2b-1c0d-e9f8a7b6c5d4%3Alead_10442' \
--header 'Authorization: Bearer <api_key>'
```

```json response theme={"system"}
{
  "id": "exec:9a8b7c6d-5e4f-3a2b-1c0d-e9f8a7b6c5d4:lead_10442",
  "campaign_id": "9a8b7c6d-5e4f-3a2b-1c0d-e9f8a7b6c5d4",
  "status": "completed",
  "current_node_id": "n_end_reached",
  "termination_reason": "reached",
  "outcome": "success",
  "call_count": 1,
  "nodes": [
    { "node_id": "n_start", "node_type": "start", "attempt": 1, "status": "completed", "matched_case_index": 0, "to_node_id": "n_call" },
    { "node_id": "n_call", "node_type": "agent", "attempt": 1, "status": "completed", "matched_case_index": 0, "to_node_id": "n_end_reached",
      "outputs": { "call.status": "completed", "call.duration_s": 74 } },
    { "node_id": "n_end_reached", "node_type": "end", "attempt": 1, "status": "completed", "to_node_id": null }
  ],
  "events": [
    { "seq": 12, "node_id": "n_end_reached", "event_type": "terminal",
      "detail": { "termination_reason": "reached", "outcome": "success" } }
  ]
}
```

`termination_reason` is the `label` of the end node the contact reached, and `nodes` replays the exact path through your graph.

***

## Next steps

> [card] [Using the editor](https://www.bolna.ai/docs/workflows/using-the-editor)
>
> A full tour of the canvas, toolbar, validation and version history

> [card] [Nodes](https://www.bolna.ai/docs/workflows/nodes.md)
>
> Add extraction, API and WhatsApp steps to the sequence

> [card] [Conditions and variables](https://www.bolna.ai/docs/workflows/conditions-and-variables.md)
>
> Branch on extracted values, API responses and arithmetic

> [card] [Campaigns](https://www.bolna.ai/docs/workflows/campaigns.md)
>
> Run this workflow over a CSV of contacts

> [card] [Workflow APIs](https://www.bolna.ai/docs/api-reference/workflows/overview)
>
> The full API reference


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Using the workflow editor

> A tour of the Bolna workflow editor: the canvas, toolbar, node catalog, validation, version history and import, for building workflows visually.

The workflow editor is the visual builder for creating and editing workflows in the Bolna dashboard. Everything it produces is the same [draft, version and publish](https://www.bolna.ai/docs/workflows/introduction#the-object-model) model the API uses underneath — the canvas is just another way to edit the same definition.

***

## Opening the editor

In the left sidebar, expand **Build** and click **Workflows**. Existing workflows are listed as cards showing their id, current status, and either their live version or **Draft — never published**.

![Bolna Workflows list page showing two workflow cards and Create and Import buttons in the top right](https://mintcdn.com/bolna-54a2d4fe/8ZNSF6wl5JAecV3m/images/workflows/editor/workflows_list_create.png?fit=max\&auto=format\&n=8ZNSF6wl5JAecV3m\&q=85\&s=1eb0158ac7b2c2b9102fc7a6754be3d1)

The Workflows list, with Create and Import in the top right

* Click **Create** to start a blank workflow. It opens directly in the editor with a single `Start` node already on the canvas.
* Click **Import** to clone an existing workflow by its id — paste the source workflow's id and optionally rename the copy.

![Import workflow dialog with a Workflow ID field and an optional Name field](https://mintcdn.com/bolna-54a2d4fe/8ZNSF6wl5JAecV3m/images/workflows/editor/import_workflow_modal.png?fit=max\&auto=format\&n=8ZNSF6wl5JAecV3m\&q=85\&s=9dd1ad4c0486418cf5577e6a2e83d766)

Importing a workflow by id

***

## Editor layout

![Workflow editor canvas showing an Untitled workflow with a Start node and the Inspector panel open on the right listing addable node types](https://mintcdn.com/bolna-54a2d4fe/8ZNSF6wl5JAecV3m/images/workflows/editor/new_workflow_canvas.png?fit=max\&auto=format\&n=8ZNSF6wl5JAecV3m\&q=85\&s=a9f2e3dde849e9e193c416a06b295196)

A freshly created workflow, with the Start node placed and the node catalog open in the Inspector

Like the [graph agent editor](https://www.bolna.ai/docs/graph-agent/using-the-editor.md), the workflow editor has a **canvas** in the center and an **Inspector** panel on the right that opens for adding nodes, editing a selected node's config, or the panels described below. The workflow's id sits in the breadcrumb at the top, with a copy button next to it.

### Toolbar

![Workflow editor toolbar with Add node, undo, redo, search, version history, validate and Publish buttons](https://mintcdn.com/bolna-54a2d4fe/8ZNSF6wl5JAecV3m/images/workflows/editor/toolbar_overview.png?fit=max\&auto=format\&n=8ZNSF6wl5JAecV3m\&q=85\&s=1d6b23097f23c37df4c6925a7dbc24a6)

The editor toolbar

| Button | Action |
| - | - |
| **Add node** | Opens the Inspector with the searchable node type catalog |
| Auto-arrange (wand icon) | Cleanly re-lays out every node on the canvas |
| Undo / redo | Steps back and forward through canvas edits |
| Search (magnifying glass) | Searches the *nodes already on this canvas* by name or type — see [Finding a node](#finding-a-node-on-a-crowded-canvas) |
| History (clock icon) | Opens [Version history](#version-history) |
| Validate (checkmark) | Runs the same checks as the [Validate API](https://www.bolna.ai/docs/api-reference/workflows/validate.md) against the current draft — see [Validating](#validating) |
| **Publish** | Freezes the draft as a new version, the same as the [Publish API](https://www.bolna.ai/docs/api-reference/workflows/publish.md) |

***

## Adding a node

Click **Add node** to open the catalog in the Inspector. Nodes are grouped the same way as the node reference:

![Inspector panel listing node types grouped under Core, External and Flow, each with a one-line description](https://mintcdn.com/bolna-54a2d4fe/8ZNSF6wl5JAecV3m/images/workflows/editor/node_type_catalog.png?fit=max\&auto=format\&n=8ZNSF6wl5JAecV3m\&q=85\&s=04ae2fc5c0cdac670a05ac1a6d90fcd4)

The node type catalog, grouped into Core, External and Flow

| Group | Node types |
| - | - |
| Core | Agent, Extraction, Wait, Retry, Condition |
| External | API request, Callback, AiSensy WhatsApp |
| Flow | End |

Click a node type's **+** to drop it on the canvas, then connect it and open it to configure its fields — the same fields documented per type in [Workflow Nodes](https://www.bolna.ai/docs/workflows/nodes.md). `Wait` here is the `time` node type in the API, and `Condition` is a branching-only node for evaluating an expression without any side effect, alongside the `cases` every other node type already carries.

Opening a node replaces the catalog with that node's config. The **back arrow** to the left of the Inspector's title — or pressing `Esc` — deselects the node and brings the catalog back without closing the panel. `Esc` is ignored while you are typing in a field, and while a dialog, dropdown, or popover is open.

### Adding a node from an existing one

Hovering a node on the canvas (or opening it in the Inspector) shows a small toolbar with three icons — duplicate, **+**, and delete:

![AiSensy WhatsApp node on the canvas with a hover toolbar showing duplicate, plus and delete icons above it](https://mintcdn.com/bolna-54a2d4fe/8ZNSF6wl5JAecV3m/images/workflows/aisensy/select_campaign_in_inspector.png?fit=max\&auto=format\&n=8ZNSF6wl5JAecV3m\&q=85\&s=d9371b64d235d4e2b7b4c30827c55316)

A node's hover toolbar, with duplicate, add and delete icons

Clicking **+** here skips the catalog: it drops a new node already connected to that one, so you don't have to add a node from the catalog and then draw the connection yourself. This is the faster path once a graph has a few nodes in it — reach for the catalog ([above](#adding-a-node)) when you need a specific node type or the next node isn't adjacent to an existing one.

### Finding a node on a crowded canvas

Once a workflow has many nodes, use the search (magnifying glass) button to jump to one by name or type, rather than scrolling and panning:

![Search nodes dropdown listing existing canvas nodes by name and type, with the validate button showing a badge of 4 unresolved issues](https://mintcdn.com/bolna-54a2d4fe/8ZNSF6wl5JAecV3m/images/workflows/editor/search_nodes.png?fit=max\&auto=format\&n=8ZNSF6wl5JAecV3m\&q=85\&s=9ac119202f33a695813b46a8fd8dbf87)

Searching nodes already placed on the canvas

***

## Validating

Click the checkmark button to validate the current draft without publishing it. A badge on the button shows the number of unresolved issues, matching the `severity: "error"` count the [Validate API](https://www.bolna.ai/docs/api-reference/workflows/validate.md) would return.

If there's no unpublished draft to check — for example, right after a fresh publish — validating says so instead of returning an empty issue list:

![Validation popup reading Nothing to validate, this workflow has no unpublished draft](https://mintcdn.com/bolna-54a2d4fe/8ZNSF6wl5JAecV3m/images/workflows/editor/validate_nothing_to_validate.png?fit=max\&auto=format\&n=8ZNSF6wl5JAecV3m\&q=85\&s=26c366da64c322dee396ed59484384c6)

Validating with nothing pending

***

## Version history

Every publish creates a version, exactly like the [Publish API](https://www.bolna.ai/docs/api-reference/workflows/publish.md). Open **History** to see them all, newest first, with the live one marked **Current**:

![Version history panel listing five versions with timestamps, the newest marked Current](https://mintcdn.com/bolna-54a2d4fe/8ZNSF6wl5JAecV3m/images/workflows/editor/version_history.png?fit=max\&auto=format\&n=8ZNSF6wl5JAecV3m\&q=85\&s=2e543b86148a236e07b91a2c78e5f714)

Version history for a published workflow

Each version's menu lets you inspect or act on it without leaving the list:

![Version history entry context menu with View, Restore and Save as new workflow options](https://mintcdn.com/bolna-54a2d4fe/8ZNSF6wl5JAecV3m/images/workflows/editor/version_history_menu.png?fit=max\&auto=format\&n=8ZNSF6wl5JAecV3m\&q=85\&s=b4e5a8b0329e8efefdd8f717473374c1)

Actions on a past version

* **View** — opens that version's definition read-only.
* **Restore** — loads it back into the current draft for further editing. This doesn't publish anything by itself; you still validate and publish the restored draft like any other edit.
* **Save as new workflow** — copies that version into a brand-new workflow, leaving this one untouched.

***

## Next steps

> [card] [Workflow nodes](https://www.bolna.ai/docs/workflows/nodes.md)
>
> Every node type's configuration, in detail

> [card] [Quickstart](https://www.bolna.ai/docs/workflows/quickstart.md)
>
> Build the same workflow from the dashboard and the API, side by side


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
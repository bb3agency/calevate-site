> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Using the graph agent editor

> A guided tour of the graph agent editor's canvas, inspector panel, and toolbar, including layout controls and keyboard shortcuts for undo and redo.

The graph agent editor is the visual builder for creating and editing graph agents in the Bolna dashboard. It has three main areas: a **canvas** in the center, an **inspector panel** on the right, and a **toolbar** at the top.

***

## Opening the editor

In the left sidebar, expand **Build** and click **Graph Agent**, then either:

* Click **Create** to start a new graph agent — the dialog offers a blank graph or a ready-made template.
* Click an existing graph agent to open it for editing.

***

## Editor layout

![Graph agent editor showing the canvas with nodes and transitions, the toolbar at the top, and the inspector panel on the right](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/graph-agent/editor_overview.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=06b4913019174864f236fd8d954812f9)

### Canvas

The canvas is the central workspace where your graph lives. Each node appears as a card; each transition appears as a directed arrow between nodes.

| Action | How |
| - | - |
| Pan | Click and drag on any empty area |
| Zoom | Scroll wheel, or pinch on trackpad |
| Select a node | Click the node card |
| Select a transition | Click the arrow |
| Deselect | Click on any empty area, press `Esc`, or click the back arrow in the inspector |
| Create a new node | Double-click on any empty area |
| Insert a node on a transition | Click a transition arrow to select it, then click **Insert Node** in the edge inspector |

> [!TIP]
>
> The canvas remembers node positions between sessions for each agent.

### Inspector panel

The inspector opens on the right side of the canvas. Its contents change based on what is selected:

| Selection | Inspector shows |
| - | - |
| Nothing selected | Tabs: **Agent setup**, **Tools**, **Test agent** |
| A node | Node inspector — all node fields |
| A transition (arrow) | Edge inspector — condition, type, label, priority, parameters |
| Pending new transition | Create transition form |

When a node, transition, or pending transition is selected, a **back arrow** appears to the left of the inspector's title. Clicking it — or pressing `Esc` — clears the selection and returns the inspector to its **Agent setup**, **Tools**, and **Test agent** tabs, without closing the panel. `Esc` is ignored while you are typing in a field, and while a dialog, dropdown, or popover is open — there it closes that instead.

Click the **✕** button at the top of the inspector to close it. To reopen the inspector, click the **Inspector** button (panel-right icon) in the top-right corner of the canvas.

### Toolbar

The toolbar runs along the top of the canvas and contains all editor-level actions.

![Graph agent editor toolbar showing Add node, Import, Export, Auto layout, Undo, Redo, Search, Variables, Zoom out, Zoom in, Fit view, Version history, Validate and Save buttons](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/graph-agent/editor_toolbar.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=11e823b18d2a0938e03c0353bda2c048)

| Button | What it does |
| - | - |
| **Add node** | Create a new node at the center of the canvas. |
| **Import** | Open a JSON file or paste JSON to replace the current graph. |
| **Export** | Download the current agent as JSON, or copy to clipboard. |
| **Auto layout** | Automatically arrange all nodes using a hierarchy layout algorithm. |
| **Undo** | Undo the last change (Cmd/Ctrl+Z). |
| **Redo** | Redo an undone change (Shift+Cmd/Ctrl+Z or Ctrl+Y). |
| **Search nodes** | Filter nodes by name, prompt text, or tool name. Matching nodes are highlighted on the canvas. |
| **Variables** | Open the variables panel to set values for `{{variable}}` tokens. See [Variables](https://www.bolna.ai/docs/graph-agent/variables.md). |
| **Zoom out** | Zoom the canvas out. |
| **Zoom in** | Zoom the canvas in. |
| **Fit view** | Fit all nodes into the visible canvas area. |
| **Version history** | Open the version history sheet to view and restore past saves. Appears once the agent has been saved at least once. |
| **Validate** | Run validation and open the issues dialog. Shows a badge with the error count if issues exist. |
| **Save** | Saves the agent. The save icon changes color when there are unsaved changes, and hovering the button shows when the agent was last saved. |

> [!NOTE]
>
> The Save button's tooltip reads **Saved · about 2 hours ago** once everything is persisted, or **Unsaved changes · last saved 5 minutes ago** while edits are pending. Saves older than a day show an exact date and time instead. When an agent has never been saved, the tooltip just reads **Save** or **Unsaved changes**.

***

## Keyboard shortcuts

| Shortcut | Action |
| - | - |
| `Cmd/Ctrl + Z` | Undo |
| `Shift + Cmd/Ctrl + Z` | Redo |
| `Ctrl + Y` | Redo (Windows) |
| `Esc` | Clear the selection and return the inspector to its tabs |

> [!NOTE]
>
> Undo snapshots are coalesced — rapid successive edits (e.g. typing in a prompt field) are grouped into a single undo step, captured after \~800ms of inactivity.

***

## Next steps

> [card] [Managing nodes](https://www.bolna.ai/docs/graph-agent/managing-nodes.md)
>
> Create, edit, duplicate, and delete nodes in the canvas.

> [card] [Managing transitions](https://www.bolna.ai/docs/graph-agent/managing-transitions.md)
>
> Wire nodes together with intent, rule, and always-transition edges.

> [card] [Agent setup](https://www.bolna.ai/docs/graph-agent/settings.md)
>
> Configure welcome message, LLM, voice, and conversation settings.

> [card] [Validation](https://www.bolna.ai/docs/graph-agent/validation.md)
>
> Find and fix errors before saving.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
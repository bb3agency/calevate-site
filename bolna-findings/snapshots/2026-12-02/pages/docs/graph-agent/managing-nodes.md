> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Managing nodes

> How to create, edit, duplicate, and delete nodes in the graph agent editor, including node types, roles, prompts, and knowledge base attachments.

A node is one step in your conversation. The editor gives each node a card on the canvas with a role badge, a preview of its prompt, and the number of transitions leaving it.

***

## Node types

Every node has a **node type** that controls how it responds.

| Type | What it does |
| - | - |
| **LLM** | Sends the node's prompt and conversation history to the response LLM. The LLM generates a reply. |
| **Static** | Plays a pre-cached audio clip — no LLM call, \~50ms latency. TTS characters are billed. See [Static nodes](https://www.bolna.ai/docs/graph-agent/static-nodes.md). |
| **Router** | Silent dispatcher — evaluates its transitions in the same turn without speaking. See [Router nodes](https://www.bolna.ai/docs/graph-agent/router-nodes.md). |

***

## Node roles

The editor assigns each node a role based on its position and configuration. Roles are shown as a badge on the node card.

![Five node cards showing all role badges: Start (purple), LLM (blue), Static Audio (amber), Function (green), and Closing (red)](https://mintcdn.com/bolna-54a2d4fe/3rE9i_zBzV0eq0_a/images/graph-agent/node_role_badges.png?fit=max\&auto=format\&n=3rE9i_zBzV0eq0_a\&q=85\&s=6fbbe9048d3f9fa2911934faff55c992)

| Badge | Color | When assigned |
| - | - | - |
| **Start** | Purple | This node is the entry point — the first node on a new call. |
| **Closing** | Red | This node has no outgoing transitions. The call ends here. |
| **Function** | Green | LLM node with a forced `function_call` set. |
| **Static Audio** | Amber | `node_type` is `"static"`. |
| **LLM** | Blue | Standard LLM node with no special configuration. |

A node can only have one role. Precedence: Start > Closing > Function > Static > LLM.

***

## Creating a node

**Method 1 — Add node, or double-click the canvas**

Double-click any empty area of the canvas, or click **Add node** in the toolbar. The **Add Node** dialog opens with the three node types — **LLM Node**, **Static Audio Node** and **Router Node**. Pick one and click **Create Node**.

**Method 2 — drag from a transition handle**

Click an existing node to reveal its output handle (the small circle on its bottom edge). Drag from the handle to an empty area. A new node is created and a transition from the source node is added automatically.

**Method 3 — insert on an existing transition**

Click a transition arrow to select it. In the edge inspector, click **Insert Node** and choose a node type. The new node is inserted between the source and target, with two transitions replacing the original one.

***

## Editing a node

Click any node card to select it. The **Node Inspector** opens on the right.

### Node ID

The node's unique identifier. Referenced by transitions and the start-node setting. Click the ID field to rename it.

> [!WARNING]
>
> Renaming a node updates all transitions that point to it automatically. If two nodes would end up with the same ID, a numeric suffix is added (e.g. `node_1`).

### Set as start node

Click **Make start node** to make this node the entry point for new calls. The button shows **Current start node** when this node is already the start. Only one node can be the start node at a time. The current start node shows the purple **Start** badge.

### Node type toggle

Switch between **LLM**, **Static** and **Router** at the top of the node inspector. Switching to Static reveals the **Spoken message** field and hides the LLM-only fields; Router hides the prompt and speech fields entirely.

### Prompt (LLM nodes)

The instruction given to the response LLM when the conversation is in this node. Write exactly what the agent should do and say at this step.

```
Collect the customer's 10-digit order number.

ASK: 'Can you please share your 10-digit order number?'

VALIDATION:
- Accept only numeric input, exactly 10 digits.
- If the customer gives fewer or more digits, ask once more.
- After 2 failed attempts, offer to transfer to a human agent.
```

### Spoken message (static nodes)

The exact text to speak. Audio is pre-generated from this text using the agent's configured TTS voice when the agent is saved. Changing this field requires a re-save to regenerate the cache.

### End call after this message (static nodes)

Hangs up as soon as the spoken message has finished playing, for a static goodbye that ends the call. The switch is only available on a static node with no transitions, and adding a transition turns it off. A node with it on shows an **Ends call** badge on the canvas. See [Static nodes](https://www.bolna.ai/docs/graph-agent/static-nodes.md#ending-the-call-after-a-static-message).

### Examples

Optional per-language example responses. Guides tone and phrasing without restricting the LLM. Add entries for each language code your agent supports (e.g. `en`, `hi`).

### Function call (LLM nodes)

Forces the response LLM's `tool_choice` to the selected tool when the node is entered. Use this on transfer nodes so the LLM always calls the transfer function without waiting for the user to ask.

### Knowledge base (LLM nodes)

Attach one or more knowledge bases to this node. On every turn while the conversation is on this node, the user's message is used to retrieve relevant chunks from the selected knowledge base and inject them into the LLM's context. See [Tools & RAG](https://www.bolna.ai/docs/graph-agent/tools-and-rag.md).

### Routing model

The routing LLM decides which transition to take when the conversation leaves this node. Leave the dropdown on **Inherit from agent** to use the agent's routing model, or pick a model to override it for this node — a cheaper model where the branch is obvious, a stronger one where the classification is hard.

Only the model is overridden. The routing call still runs on the agent's routing provider and credentials, so the dropdown lists only the models that provider serves.

> [!NOTE]
>
> If a saved override is no longer offered by the provider, it stays selected and is marked **(unavailable)**. Pick another model or switch back to inherit before saving.

### LLM overrides (LLM nodes)

Override the agent-level LLM settings for just this node.

| Field | What it overrides |
| - | - |
| Reasoning effort | For supported models. The control offers only the values the selected model accepts |
| Model & provider | LLM provider and specific model name |
| Temperature | Response creativity (0.0–2.0). GPT-5 models accept only `1` |
| Max tokens | Cap on response length. On GPT-5 models this budget is shared with reasoning tokens |

### Auto-replay on silence

When enabled, the node replays automatically after a configurable number of seconds of user silence. The `_silence_repeats` counter increments on each replay and can be used in expression transitions to escalate (transfer, hang up). See [Static nodes](https://www.bolna.ai/docs/graph-agent/static-nodes.md) for a full example with the expression pattern.

### Words to interrupt (override)

Sits directly below **Auto-replay on silence** on LLM and static nodes. Off by default, so the node inherits the agent-level **Number of words for interruption** from [Agent setup](https://www.bolna.ai/docs/graph-agent/settings.md). Turn the toggle on to set a threshold for this node only — 0 to 10 words, starting at 3.

Setting it to **0** disables interruption on that node entirely: the agent finishes speaking no matter what the caller says. Use that on a fixed disclaimer or legal message that has to play in full.

***

## Duplicating a node

Open the node inspector and click **Duplicate** at the top of the inspector. A copy of the node is placed on the canvas with all the same settings. The copy gets a new unique ID (original ID + `_copy` suffix or a numeric suffix).

***

## Deleting a node

Open the node inspector and click **Delete** at the top of the inspector. Deleting a node also removes all transitions that point **to** that node. Transitions that **leave** the node (its outgoing edges) are removed too.

> [!WARNING]
>
> Node deletion cannot be undone via Cmd+Z. Confirm before deleting.

***

## Transitions list

The **Transitions** section in the node inspector lists every outgoing transition from that node. It appears below the Prompt and Examples fields. Each row shows the target node and the transition type. Click a row to select the transition and open the edge inspector.

To add a new transition from the node inspector, click **Transition** at the top of the inspector.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
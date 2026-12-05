> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Graph agents

> Graph agents split a voice AI call into nodes, each with its own instructions and transition rules, instead of one large prompt. Learn how they work.

A graph agent breaks a phone conversation into discrete **nodes**, each with its own purpose, instructions, and transition rules. Instead of one giant prompt that has to handle everything, you define exactly what the agent does at each step and exactly when it moves to the next one.

![Graph agent editor in the Bolna dashboard with the node canvas and its labeled transitions, the editor toolbar, and the Inspector open on the Agent setup tab listing Agent Basics, Languages and Voice, LLM, Conversation Settings, Knowledge Base and Advanced JSON](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/graph-agent/graph_agents_introduction.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=ef30770cc8c970bea1948df1f4c86fc4)

> [card] Predictable
>
> Conversations follow explicit paths. Every transition is a rule you defined.

> [card] Easy to debug
>
> When something breaks, you know which node failed and why.

> [card] Easy to update
>
> Change one node without touching the rest of the flow.

> [card] Lower cost
>
> Deterministic edges and static nodes skip the LLM entirely.

## When to use a graph agent

> [!TIP]
>
> Pick a graph agent when the call has discrete stages with different objectives (greet, qualify, collect, confirm, close), or when you need deterministic transitions (time of day, retry count, external events). For a single-objective agent that just answers questions, a regular `simple_llm_agent` is enough.

***

## Core concepts

### Nodes

A node is one step in the conversation. Each node has one clear job.

| Field | Type | Description |
| - | - | - |
| `id` | string | Unique identifier. Referenced by edges and `current_node_id`. |
| `prompt` | string | Instruction given to the response LLM when the conversation is in this node. |
| `edges` | array | Possible transitions out of this node. |
| `examples` | object | Sample responses per language (`"en"`, `"hi"`). Guides tone and phrasing. |
| `node_type` | string | `"llm"` (default), `"static"`, or `"router"`. See [Static Nodes](https://www.bolna.ai/docs/graph-agent/static-nodes.md) and [Router Nodes](https://www.bolna.ai/docs/graph-agent/router-nodes.md). |
| `static_message` | string | Required when `node_type == "static"`. Pre-cached audio plays at runtime. |
| `description` | string | Optional. On a `"router"` node, used as the routing objective (a router has no `prompt`). |
| `repeat_after_silence_seconds` | number | Auto-replay the node after N seconds of user silence. Works on LLM and static nodes. |
| `number_of_words_for_interruption` | number | Minimum words the caller must speak to interrupt this node, overriding the agent-level setting. `0` disables interruption on the node. Works on LLM and static nodes. |
| `routing_model` | string | Optional per-node routing LLM, overriding the top-level `routing_model`. Runs on the agent's `routing_provider`. Not accepted when the graph routes on a decision model. |
| `function_call` | string | Forces the response LLM's `tool_choice` to this tool when the node is entered (e.g. transfer nodes). On a static node with no transitions, `"end_call"` hangs up once the message has played. See [Static nodes](https://www.bolna.ai/docs/graph-agent/static-nodes.md#ending-the-call-after-a-static-message). |
| `rag_config` | object | Optional per-node knowledge base. See [Tools & RAG](https://www.bolna.ai/docs/graph-agent/tools-and-rag.md). |

### Edges

Edges define how the conversation moves from one node to the next.

```json theme={"system"}
{
  "to_node_id": "order_status",
  "condition": "Customer provides a valid order number"
}
```

If no edge matches, the agent stays on the current node and re-asks naturally. There are four edge types: LLM (default), expression, unconditional, and event. Full reference on [Edges & Routing](https://www.bolna.ai/docs/graph-agent/edges-and-routing.md).

### Routing

After every customer message, a routing LLM evaluates the available LLM-typed edges on the current node and picks the best match.

> [!NOTE]
>
> Expression and unconditional edges are evaluated **before** the routing LLM runs. If a deterministic rule matches, the transition fires instantly with zero latency and zero cost. The routing LLM is only invoked when no deterministic rule matches.

#### Routing on a decision model

Instead of a routing LLM, a graph can route on a decision model (Jev, GPT-6 Luna Decisions or Gemini Decision 1): one call scores every edge against the conversation and returns the chosen edge with a confidence. See [Decision-model routing](https://www.bolna.ai/docs/graph-agent/decision-models.md).

***

## Where graph agent config lives

Graph-agent fields live in `llm_agent.llm_config`, nested under `tools_config` in your conversation task. `agent_type` sits one level up, on `llm_agent` itself:

```
agent_config
  └── tasks[]
        └── tools_config
              └── llm_agent
                    ├── agent_type: "graph_agent"
                    └── llm_config      ← graph agent config goes here
                          ├── agent_information
                          ├── routing_instructions
                          ├── current_node_id
                          └── nodes[]
```

See [Full example](https://www.bolna.ai/docs/graph-agent/full-example.md) for a complete payload.

### `llm_config` fields

| Field | Description |
| - | - |
| `agent_information` | Global system prompt. Persona, language rules, guardrails. Applied to every node. |
| `routing_instructions` | Prompt given to the routing LLM. Prepended to every routing request. Supports `{{variable}}` substitution from `context_data`. |
| `current_node_id` | Starting node when a new call begins. |
| `nodes` | Array of all node objects. |
| `rag_config` | Optional global knowledge base. Nodes without their own `rag_config` fall back to this. See [Tools & RAG](https://www.bolna.ai/docs/graph-agent/tools-and-rag.md). |
| `variable_types` | Optional map of `{variable: type}` that types values used in expression edges (`"string"`, `"number"`, `"boolean"`). See [Edges & Routing](https://www.bolna.ai/docs/graph-agent/edges-and-routing.md#typed-variables). |
| `model` | Response LLM. Defaults to `gpt-4.1-mini`. |
| `routing_provider` | Provider for the routing LLM, or a decision model (`typesafe`, `openai-decisions`, `gemini-decisions`; see [Decision-model routing](https://www.bolna.ai/docs/graph-agent/decision-models.md)). Defaults to `groq` when a Groq key is configured, otherwise `openai`. |
| `routing_model` | Routing LLM. Defaults to `gpt-4.1-mini` on OpenAI and Azure, `llama-3.3-70b-versatile` on Groq, and the provider's own model on a decision provider. |
| `routing_max_tokens` | Cap on routing response tokens. Defaults: 250 (non-GPT-5), 150 (GPT-5). |
| `routing_reasoning_effort` | GPT-5 routing models only. Accepted values differ per model, see the [per-model table](https://www.bolna.ai/docs/openai-llm.md#reasoning-effort). Omit it to get `low` on `gpt-5.1` and later through OpenAI, where the router reasons before it picks an edge, and otherwise the lowest-latency effort the routing model supports. Not accepted with a decision provider. |

The response LLM takes the same `llm_config` fields as a simple agent, so a graph agent on a GPT-5 model must also send `"temperature": 1` and follow the same `reasoning_effort` rules. See [OpenAI](https://www.bolna.ai/docs/openai-llm.md).

> [!WARNING]
>
> `minimal` is not a universal value. It is accepted only on `gpt-5`, `gpt-5-mini` and `gpt-5-nano`; on `gpt-5.1` and later the equivalent is `none`, and sending `minimal` is rejected.

### `agent_information` is the identity layer

This prompt is applied to every node. Use it for persona, response rules (max sentence count, language switching), pronunciation rules, and hard guardrails.

> [!WARNING]
>
> `agent_information` is sent with every LLM call. Keep it focused. Save specifics for individual node prompts.

***

## Writing effective node prompts

A well-written `prompt` includes the node's purpose, the exact question to ask, validation rules, a fallback, and any voice formatting rules.

**Weak:**

```
Get the order number from the customer.
```

**Strong:**

```
Collect the customer's 10-digit order number.

ASK: 'Can you please share your 10-digit order number?'

VALIDATION:
- Accept only numeric input, exactly 10 digits.
- Expand spoken phrases: 'double four' becomes 'four four'.
- If the customer gives fewer or more digits, ask once more politely.
- After 2 failed attempts, offer to transfer to a live agent.

FORMAT: Confirm the number in groups of 3-3-4 with a short pause between groups.
Spell each digit as a word. Never use numerals in speech.
```

> [!TIP]
>
> **One node, one job.** A node that collects an order number should only collect the order number. Don't also ask for the customer's name or call reason in the same node.

***

> [!TIP]
>
> You can also build and edit graph agents from Claude, Cursor, or any MCP client. The [Bolna MCP server](https://www.bolna.ai/docs/mcp-server.md) has `create_graph_agent`, `get_graph_agent`, `update_graph_agent`, and `validate_graph_agent` tools, which check the graph against the editor's [validation](https://www.bolna.ai/docs/graph-agent/validation.md) rules before saving. See the [tool list](https://www.bolna.ai/docs/mcp-tool-list.md#graph-agents).

## Next steps

> [card] [Edges & routing](https://www.bolna.ai/docs/graph-agent/edges-and-routing.md)
>
> Edge types, expression operators, built-in variables, inline data extraction.

> [card] [Static nodes](https://www.bolna.ai/docs/graph-agent/static-nodes.md)
>
> Pre-cached audio messages with auto-replay on user silence.

> [card] [Router nodes](https://www.bolna.ai/docs/graph-agent/router-nodes.md)
>
> Silent dispatch nodes that route to the right node in one turn without speaking.

> [card] [Event injection](https://www.bolna.ai/docs/graph-agent/event-injection.md)
>
> Drive transitions and proactive speech from external events via REST.

> [card] [Tools & RAG](https://www.bolna.ai/docs/graph-agent/tools-and-rag.md)
>
> Call transfer, custom API tools, per-node knowledge bases.

> [card] [Debugging](https://www.bolna.ai/docs/graph-agent/debugging.md)
>
> Routing logs, common scenarios, and how to fix them.

> [card] [Full example](https://www.bolna.ai/docs/graph-agent/full-example.md)
>
> Complete annotated JSON skeleton showing every feature end-to-end.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Skills reference

> Reference table of all 21 Bolna Skills, grouped into build, make calls, monitor, and advanced categories, each with the exact skill name and what it does.

Every skill below can be installed on its own with `npx skills add bolna-ai/skills --skill <name>`, or all together per [Installation](https://www.bolna.ai/docs/build-with-ai/installation.md).

## Build agents

| Skill | Description |
| - | - |
| `setup-api-key` | Generate, store, and verify your `BOLNA_API_KEY` |
| `add-provider` | Bring your own OpenAI, Anthropic, Azure, ElevenLabs, Cartesia, Sarvam, Deepgram, Twilio, Plivo, Vobiz, or Exotel credentials |
| `create-agent` | Create a voice agent end-to-end — LLM, voice, transcriber, telephony, knowledge bases, and function tools |
| `manage-agents` | List, update, delete, or stop queued calls for an agent |
| `prompt-writing` | Author production voice prompts — sectioned structure, Hindi-first/English-second scripted lines, FAQ in YAML, multilingual entries with per-language STT/TTS |

## Make calls

| Skill | Description |
| - | - |
| `make-call` | Place a single outbound call — immediate or scheduled, with dynamic variables, voice overrides, and auto-retry |
| `create-batch` | Run CSV-driven outbound campaigns at scale — schedule, monitor, stop |
| `migrate-call-to-workflow` | Move an existing `/call` integration onto a [workflow](https://www.bolna.ai/docs/workflows/introduction): retries, routing and scheduling move into Bolna, and your code switches to the run endpoint |
| `setup-inbound` | Wire phone numbers to agents, with IVR menus, caller identification, and multilingual auto-switching |
| `manage-phone-numbers` | Search and buy US (Twilio) or India (Plivo, Vobiz) phone numbers |
| `setup-sip-trunk` | Set up a Legacy SIP trunk (deprecated) through the `/sip-trunks` API. For a new SIP trunk, follow [Connect your carrier](https://www.bolna.ai/docs/sip-trunking/connect-carrier.md) or use the [SIP trunk MCP tools](https://www.bolna.ai/docs/mcp-tool-list.md#sip-trunks) |

## Monitor and improve

| Skill | Description |
| - | - |
| `get-executions` | Pull transcripts, recordings, costs, hangup codes, and raw logs from any call |
| `setup-webhook` | Stream call updates to your backend in real time for CRM sync and dashboards |
| `create-disposition` | Extract structured data from every transcript — lead quality, appointment times, sentiment, consent captured |
| `bolna-extraction-designer` | Design the extraction prompt and answer values for a disposition — 7-part prompt skeleton, naming conventions, archetypes, and anti-patterns |
| `manage-violations` | List compliance flags and submit evidence files for review |
| `debug-bolna-calls` | Symptom-to-fix runbook for slow responses, robotic voice, interruptions, missed webhooks, SIP no-audio, batch failures, and more |

## Advanced

| Skill | Description |
| - | - |
| `bolna-graph-agents` | Build deterministic, node-based call flows with LLM, expression, and event-driven transitions; push real-time events into live calls |
| `setup-tools` | Give agents function-calling tools — live transfer, Cal.com booking, any HTTP API, and DTMF keypad input |
| `create-knowledgebase` | Add RAG over PDFs or URLs, including multilingual document support |
| `manage-subaccounts` | Multi-tenant workspaces for agencies and enterprise teams, with auto-provisioned API keys |

> [card] [Skills repository](https://github.com/bolna-ai/skills)
>
> Browse the full source of every skill, report issues, or contribute

## Next steps

> [card] [Example prompts](https://www.bolna.ai/docs/build-with-ai/example-prompts.md)

> [card] [Skills](https://www.bolna.ai/docs/skills.md)


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Bolna voice AI agent APIs overview

> Explore Bolna Voice AI Agent APIs overview, featuring endpoints for creating, managing, and executing autonomous voice agents.

## Endpoints

```
POST /v2/agent
GET /v2/agent/:agent_id
PUT /v2/agent/:agent_id
PATCH /v2/agent/:agent_id
DELETE /v2/agent/:agent_id
GET /v2/agent/all
POST /v2/agent/:agent_id/stop
GET /v2/agent/:agent_id/pronunciation-dictionary-status
GET /v2/agent/:agent_id/versions
POST /v2/agent/:agent_id/versions
GET /v2/agent/:agent_id/versions/:agent_version_id
PUT /v2/agent/:agent_id/versions/:agent_version_id
PATCH /v2/agent/:agent_id/versions/:agent_version_id
DELETE /v2/agent/:agent_id/versions/:agent_version_id
POST /v2/agent/:agent_id/versions/:agent_version_id/set_current
```

See [Agent versions](https://www.bolna.ai/docs/api-reference/agent/v2/versions/overview) to save, test and roll back agent configurations.

## Agent object attributes

### `agent_config`

* `agent_name`  *string* **(required)**\

  Name of the agent

* `agent_welcome_message`  *string* **(required)**\

  Initial agent welcome message. You can pass dynamic values here using variables enclosed within `{}`

* `webhook_url`  *string* **(required)**\

  Get real-time details of the call progress and call data on a webhook. All supported events are listed in [Poll call data using webhooks](https://www.bolna.ai/docs/post-call/polling-call-status-webhooks)

* `tasks` *array* **(required)**\

  Definitions and configuration for the agentic tasks

### `agent_prompts` 

Prompts to be provided to the agent.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Bolna voice AI agent APIs overview (deprecated)

> Deprecated v1 agent APIs and the agent object attributes. Use the v2 agent APIs to create, read, update and list Bolna voice AI agents.

> [!WARNING]
>
> These APIs have now been deprecated.
>
> Please use the latest [**v2 APIs**](https://www.bolna.ai/docs/api-reference/agent/v2/overview).

## Endpoints

```
POST /agent
GET /agent/:agent_id
PUT /agent/:agent_id
PATCH /agent/:agent_id
GET /agent/all
```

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
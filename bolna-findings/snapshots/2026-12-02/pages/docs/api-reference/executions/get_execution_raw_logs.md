> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Retrieve voice AI execution raw logs API

> Fetch the step-by-step logs of a phone call execution by ID via the Bolna API: transcriber, LLM, voice and tool requests and responses with latency, optional LLM reasoning, and webhook deliveries.

Returns the same data as the **Execution logs** tab on the [Debugging](https://www.bolna.ai/docs/troubleshooting/debugging-runbook.md#execution-logs-tab) page: every request and response between Bolna and the transcriber, LLM, voice and your tools, in time order, followed by one `webhook` entry with the call's webhook deliveries.

## Reading the entries

| Field | What it holds |
| - | - |
| `created_at` | When the step happened, in UTC, as `YYYY-MM-DD HH:MM:SS.ffffff` with no time zone suffix |
| `component` and `type` | Which part of the pipeline the step belongs to, and whether it's a `request` to the provider or a `response` from it |
| `data` | The text sent or received, for example the transcript sent to the LLM or the reply sent to the voice |
| `latency` | How long the step took, **in seconds**, when it was measured |
| `tool_name` | The tool, on `function_call` rows |
| `rag_info` | The knowledge base sources searched and the context retrieved, on `llm` rows where the agent used a knowledge base |
| `graph_routing_info` | Which node a [graph agent](https://www.bolna.ai/docs/graph-agent/introduction) moved to and why, on `graph_routing` rows |

When **`component`** is **`llm`** and **`type`** is **`response`**, the assistant text is in **`data`**. If the model exposed traceable reasoning for that turn, **`reasoning_content`** is also set; otherwise the field is omitted. Use this to debug or display model thinking alongside the spoken reply.

## The webhook entry

The last entry has `component` `webhook`. Its `status` says whether deliveries were recorded:

| `status` | Meaning |
| - | - |
| `success` | Deliveries were recorded. `data` lists each one with `webhook_event`, `http_status_code`, `error`, `url` and `ts`. A recorded delivery can still have failed, so check `http_status_code` and `error`. |
| `no_data` | The agent has a webhook URL, but no deliveries were recorded for this call |
| `not_configured` | The agent has no webhook URL |

Webhook deliveries are kept for 14 days. For older calls the `webhook` entry is left out.

## When there are no logs

When no logs are stored for the execution, for example a call that was never placed, `data` holds only the `webhook` entry for a call from the last 14 days, and is `null` for an older call. `data` is also `null` if the logs couldn't be read. An `execution_id` that isn't a valid UUID, or that your account can't read, returns `404`.

For everything about a call in one request, including per-turn latency and the structured transcript, use [Get debug bundle](https://www.bolna.ai/docs/api-reference/executions/get_execution_debug.md).


## OpenAPI

````yaml GET /executions/{execution_id}/log
openapi: 3.1.0
info:
  title: Bolna API
  description: >-
    Use and leverage Bolna Voice AI using APIs through HTTP requests from any
    language in your applications and workflows.
  license:
    name: MIT
  version: 1.0.0
servers:
  - url: https://api.bolna.ai
    description: Production server
security:
  - bearerAuth: []
tags:
  - name: SIP trunks
    description: >-
      Bring-your-own-carrier SIP trunks, their gateways, carrier IPs and
      numbers.
paths:
  /executions/{execution_id}/log:
    get:
      description: >-
        Retrieve the step-by-step logs of an execution (transcriber, LLM,
        synthesizer and function-call requests and responses), followed by one
        `webhook` entry with the call's webhook deliveries. This is what the
        Debugging page's **Execution logs** tab shows.
      parameters:
        - in: path
          name: execution_id
          required: true
          schema:
            type: string
            format: uuid
          description: The unique `execution_id`
      responses:
        '200':
          description: >-
            The execution's logs. When no logs are stored, `data` holds only the
            `webhook` entry for a call from the last 14 days, and is `null` for
            an older call or when the logs could not be read.
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/AgentExecutionLogList'
        '400':
          description: unexpected error
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
        '404':
          description: >-
            The `execution_id` is not a valid UUID, or there is no execution
            with this ID that your account can read
          content:
            application/json:
              example:
                message: Agent execution not found
components:
  schemas:
    AgentExecutionLogList:
      properties:
        status:
          type: string
          example: success
          description: Status of the API response
        data:
          type: array
          nullable: true
          description: >-
            The log entries in time order, followed by one entry with
            `component` `webhook` for calls from the last 14 days. `null` when
            there is nothing to return.
          items:
            $ref: '#/components/schemas/AgentExecutionLog'
      title: Items
    Error:
      required:
        - error
        - message
      type: object
      properties:
        error:
          type: integer
          format: int32
        message:
          type: string
    AgentExecutionLog:
      properties:
        created_at:
          type: string
          example: '2026-11-26 05:14:37.123456'
          description: >-
            When the step happened, in UTC, as `YYYY-MM-DD HH:MM:SS.ffffff` with
            no time zone suffix. On the `webhook` entry, the time of the last
            delivery in ISO 8601.
        type:
          type: string
          enum:
            - request
            - response
          description: >-
            The log direction. `request` is Bolna to the provider, `response` is
            the provider back to Bolna.
        component:
          type: string
          description: >-
            The pipeline component, such as `transcriber`, `llm`, `synthesizer`,
            `function_call` or `graph_routing`. The last entry is always
            `webhook`.
          example: synthesizer
        provider:
          type: string
          example: openai
          description: >-
            The provider that handled the step. Synthesizer rows read
            `provider/model`. `bolna` on the `webhook` entry.
        data:
          description: >-
            The text sent or received. On the `webhook` entry, the list of
            webhook deliveries.
          oneOf:
            - type: string
              example: Hello world
            - type: array
              items:
                $ref: '#/components/schemas/AgentExecutionWebhookDelivery'
        latency:
          type: number
          example: 0.412
          description: How long the step took, in seconds, when it was measured
        tool_name:
          type: string
          description: The tool the row belongs to, on `function_call` rows
        rag_info:
          type: object
          description: >-
            The knowledge base sources searched and the context retrieved, on
            `llm` rows where the agent used a knowledge base
        graph_routing_info:
          type: object
          description: Which node a graph agent moved to and why, on `graph_routing` rows
        reasoning_content:
          type: string
          description: >-
            Optional model reasoning or thinking summary for this log entry.
            Present only when `component` is `llm`, `type` is `response`, and
            the provider returned traceable reasoning (e.g. OpenAI reasoning
            summaries or Gemini thoughts). Omitted when not available.
          example: '**Defining the topic**\n\nPlanning a short, conversational reply...'
        status:
          type: string
          enum:
            - success
            - no_data
            - not_configured
          description: >-
            On the `webhook` entry only. `success` means deliveries were
            recorded, whatever their result; read each delivery's
            `http_status_code` and `error`. `no_data` means a webhook URL is
            configured but nothing was recorded, and `not_configured` means the
            agent has no webhook URL. Webhook deliveries are kept for 14 days,
            so for older calls the `webhook` entry is left out.
      type: object
    AgentExecutionWebhookDelivery:
      properties:
        webhook_event:
          type: string
          description: The call event that was sent
        http_status_code:
          type: integer
          nullable: true
          description: The HTTP status code your server returned
        error:
          nullable: true
          description: Why the delivery failed, when it did
        url:
          type: string
          description: The webhook URL the event was sent to
        ts:
          type: string
          description: When the event was sent, in ISO 8601
      type: object
  securitySchemes:
    bearerAuth:
      type: http
      scheme: bearer

````

This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
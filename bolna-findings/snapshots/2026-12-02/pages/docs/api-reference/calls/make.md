> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Make voice AI call API

> Learn how to initiate outbound phone calls using Bolna Voice AI agents. Start making phone calls using the agent ID and recipient's phone number.

Places an outbound call from a Bolna agent to a phone number. Returns an `execution_id` you use to track and retrieve the call result.

## Minimal example

Only two fields are required — `agent_id` and `recipient_phone_number`. Omit `from_phone_number` to use your account's default number.

```json Minimal request theme={"system"}
{
  "agent_id": "123e4567-e89b-12d3-a456-426655440000",
  "recipient_phone_number": "+919876543210"
}
```

```json Response theme={"system"}
{
  "message": "done",
  "status": "queued",
  "execution_id": "e7c1a2b3-4d5e-4f60-8a1b-2c3d4e5f6a7b"
}
```

## Realistic example with personalization

Pass `user_data` to inject variables into your agent's prompt and welcome message (e.g. `{{customer_name}}` in the prompt becomes "Asha"):

```json Request with personalization theme={"system"}
{
  "agent_id": "123e4567-e89b-12d3-a456-426655440000",
  "recipient_phone_number": "+919876543210",
  "from_phone_number": "+918035739222",
  "user_data": {
    "customer_name": "Asha",
    "appointment_day": "Friday"
  }
}
```

## Call a specific agent version

Calls use the agent's live version. Pass `agent_version_id` to run the call on another [agent version](https://www.bolna.ai/docs/api-reference/agent/v2/versions/overview) instead, for example to test a version before you [make it live](https://www.bolna.ai/docs/api-reference/agent/v2/versions/set_current.md). Get the `id` from [List agent versions](https://www.bolna.ai/docs/api-reference/agent/v2/versions/list.md) or from the response of [Save as new version](https://www.bolna.ai/docs/api-reference/agent/v2/versions/create.md).

```json Request on a version that isn't live theme={"system"}
{
  "agent_id": "123e4567-e89b-12d3-a456-426655440000",
  "agent_version_id": "7e775357-d9d3-4c82-a7d7-b7c3346caf79",
  "recipient_phone_number": "+919876543210"
}
```

The call runs on that version's prompts, voice, models and settings. Other calls, and the agent itself, keep using the live version. A version that doesn't exist, belongs to another agent or was deleted returns `404` with `Agent version not found.`

To compare versions on real calls, see [A/B test agent versions](https://www.bolna.ai/docs/agents/ab-testing.md).

## Tracking the call

Use the returned `execution_id` to poll `GET /executions/{execution_id}` for status. The call goes through these stages:

```
queued → initiated → ringing → in-progress → call-disconnected → completed
```

> [!WARNING]
>
> **Wait for `completed`, not `call-disconnected`.** The `call-disconnected` event fires the instant the line drops, but `conversation_duration`, `total_cost`, `recording_url`, and `extracted_data` are not yet populated. The `completed` event (a few seconds later) has all finalized fields. See [Get Execution](https://www.bolna.ai/docs/api-reference/executions/get_execution.md).

## Common 400 errors

| Message | Fix |
| - | - |
| `agent_id is required` | Include a valid UUID `agent_id` |
| `recipient_phone_number is required` | Phone number must be E.164 format, e.g. `+919876543210` |
| Invalid `from_phone_number` | Must be a number purchased in your Bolna account |

An `agent_version_id` that doesn't exist, belongs to another agent or was deleted returns `404` (see [Call a specific agent version](#call-a-specific-agent-version)).

## Calling from a newly bought number

Providers sometimes take up to 3 minutes to activate a number after you buy it. Until then, a call from it returns `429` with how long to wait:

```json 429 response theme={"system"}
{
  "message": "Phone number +918035739222 was bought recently and is still being activated. Retry after 95 seconds.",
  "retry_after_seconds": 95
}
```

No call is queued, so send the same request again after `retry_after_seconds`. A call with a `scheduled_at` after the number activates is accepted right away. A scheduled call that would dial before then gets the same `429`, and its message names the earliest time you can schedule it for.


## OpenAPI

````yaml POST /call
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
  /call:
    post:
      description: Initiate calls
      requestBody:
        description: Make a phone call from agent
        content:
          application/json:
            schema:
              required:
                - agent_id
                - recipient_phone_number
              properties:
                agent_id:
                  type: string
                  format: uuid
                  description: Agent `id` which will initiate the outbound call
                agent_version_id:
                  type: string
                  format: uuid
                  description: >-
                    Run this call on a specific [agent
                    version](/api-reference/agent/v2/versions/overview) instead
                    of the live one, for example to test a version before making
                    it live. Use an `id` from [List agent
                    versions](/api-reference/agent/v2/versions/list). Omit it to
                    use the live version. Returns `404` if the version doesn't
                    exist, belongs to another agent or was deleted.
                recipient_phone_number:
                  type: string
                  description: >-
                    Phone number of the recipient along with country code (in
                    [E.164](https://en.wikipedia.org/wiki/E.164) format)
                from_phone_number:
                  type: string
                  description: >-
                    Phone number of the sender along with country code (in
                    [E.164](https://en.wikipedia.org/wiki/E.164) format).
                    Optional — if omitted, Bolna uses the account's default
                    number.
                scheduled_at:
                  type: string
                  example: '2024-06-05T16:35:00.000+05:30'
                  description: >-
                    The scheduled date and time in ISO 8601 format with time
                    zone
                user_data:
                  type: object
                  description: >-
                    Additional user dynamic variables as defined in the agent
                    prompt
                  additionalProperties: true
                agent_data:
                  type: object
                  description: >-
                    Per-call overrides of the agent's configuration. `voice_id`
                    and `language` are supported, but not together: each
                    language speaks with its own configured voice.
                  properties:
                    voice_id:
                      type: string
                      description: >-
                        Voice to use for this call, from the same provider as
                        the agent's voice.
                    language:
                      type: string
                      example: hi
                      description: >-
                        Language a multilingual agent starts this call in. Must
                        be one of the agent's configured language keys (matched
                        case-insensitively). Returns `400` if the language isn't
                        configured, if the agent isn't multilingual, if
                        `user_data.agent_language` names a different language,
                        or if `voice_id` is also set. The `agent_language` key
                        in `user_data` does the same. See [Start a call in a
                        chosen
                        language](/customizations/start-call-in-language).
                retry_config:
                  type: object
                  description: >-
                    Configuration for auto-retry of failed calls. See
                    [auto-retry documentation](/outbound/auto-retry) for
                    details.
                  properties:
                    enabled:
                      type: boolean
                      default: false
                      description: Enable auto-retry for this call
                    max_retries:
                      type: integer
                      minimum: 1
                      maximum: 3
                      default: 3
                      description: Maximum retry attempts (1-3)
                    retry_on_statuses:
                      type: array
                      items:
                        type: string
                        enum:
                          - no-answer
                          - busy
                          - failed
                          - error
                      default:
                        - no-answer
                        - busy
                        - failed
                      description: Call statuses that trigger a retry
                    retry_on_voicemail:
                      type: boolean
                      default: false
                      description: Whether to retry if call reaches voicemail
                    retry_intervals_minutes:
                      type: array
                      items:
                        type: integer
                      default:
                        - 30
                        - 60
                        - 120
                      description: Delay in minutes before each retry attempt
                    prioritize_retries:
                      type: boolean
                      default: false
                      description: >-
                        Push the retry to the front of the dispatch queue once
                        its delay elapses, instead of queueing it behind pending
                        calls
                bypass_call_guardrails:
                  type: boolean
                  default: false
                  description: >-
                    Skip time validation checks and make call immediately
                    regardless of agent's calling_guardrails configuration
            examples:
              example-1:
                summary: Example of initiating a call
                value:
                  agent_id: 123e4567-e89b-12d3-a456-426655440000
                  recipient_phone_number: '+10123456789'
                  from_phone_number: '+19876543007'
                  scheduled_at: '2025-08-21T10:35:00+00:00'
                  user_data:
                    variable1: value1
                    variable2: value2
                    variable3: some phrase as value
                  agent_data:
                    voice_id: Sam
              example-2:
                summary: Start a multilingual agent's call in Hindi
                value:
                  agent_id: 123e4567-e89b-12d3-a456-426655440000
                  recipient_phone_number: '+919876543210'
                  user_data:
                    name: Asha
                  agent_data:
                    language: hi
              example-3:
                summary: Test a version that isn't live yet
                value:
                  agent_id: 123e4567-e89b-12d3-a456-426655440000
                  agent_version_id: 7e775357-d9d3-4c82-a7d7-b7c3346caf79
                  recipient_phone_number: '+919876543210'
        required: true
      responses:
        '200':
          description: agent status response
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/MakeCallStatus'
        '400':
          description: unexpected error
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
        '404':
          description: >-
            `agent_version_id` doesn't exist, belongs to another agent or was
            deleted
          content:
            application/json:
              example:
                message: Agent version not found.
        '429':
          description: >-
            `from_phone_number` is a number bought through Bolna that is still
            being activated. Providers sometimes take up to 3 minutes to
            activate a new number. No call is queued; send the request again
            after `retry_after_seconds`, or for a scheduled call, move
            `scheduled_at` to the time the message names.
          content:
            application/json:
              schema:
                type: object
                properties:
                  message:
                    type: string
                  retry_after_seconds:
                    type: integer
                    description: Seconds until the number can place calls
              examples:
                Number still activating:
                  summary: The from number was bought a minute ago
                  value:
                    message: >-
                      Phone number +918035739222 was bought recently and is
                      still being activated. Retry after 95 seconds.
                    retry_after_seconds: 95
components:
  schemas:
    MakeCallStatus:
      properties:
        message:
          type: string
          example: done
          description: Response message for the call initiated
        status:
          type: string
          enum:
            - queued
          example: queued
          description: Status of the call.
        execution_id:
          pattern: >-
            ^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}
          type: string
          example: 123e4567-e89b-12d3-a456-426614174000
          description: Unique `execution_id` or `call_id` identifier of the call.
      type: object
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
  securitySchemes:
    bearerAuth:
      type: http
      scheme: bearer

````

This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
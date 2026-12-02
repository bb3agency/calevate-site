> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Get all voice AI agent executions API

> Retrieve all executions performed by a specific agent using Bolna APIs. This endpoint provides a comprehensive history of the agent's calls and conversations.

## Pagination

This API supports pagination using the `page_number` and `page_size` query parameters. You can utilize `has_more` in the API response to determine if you should fetch the next page. You can learn more about it from the [pagination documentation](https://www.bolna.ai/docs/api-reference/pagination.md).

## Date filtering

> [!WARNING]
>
> The `from` and `to` query parameters are **required** to filter executions by date.

You can filter executions by their `created_at` timestamp using the `from` and `to` query parameters. The following rules apply:

* Both `from` and `to` are **required** and must be passed **together**.
* The maximum allowed range between `from` and `to` is **7 days**.
* Dates must be in **UTC ISO 8601** format (e.g. `2026-06-07T00:00:00.000Z`).

## Filter by agent version

Pass `agent_version_id` to return only the calls that ran on one [agent version](https://www.bolna.ai/docs/api-reference/agent/v2/versions/overview), for example to compare a version you're testing with the live one. Each execution also returns the `agent_version_id` it ran on.

```bash theme={"system"}
curl --request GET \
  --url 'https://api.bolna.ai/v2/agent/{agent_id}/executions?agent_version_id=7e775357-d9d3-4c82-a7d7-b7c3346caf79&from=2026-11-07T00:00:00.000Z&to=2026-11-14T00:00:00.000Z' \
  --header 'Authorization: Bearer <api_key>'
```

The filter works with the other filters and pagination, and `total` counts only the matching calls. To run an A/B test and compare its versions, see [A/B test agent versions](https://www.bolna.ai/docs/agents/ab-testing.md).


## OpenAPI

````yaml GET /v2/agent/{agent_id}/executions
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
  /v2/agent/{agent_id}/executions:
    get:
      description: Retrieve all executions by an agent
      parameters:
        - in: path
          name: agent_id
          required: true
          schema:
            type: string
            format: uuid
          description: The unique `id` of the agent
        - in: query
          name: page_number
          required: false
          schema:
            type: integer
            minimum: 1
            default: 1
          description: The page number to retrieve (starts from `1`)
        - in: query
          name: page_size
          required: false
          schema:
            type: integer
            default: 20
            minimum: 1
          description: Number of results per page. Maximum allowed is `50`.
        - in: query
          name: status
          required: false
          schema:
            type: string
            enum:
              - scheduled
              - queued
              - rescheduled
              - ringing
              - initiated
              - in-progress
              - call-disconnected
              - completed
              - balance-low
              - busy
              - no-answer
              - canceled
              - failed
              - stopped
              - error
            description: >-
              Fetch executions filtered by call status. [List of all call
              statuses](/post-call/list-phone-call-status).
        - in: query
          name: call_type
          required: false
          schema:
            type: string
            enum:
              - inbound
              - outbound
            description: Filter `inbound` calls or `outbound` calls.
        - in: query
          name: provider
          required: false
          schema:
            type: string
            enum:
              - twilio
              - plivo
              - exotel
              - vobiz
              - trunk
              - sip-trunk
              - web-call
              - websocket
              - whatsapp
            description: >-
              Filter by conversation provider. `trunk` is a SIP trunk call;
              `sip-trunk` is a Legacy SIP trunk (deprecated) call.
        - in: query
          name: answered_by_voice_mail
          required: false
          schema:
            type: boolean
            description: >-
              Filter by voicemail. `true` returns calls answered by voicemail;
              `false` returns every other call, including calls where voicemail
              detection recorded no result. Omit it to return both.
        - in: query
          name: batch_id
          required: false
          schema:
            type: string
            default: null
            description: Filter executions by a specific `batch_id`.
        - in: query
          name: agent_version_id
          required: false
          schema:
            type: string
            format: uuid
            example: 7e775357-d9d3-4c82-a7d7-b7c3346caf79
            description: >-
              Return only the executions that ran on this [agent
              version](/api-reference/agent/v2/versions/overview). Use an `id`
              from [List agent versions](/api-reference/agent/v2/versions/list).
              An `id` that isn't a UUID returns `422`.
        - in: query
          name: from
          required: true
          schema:
            type: string
            format: date-time
            example: '2025-05-07T00:00:00.000Z'
            description: >-
              Fetch executions where the `created_at` timestamp is greater than
              or equal to this UTC datetime in ISO 8601 format with UTC
              indication. **Required** — `from` and `to` must be passed
              together, and the range between them cannot exceed 7 days.
        - in: query
          name: to
          required: true
          schema:
            type: string
            format: date-time
            example: '2025-05-14T00:00:00.000Z'
            description: >-
              Fetch executions where the `created_at` timestamp is less than or
              equal to this UTC datetime in ISO 8601 format with UTC indication.
              **Required** — `from` and `to` must be passed together, and the
              range between them cannot exceed 7 days.
      responses:
        '200':
          description: List of all executions by an agent sorted by last run
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/AgentExecutionV2List'
        '400':
          description: unexpected error
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
components:
  schemas:
    AgentExecutionV2List:
      properties:
        page_number:
          type: number
          format: integer
          description: >-
            The current page number returned in the response. Matches the
            `page_number` requested in the query.
        page_size:
          type: number
          format: integer
          description: >-
            The number of records returned per page. Matches the `page_size`
            specified in the request.
        total:
          type: number
          format: integer
          description: Number of total executions
        has_more:
          type: boolean
          description: Whether there are more records or not
        data:
          items:
            $ref: '#/components/schemas/AgentExecution'
          type: array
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
    AgentExecution:
      properties:
        id:
          type: string
          format: uuid
          example: e7c1a2b3-4d5e-4f60-8a1b-2c3d4e5f6a7b
          description: Unique identifier for the execution
        agent_id:
          type: string
          format: uuid
          description: Unique `id` of the agent
        agent_version_id:
          type: string
          format: uuid
          nullable: true
          example: 7e775357-d9d3-4c82-a7d7-b7c3346caf79
          description: >-
            `id` of the [agent
            version](/api-reference/agent/v2/versions/overview) that ran the
            call. `null` for calls made before versions were recorded on each
            call.
        batch_id:
          type: string
          pattern: ^[a-f0-9]{32}$
          example: baab7cdc833145bf8dd260ff1f0a3f21
          description: Unique `id` of the batch
        conversation_duration:
          type: number
          format: float
          description: Total time duration for the conversation (in seconds)
        total_cost:
          type: number
          format: float
          description: Total cost incurred by this execution in cents
        status:
          type: string
          enum:
            - scheduled
            - queued
            - rescheduled
            - initiated
            - ringing
            - in-progress
            - call-disconnected
            - completed
            - balance-low
            - busy
            - no-answer
            - canceled
            - failed
            - stopped
            - error
          description: >-
            Current status of the call. Typical progression: `queued → initiated
            → ringing → in-progress → call-disconnected → completed`.
            **Important:** `call-disconnected` fires the instant the line drops,
            before duration, cost, recording URL, and extracted_data are
            finalized. The true terminal state is `completed` (or `no-answer`,
            `busy`, `failed`, `canceled`, `stopped`, `error`, `balance-low`).
            Always wait for `completed` before reading those fields.
        termination_reason:
          $ref: '#/components/schemas/TerminationReason'
          description: >-
            What happened to the call attempt, whether or not it was placed.
            `null` while the call is in progress and for executions created
            before it was introduced on 26 October 2026. See [Termination
            reasons](/post-call/termination-reasons).
        error_message:
          type: string
          description: Associated error message (if any)
        answered_by_voice_mail:
          type: boolean
          description: If the call was answered by voice mail
        transcript:
          type: string
          description: Transcription of the execution
        created_at:
          type: string
          format: date-time
          example: '2024-01-23T01:14:37Z'
          description: Timestamp of agent execution
        updated_at:
          type: string
          format: date-time
          example: '2024-01-29T18:31:22Z'
          description: Last updated timestamp for the execution
        cost_breakdown:
          $ref: '#/components/schemas/CostBreakdown'
          description: Breakdown of the costs in cents
        telephony_data:
          $ref: '#/components/schemas/TelephonyData'
          description: Telephony call data
        transfer_call_data:
          $ref: '#/components/schemas/TransferCallData'
          description: Telephony call data
        batch_run_details:
          $ref: '#/components/schemas/BatchRunData'
          description: Batch information
        summary:
          type: string
          nullable: true
          description: >-
            AI-generated summary of the call. Populated only when the agent's
            `call_summary_enabled` toggle is on; `null` otherwise. The same text
            also appears in `extracted_data` under `General > Call Summary` with
            only a `subjective` value.
        extracted_data:
          type: object
          nullable: true
          description: >-
            Extracted data in JSON format which was mentioned in the agent
            `extraction_prompt`
          example:
            user_interested: true
            callback_user: false
            address: 42 world lane
            salary_expected: 42 bitcoins
        node_extracted_data:
          type: object
          nullable: true
          description: >-
            Graph agents only: the values the agent's edge `parameters`
            collected during the call, the latest value per key. `null` for
            other agents.
          example:
            availability: 'Yes'
            callback_hour: 18
        context_details:
          type: object
          description: >-
            Custom variable data injected in the call. For batch executions, the
            sub-object `context_details.recipient_data` contains every
            non-`contact_number` column from the uploaded CSV row (e.g.
            `{"customer_name": "Asha", "appointment_day": "Friday"}`).
      type: object
    TerminationReason:
      type: string
      nullable: true
      description: >-
        What happened to a call attempt. `destination_hung_up` appears only on
        the transfer leg. See [Termination
        reasons](/post-call/termination-reasons) for the meaning of each value.
      example: user_hung_up
      enum:
        - user_hung_up
        - agent_ended_call
        - call_transferred
        - inactivity_timeout
        - max_duration_reached
        - voicemail_reached
        - agent_llm_error
        - agent_transcription_error
        - agent_voice_error
        - agent_realtime_error
        - agent_network_error
        - destination_hung_up
        - no_answer
        - dial_timeout
        - abandoned
        - ivr_not_completed
        - busy
        - declined
        - invalid_number
        - number_unreachable
        - network_error
        - number_blocked
        - insufficient_balance
        - provider_account_balance
        - account_suspended
        - rate_limited
        - concurrency_limit_reached
        - caller_id_rejected
        - inbound_not_allowed
        - provider_error
        - platform_error
        - canceled_via_api
        - unknown
    CostBreakdown:
      properties:
        llm:
          type: number
          format: float
          description: Total cost incurred by the LLM in cents
          example: 4.2
        network:
          type: number
          format: float
          description: Total telephony cost in cents
          example: 1.2
        platform:
          type: number
          format: float
          description: Bolna platform cost in cents
          example: 2
        synthesizer:
          type: number
          format: float
          description: Total cost incurred by the Synthesizer provider in cents
          example: 6.8
        transcriber:
          type: number
          format: float
          description: Total cost incurred by the Transcriber provider in cents
          example: 0.7
    TelephonyData:
      properties:
        duration:
          type: string
          pattern: ^\d+$
          description: Total duration of the call in seconds
          example: 42
        to_number:
          type: string
          example: '+10123456789'
          description: >-
            Phone number of the recipient along with country code (in
            [E.164](https://en.wikipedia.org/wiki/E.164) format)
        from_number:
          type: string
          example: '+19876543007'
          description: Phone number of the sender
        recording_url:
          type: string
          format: uri
          description: Recording URL for the telephone call
          example: https://example.com/recording.mp3
        hosted_telephony:
          type: boolean
          description: Whether the call was made using Bolna telephony
        provider_call_id:
          type: string
          description: >-
            Unique ID of the call from the Telephony Provider (like Twilio,
            Plivo, Vonage, etc.)
          example: CA42fb13614bfcfeccd94cf33befe14s2f
        call_type:
          type: string
          enum:
            - outbound
            - inbound
          description: The call was an incoming or outgoing call
        provider:
          type: string
          enum:
            - twilio
            - plivo
          description: The telephony call provider
        hangup_by:
          type: string
          description: Source for call hungup
          example: Caller
        hangup_reason:
          type: string
          example: Normal Hangup
          description: Reason of the hungup
        hangup_provider_code:
          type: integer
          example: 4000
          description: Provider specific code for hangup
        ring_duration:
          type: integer
          description: >-
            Duration in seconds the phone rang before it was answered or the
            call ended
          example: 17
        post_dial_delay:
          type: integer
          description: Delay in seconds between dialing and the first ring
          example: 1
        to_number_carrier:
          type: string
          description: The telecom carrier of the recipient's phone number
          example: Reliance Jio Infocomm Ltd (RJIL)
    TransferCallData:
      properties:
        provider_call_id:
          type: string
          description: >-
            Unique ID of the call from the Telephony Provider (like Twilio,
            Plivo, Vonage, etc.)
          example: CA42fb13614bfcfeccd94cf33befe14s2f
        status:
          type: string
          description: Status of this transferred call
          enum:
            - completed
            - call-disconnected
            - no-answer
            - busy
            - failed
            - in-progress
            - canceled
            - balance-low
            - queued
            - ringing
            - initiated
        duration:
          type: string
          description: Total duration of this transferred call in seconds
          example: 42
        cost:
          type: number
          format: float
          description: Total cost incurred for this transferred call
        to_number:
          type: string
          example: '+10123456789'
          description: >-
            Phone number of the recipient along with country code (in
            [E.164](https://en.wikipedia.org/wiki/E.164) format)
        from_number:
          type: string
          example: '+19876543007'
          description: Phone number which is making the transfer call
        recording_url:
          type: string
          format: uri
          description: Recording URL for the transferred call
          example: https://example.com/recording.mp3
        hangup_by:
          type: string
          description: Source for transfer call hungup
          example: Caller
        hangup_reason:
          type: string
          example: Normal Hangup
          description: Reason of the transfer call hungup
        hangup_provider_code:
          type: integer
          example: 4000
          description: Provider specific code for transfer call hangup
        termination_reason:
          $ref: '#/components/schemas/TerminationReason'
          description: >-
            How the transfer leg ended, in the same vocabulary as the
            execution's `termination_reason`. See [Termination
            reasons](/post-call/termination-reasons).
    BatchRunData:
      properties:
        status:
          type: string
          enum:
            - scheduled
            - queued
            - rescheduled
            - initiated
            - ringing
            - in-progress
            - call-disconnected
            - completed
            - balance-low
            - busy
            - no-answer
            - canceled
            - failed
            - stopped
            - error
          description: Status of the call initiated using batch
          example: completed
        created_at:
          type: string
          format: date-time
          example: '2024-01-23T01:14:37Z'
          description: Timestamp of the execution created by the batch
        updated_at:
          type: string
          format: date-time
          example: '2024-01-29T18:31:22Z'
          description: Last updated timestamp for the execution
        retried:
          type: number
          format: integer
          description: Number of retries made by the batch after initial attempt
          example: 0
  securitySchemes:
    bearerAuth:
      type: http
      scheme: bearer

````

This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
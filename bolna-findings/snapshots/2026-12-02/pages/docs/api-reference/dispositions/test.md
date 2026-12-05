> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Test dispositions API

> Run every disposition linked to an agent against a sample transcript via POST to preview grouped extraction results before making live calls.

Runs **all dispositions linked to the specified agent** against a provided transcript and returns the grouped results. Useful for validating your disposition setup before going live.

The response `extracted_data` is grouped by category and disposition name, in the same format as post-call execution data, `status` and `status_reason` included.

[Follow-up categories](https://www.bolna.ai/docs/api-reference/extraction-categories/overview#run-rules) run as they would after a real call, so a follow-up whose parent answer doesn't match comes back with `status: "skipped"`. Start rules always pass here, since a transcript carries no call duration or voicemail result.


## OpenAPI

````yaml POST /v2/agent/{agent_id}/dispositions/test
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
  /v2/agent/{agent_id}/dispositions/test:
    post:
      description: >-
        Run all dispositions linked to the specified agent against a provided
        transcript and return the grouped results. Useful for validating your
        disposition setup before going live.
      parameters:
        - in: path
          name: agent_id
          required: true
          schema:
            type: string
            format: uuid
          description: The agent whose dispositions will be evaluated.
      requestBody:
        description: Transcript to evaluate against the agent's dispositions.
        content:
          application/json:
            schema:
              $ref: '#/components/schemas/DispositionTestRequest'
        required: true
      responses:
        '200':
          description: Grouped disposition results
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/DispositionTestResponse'
        '403':
          description: Access denied — agent does not belong to your account
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
        '404':
          description: Invalid or unknown `agent_id`
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
        '500':
          description: Internal server error
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
components:
  schemas:
    DispositionTestRequest:
      type: object
      description: Request body for testing an agent's dispositions against a transcript.
      required:
        - transcript
      properties:
        transcript:
          type: string
          maxLength: 50000
          description: The call transcript to run dispositions against.
          example: >-
            Agent: Hi, how can I help you today? Customer: I am interested in
            your enterprise plan and would like to know more about pricing.
        call_date:
          type: string
          format: date-time
          description: Optional ISO 8601 date/datetime string for temporal context.
          example: '2026-04-01T10:00:00Z'
    DispositionTestResponse:
      type: object
      description: >-
        Grouped disposition results in the same format as post-call execution
        data.
      properties:
        extracted_data:
          type: object
          description: >-
            Results grouped by category and disposition name. Each leaf contains
            `subjective` (free-text) and/or `objective` (pre-defined value)
            fields, plus `status` and `status_reason`.
          additionalProperties:
            type: object
            additionalProperties:
              type: object
              properties:
                subjective:
                  type: string
                objective:
                  type: string
                status:
                  type: string
                  description: >-
                    `completed` when the model answered, `skipped` when the
                    disposition was never asked. Treat an unrecognized value as
                    not answered.
                status_reason:
                  type: string
                  nullable: true
                  description: >-
                    Why the disposition was skipped. A test skips only
                    follow-ups, so this is `parent_mismatch` or
                    `parent_missing`. `null` when `status` is `completed`.
          example:
            Lead Quality:
              Call Outcome:
                subjective: >-
                  Customer expressed strong interest and asked about enterprise
                  pricing.
                objective: interested
                status: completed
                status_reason: null
            Escalation:
              Agent Handover Needed:
                subjective: ''
                objective: 'No'
                status: completed
                status_reason: null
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
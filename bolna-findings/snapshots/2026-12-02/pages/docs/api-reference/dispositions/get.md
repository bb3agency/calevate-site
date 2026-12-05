> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Get disposition API

> Retrieve a single disposition by ID via GET /dispositions/{disposition_id}, optionally scoped to a specific agent for ownership checks.



## OpenAPI

````yaml GET /dispositions/{disposition_id}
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
  /dispositions/{disposition_id}:
    get:
      description: >-
        Retrieve a single disposition by ID, optionally scoped to a specific
        agent.
      parameters:
        - in: path
          name: disposition_id
          required: true
          schema:
            type: string
            format: uuid
          description: The ID of the disposition to retrieve.
        - in: query
          name: agent_id
          required: false
          schema:
            type: string
            format: uuid
          description: >-
            If provided, returns the disposition only if it is linked to this
            agent.
      responses:
        '200':
          description: Disposition found
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Disposition'
        '403':
          description: Access denied — disposition or agent does not belong to your account
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
        '404':
          description: Disposition not found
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
    Disposition:
      type: object
      description: >-
        An LLM-powered post-call classifier that labels call outcomes from
        transcripts.
      properties:
        id:
          type: string
          format: uuid
          description: Unique identifier for the disposition.
          example: 3fa85f64-5717-4562-b3fc-2c963f66afa6
        name:
          type: string
          description: Display name shown in results.
          example: Call Outcome
        question:
          type: string
          description: The prompt sent to the LLM to evaluate the transcript.
          example: What was the outcome of the call?
        category:
          type: string
          description: >-
            Name of the extraction category this disposition belongs to. Mirrors
            the category's `name`.
          default: General
          example: Lead Quality
        category_id:
          type: string
          format: uuid
          nullable: true
          description: >-
            ID of the extraction category this disposition belongs to. `null`
            for platform-managed dispositions.
          example: 9b2e8f10-4c7d-4e2a-9f31-6a8d5c1b0e42
        model:
          type: string
          description: >-
            LLM model label on the disposition. The extraction pass runs on the
            category's model.
          default: gpt-4.1-mini
          example: gpt-4.1-mini
        is_subjective:
          type: boolean
          description: Enables free-text response.
          default: false
          example: true
        is_objective:
          type: boolean
          description: Enables pre-defined value selection.
          default: false
          example: true
        subjective_type:
          type: string
          description: >-
            Format constraint for free-text responses. Only allowed when
            `is_subjective` is `true`.
          enum:
            - text
            - timestamp
            - numeric
            - boolean
            - email
            - regex
          default: text
        subjective_type_config:
          allOf:
            - $ref: '#/components/schemas/SubjectiveTypeConfig'
          nullable: true
          description: >-
            Configuration for the `regex` subjective type. Required when
            `subjective_type` is `regex`.
        objective_options:
          type: array
          nullable: true
          description: Pre-defined options. Required when `is_objective` is `true`.
          items:
            $ref: '#/components/schemas/ObjectiveOption'
        agent_ids:
          type: array
          description: List of agent IDs this disposition is linked to.
          items:
            type: string
          example:
            - agt_abc123
        created_by:
          type: string
          description: ID of the user who created this disposition.
          example: user_abc123
        created_at:
          type: string
          format: date-time
          description: ISO timestamp when the disposition was created.
          example: '2026-03-01T10:00:00Z'
        updated_at:
          type: string
          format: date-time
          description: ISO timestamp when the disposition was last updated.
          example: '2026-03-15T14:30:00Z'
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
    SubjectiveTypeConfig:
      type: object
      description: >-
        Configuration for the `regex` subjective type. Required when
        `subjective_type` is `regex`.
      required:
        - pattern
      properties:
        pattern:
          type: string
          description: The regular expression the free-text response must match.
          example: ^\d{10}$
        description:
          type: string
          description: Optional human-readable description of the expected format.
          example: 10-digit phone number
    ObjectiveOption:
      type: object
      description: >-
        A pre-defined option for an objective disposition. Supports recursive
        `sub_options` for hierarchical classifications.
      required:
        - value
        - condition
      properties:
        value:
          type: string
          description: The value returned when this option is selected.
          example: interested
        condition:
          type: string
          description: >-
            Natural-language condition describing when this option should be
            selected.
          example: Customer expressed genuine interest and agreed to a next step
        sub_options:
          type: array
          description: >-
            Optional nested options for hierarchical classifications. Each item
            has the same structure as `ObjectiveOption`.
          items:
            $ref: '#/components/schemas/ObjectiveOption'
  securitySchemes:
    bearerAuth:
      type: http
      scheme: bearer

````

This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
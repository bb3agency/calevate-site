> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# List extraction categories API

> Retrieve all extraction categories attached to an agent via GET /agent/{agent_id}/extraction-categories, each with the dispositions it owns.



## OpenAPI

````yaml GET /agent/{agent_id}/extraction-categories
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
  /agent/{agent_id}/extraction-categories:
    get:
      description: >-
        List the extraction categories attached to an agent. Each category is
        returned with the dispositions it owns.
      parameters:
        - in: path
          name: agent_id
          schema:
            type: string
            format: uuid
          required: true
          description: The agent whose categories are listed.
      responses:
        '200':
          description: Categories attached to the agent
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/ExtractionCategoryListResponse'
        '403':
          description: >-
            Access denied — `agent_id` is unknown or does not belong to your
            account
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
    ExtractionCategoryListResponse:
      type: object
      description: >-
        The extraction categories attached to an agent, each with its
        dispositions.
      properties:
        categories:
          type: array
          items:
            $ref: '#/components/schemas/ExtractionCategoryWithDispositions'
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
    ExtractionCategoryWithDispositions:
      type: object
      description: A category together with the dispositions it owns.
      properties:
        id:
          type: string
          format: uuid
          description: Unique identifier for the category.
          example: 9b2e8f10-4c7d-4e2a-9f31-6a8d5c1b0e42
        name:
          type: string
          description: Category name.
          example: Lead Quality
        model:
          type: string
          description: LLM model used for the category's extraction pass.
          example: gpt-4.1-mini
        min_duration_s:
          type: integer
          nullable: true
          description: >-
            Start rule. The category is skipped on calls shorter than this many
            seconds. `null` when not set.
          example: null
        skip_voicemail:
          type: boolean
          description: >-
            Start rule. `true` skips the category on calls that ended on
            voicemail, caught by Bolna's voicemail detection or the carrier's
            answering-machine detection. `false` when not set.
          example: false
        parent_disposition_id:
          type: string
          format: uuid
          nullable: true
          description: >-
            Follow-ups only. The objective disposition, in another of the
            agent's categories, that this category runs after. `null` for a
            starting category.
          example: 3fa85f64-5717-4562-b3fc-2c963f66afa6
        match_mode:
          type: string
          nullable: true
          enum:
            - in
            - not_in
          description: >-
            Follow-ups only. `in` runs the category only when the parent's
            answer is one of `match_values`; `not_in` skips it when it is.
            `null` for a starting category.
          example: not_in
        match_values:
          type: array
          nullable: true
          items:
            type: string
          description: >-
            Follow-ups only. The parent answers `match_mode` checks. `null` for
            a starting category.
          example:
            - Not_Interested
            - Wrong_Number
        dispositions:
          type: array
          description: >-
            The dispositions in this category. Each item has the same shape as
            the Disposition object.
          items:
            $ref: '#/components/schemas/Disposition'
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
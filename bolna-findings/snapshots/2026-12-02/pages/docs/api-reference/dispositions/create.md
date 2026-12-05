> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Create disposition API

> Create a new disposition and link it to an agent in one POST /dispositions/ request; `agent_id` is required and at least one option type must be set.

> [!NOTE]
>
> At least one of `is_subjective` or `is_objective` must be `true`. When `is_objective` is `true`, you must provide `objective_options`. See the [ObjectiveOption schema](https://www.bolna.ai/docs/api-reference/dispositions/overview#objectiveoption-schema) for the full structure including nested `sub_options`.
>
> Place the disposition in a category by passing `category_id` (preferred) or a `category` name — at most one of the two; a payload with both fails with a 400 error. A `category` name that does not match one of the agent's categories creates a fresh category. When both are omitted, the disposition goes to the agent's `General` category. See [Extraction Categories](https://www.bolna.ai/docs/api-reference/extraction-categories/overview).


## OpenAPI

````yaml POST /dispositions/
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
  /dispositions/:
    post:
      description: >-
        Create a new disposition and link it to an agent. `agent_id` is required
        and the disposition is automatically linked to that agent upon creation.
      requestBody:
        description: Disposition to create.
        content:
          application/json:
            schema:
              $ref: '#/components/schemas/DispositionCreate'
        required: true
      responses:
        '201':
          description: Disposition created successfully
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/DispositionCreateResponse'
        '400':
          description: >-
            Both `category_id` and `category` provided in one payload — send at
            most one
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
        '403':
          description: Access denied for the given `agent_id`
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
        '404':
          description: '`category_id` does not resolve to a category attached to the agent'
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
        '422':
          description: >-
            Validation error — e.g., `is_objective` is `true` but
            `objective_options` is missing or empty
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
    DispositionCreate:
      type: object
      description: >
        Request body for creating a disposition.


        `agent_id` is required — the disposition is linked to that agent on
        creation. At least one of `is_subjective` or `is_objective` must be
        `true`. When `is_objective` is `true`, `objective_options` is required
        and must be non-empty. When `subjective_type` is `regex`,
        `subjective_type_config` with a `pattern` is required. Pass
        `category_id` (preferred) or a `category` name to place the disposition
        in a category; a `category` name that does not match one of the agent's
        categories creates a fresh category. Provide at most one of the two — a
        payload containing both `category_id` and `category` fails with a 400
        error.
      required:
        - agent_id
        - name
        - question
      properties:
        name:
          type: string
          description: Display name shown in results.
          example: Call Outcome
        question:
          type: string
          description: The prompt sent to the LLM to evaluate the transcript.
          example: What was the final outcome of this call?
        category:
          type: string
          description: >
            Category name. Resolved against the agent's attached categories; a
            name that does not match an existing category creates one. Prefer
            `category_id` when the category already exists. When both `category`
            and `category_id` are omitted, the disposition goes to the agent's
            `General` category (created if absent).
          default: General
          example: Lead Quality
        category_id:
          type: string
          format: uuid
          description: >-
            ID of an existing extraction category attached to the agent.
            Preferred over `category`; provide at most one of the two — a
            payload containing both fails with a 400 error. The ID must belong
            to a category attached to the target agent, otherwise the request
            fails with a 404 error.
          example: 9b2e8f10-4c7d-4e2a-9f31-6a8d5c1b0e42
        agent_id:
          type: string
          format: uuid
          description: The agent the disposition will be linked to on creation.
        model:
          type: string
          description: LLM model to use for evaluation.
          default: gpt-4.1-mini
          enum:
            - gpt-4.1-mini
            - gpt-4.1-nano
            - gpt-4o-mini
            - gpt-5-mini
            - gpt-5-nano
            - gpt-5.4-mini
            - gpt-5.6-luna
            - gpt-6-luna
            - azure/gpt-4.1-mini
            - azure/gpt-4.1-nano
            - azure/gpt-4o-mini
            - azure/gpt-5-mini
            - azure/gpt-5.4-mini
            - azure/gpt-5.4-nano
            - azure/gpt-5.6-luna
            - gemini-3.5-flash
            - gemini-3.5-flash-lite
          example: gpt-4.1-mini
        is_subjective:
          type: boolean
          description: Enable free-text response.
          default: false
          example: true
        is_objective:
          type: boolean
          description: Enable pre-defined value selection.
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
          description: Required when `subjective_type` is `regex`.
        objective_options:
          type: array
          description: Required when `is_objective` is `true`. Must be non-empty.
          items:
            $ref: '#/components/schemas/ObjectiveOption'
          example:
            - value: interested
              condition: Customer expressed genuine interest and agreed to a next step
            - value: not_interested
              condition: Customer declined or was unresponsive to all proposals
            - value: follow_up
              condition: Customer asked to be contacted again at a later time
    DispositionCreateResponse:
      type: object
      description: Standard response for create/update operations on a single disposition.
      properties:
        message:
          type: string
          example: Disposition created successfully
        id:
          type: string
          format: uuid
          example: 3fa85f64-5717-4562-b3fc-2c963f66afa6
        category_id:
          type: string
          format: uuid
          description: ID of the extraction category the disposition belongs to.
          example: 9b2e8f10-4c7d-4e2a-9f31-6a8d5c1b0e42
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
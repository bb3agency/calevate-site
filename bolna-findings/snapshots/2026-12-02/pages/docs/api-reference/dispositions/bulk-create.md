> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Bulk create dispositions API

> Atomically create and link multiple dispositions to an agent in one POST /dispositions/bulk request; either all succeed or none are created.

> [!TIP]
>
> Use bulk create when setting up a new agent with a complete set of dispositions, or when importing a disposition configuration from another source. Either all dispositions are created and linked, or none are — partial results are not possible.

> [!NOTE]
>
> Each item places its disposition in a category the same way [Create Disposition](https://www.bolna.ai/docs/api-reference/dispositions/create.md) does: pass `category_id` (preferred) or a `category` name, at most one of the two — an item carrying both fails the whole request with a 400 error. Items omitting both go to the agent's `General` category. See [Extraction Categories](https://www.bolna.ai/docs/api-reference/extraction-categories/overview).


## OpenAPI

````yaml POST /dispositions/bulk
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
  /dispositions/bulk:
    post:
      description: >-
        Atomically create and link multiple dispositions to an agent in a single
        request. Either all dispositions are created and linked, or none are.
      requestBody:
        description: Bulk-create dispositions for an agent.
        content:
          application/json:
            schema:
              $ref: '#/components/schemas/DispositionBulkCreate'
        required: true
      responses:
        '201':
          description: Dispositions created successfully
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/DispositionBulkCreateResponse'
        '400':
          description: >-
            Both `category_id` and `category` provided in one payload — send at
            most one
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
        '403':
          description: >-
            Access denied — `agent_id` is unknown or does not belong to your
            account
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
            Validation error — empty `dispositions` array or `is_objective`
            without `objective_options`
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
        '500':
          description: >-
            Failed to create dispositions — transaction rolled back, no
            dispositions were created
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
components:
  schemas:
    DispositionBulkCreate:
      type: object
      description: >-
        Request body for atomically creating multiple dispositions linked to an
        agent.
      required:
        - agent_id
        - dispositions
      properties:
        agent_id:
          type: string
          format: uuid
          description: The agent all dispositions will be linked to.
        dispositions:
          type: array
          minItems: 1
          description: Non-empty array of disposition objects to create.
          items:
            $ref: '#/components/schemas/DispositionBulkCreateItem'
    DispositionBulkCreateResponse:
      type: object
      description: >-
        Response returned after a successful bulk-create. The `ids` array
        preserves the input order.
      properties:
        message:
          type: string
          example: Dispositions created successfully
        ids:
          type: array
          description: >-
            IDs of the newly created dispositions, in the same order as the
            input `dispositions` array.
          items:
            type: string
            format: uuid
          example:
            - 3fa85f64-5717-4562-b3fc-2c963f66afa6
            - 7cb91a23-1234-4321-b2fc-1c963f11bde4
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
    DispositionBulkCreateItem:
      type: object
      description: A single disposition entry in a bulk-create request.
      required:
        - name
        - question
      properties:
        name:
          type: string
          description: Display name shown in results.
          example: Agent Handover Needed
        question:
          type: string
          description: LLM evaluation prompt.
          example: Did the customer explicitly ask to speak with a human agent?
        category:
          type: string
          description: >-
            Category name. Resolved against the agent's attached categories; an
            unmatched name creates a fresh category.
          default: General
          example: Escalation
        category_id:
          type: string
          format: uuid
          description: >-
            ID of an existing extraction category attached to the agent.
            Preferred over `category`; provide at most one of the two per item —
            an item containing both fails with a 400 error.
          example: 9b2e8f10-4c7d-4e2a-9f31-6a8d5c1b0e42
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
        is_objective:
          type: boolean
          description: Enable pre-defined value selection.
          default: false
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
          description: Required when `is_objective` is `true`.
          items:
            $ref: '#/components/schemas/ObjectiveOption'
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
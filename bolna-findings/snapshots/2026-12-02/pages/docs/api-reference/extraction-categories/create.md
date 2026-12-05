> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Create extraction category API

> Create an extraction category and attach it to an agent via POST /agent/{agent_id}/extraction-categories; the category owns the model used for its LLM pass.

> [!NOTE]
>
> The category name must be unique among the agent's attached categories. Add dispositions to the category with the [Create Disposition](https://www.bolna.ai/docs/api-reference/dispositions/create.md) endpoint, passing this category's `id` as `category_id`.

By default a new category runs after every call. Send a start rule (`min_duration_s`, `skip_voicemail`) to skip calls it shouldn't read, or the three follow-up fields (`parent_disposition_id`, `match_mode`, `match_values`) to run it after another category's answer. A combination that can't hold is refused with `400` and a `message` to show as is; see [Run rules](https://www.bolna.ai/docs/api-reference/extraction-categories/overview#run-rules).


## OpenAPI

````yaml POST /agent/{agent_id}/extraction-categories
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
    post:
      description: >
        Create an extraction category and attach it to the agent. Attaching a
        category gives the agent all of the category's dispositions;
        dispositions are added to the category via the Dispositions API using
        `category_id`.


        The category name must be unique among the agent's attached categories.
        The `model` applies to the category's entire extraction pass — one
        category is evaluated in one LLM call.


        By default the category runs after every call. Send a start rule
        (`min_duration_s`, `skip_voicemail`) to skip some calls, or
        `parent_disposition_id`, `match_mode` and `match_values` together to
        make it a follow-up that runs after another category's answer. See [Run
        rules](/api-reference/extraction-categories/overview#run-rules).
      parameters:
        - in: path
          name: agent_id
          schema:
            type: string
            format: uuid
          required: true
          description: The agent the category is attached to.
      requestBody:
        description: Category to create.
        content:
          application/json:
            schema:
              $ref: '#/components/schemas/ExtractionCategoryCreate'
            examples:
              every-call:
                summary: Runs on every call
                value:
                  name: Call Outcome
                  model: gpt-4.1-mini
              start-rule:
                summary: Starting category with a start rule
                value:
                  name: Product Feedback
                  model: gpt-4.1-mini
                  min_duration_s: 30
                  skip_voicemail: true
              follow-up:
                summary: Follow-up
                value:
                  name: Lead Qualification
                  model: gpt-4.1-mini
                  parent_disposition_id: 3fa85f64-5717-4562-b3fc-2c963f66afa6
                  match_mode: not_in
                  match_values:
                    - Not_Interested
                    - Wrong_Number
        required: true
      responses:
        '201':
          description: Category created and attached to the agent
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/ExtractionCategory'
        '400':
          description: >-
            A category with this name is already attached to the agent, or the
            run-rule fields would break a rule (see [Refused
            changes](/api-reference/extraction-categories/overview#refused-changes)).
            `message` is written to be shown to a user as is.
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
        '422':
          description: >-
            Validation error — `name` or `model` is missing, `model` is not one
            of the supported extraction models, `min_duration_s` is below 1 or
            above 86400, `parent_disposition_id` is not a UUID, `match_mode` is
            not `in` or `not_in`, `match_values` is empty, or the body carries
            an unrecognised field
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
    ExtractionCategoryCreate:
      type: object
      description: >-
        Request body for creating an extraction category. The category is
        attached to the agent in the URL path; attaching a category gives the
        agent all of the category's dispositions.
      required:
        - name
        - model
      properties:
        name:
          type: string
          description: Category name. Must be unique among the agent's attached categories.
          example: Lead Quality
        model:
          type: string
          description: LLM model for the category's extraction pass.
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
        managed_by:
          type: string
          enum:
            - bolna
            - user
          description: >-
            Whose LLM key runs the category's pass, `bolna` (Bolna's) or `user`
            (the account's own).
        min_duration_s:
          type: integer
          minimum: 1
          maximum: 86400
          nullable: true
          description: >-
            Start rule. Skip the category on calls shorter than this many
            seconds, measured as the duration shown in call history. Omit for no
            minimum. Not allowed on a follow-up.
        skip_voicemail:
          type: boolean
          default: false
          description: >-
            Start rule. `true` skips the category on calls that ended on
            voicemail, caught by Bolna's voicemail detection or the carrier's
            answering-machine detection. Not allowed on a follow-up.
        parent_disposition_id:
          type: string
          format: uuid
          nullable: true
          description: >-
            Makes the category a follow-up. The id of an objective disposition
            (`is_objective` `true`) in another of the agent's categories; the
            category runs after that disposition's category, depending on its
            answer. Requires `match_mode` and `match_values`.
        match_mode:
          type: string
          enum:
            - in
            - not_in
          nullable: true
          description: >-
            Follow-ups only. `in` runs the category only when the parent's
            `objective` answer is one of `match_values`; `not_in` skips it when
            it is. In either mode a follow-up never runs when the parent's
            category was skipped or failed or the answer is `null`.
        match_values:
          type: array
          minItems: 1
          nullable: true
          items:
            type: string
          description: >-
            Follow-ups only. Answers to check, matched exactly. Each must be one
            of the parent disposition's `objective_options` values, sub-options
            included. A listed value also covers the sub-options under it.
    ExtractionCategory:
      type: object
      description: >-
        A named set of dispositions evaluated together in a single LLM pass. The
        category owns the model used for that pass.
      properties:
        id:
          type: string
          format: uuid
          description: Unique identifier for the category.
          example: 9b2e8f10-4c7d-4e2a-9f31-6a8d5c1b0e42
        name:
          type: string
          description: >-
            Category name. Unique among the categories attached to the same
            agent.
          example: Lead Quality
        model:
          type: string
          description: >-
            LLM model used for the category's extraction pass. Applies to every
            disposition in the category.
          example: gpt-4.1-mini
        agent_id:
          type: string
          format: uuid
          description: The agent this category is attached to.
          example: 123e4567-e89b-12d3-a456-426614174000
        created_at:
          type: string
          format: date-time
          description: ISO timestamp when the category was created.
          example: '2026-03-01T10:00:00Z'
        updated_at:
          type: string
          format: date-time
          description: ISO timestamp when the category was last updated.
          example: '2026-03-15T14:30:00Z'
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
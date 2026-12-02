> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Update extraction category API

> Rename an extraction category, change its model or change when it runs via PATCH /extraction-categories/{category_id}; renames update the category label on its dispositions.

> [!NOTE]
>
> Send any of `name`, `model`, `managed_by` and the run-rule fields — an empty body is rejected. Renaming a category rewrites the `category` label on all of its dispositions in the same transaction. Changing `model` switches the LLM used for the category's extraction pass on subsequent calls.

Only the fields you send change, and an explicit `null` clears a rule field. To switch a category between starting category and follow-up, clear the old kind's fields in the same request. A change that would break a follow-up is refused with `400` and a `message` to show as is. Rule changes apply to calls that end after the update. See [Run rules](https://www.bolna.ai/docs/api-reference/extraction-categories/overview#run-rules).


## OpenAPI

````yaml PATCH /extraction-categories/{category_id}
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
  /extraction-categories/{category_id}:
    patch:
      description: >
        Update an extraction category. Every field is optional, but at least one
        must be present — an empty body is rejected. Only the fields you send
        change, and an explicit `null` clears a rule field.


        Renaming a category rewrites the `category` label on all of its
        dispositions in the same transaction, so extraction results and
        disposition responses stay consistent. Changing `model` switches the LLM
        used for the category's extraction pass on subsequent calls.


        To switch a category between starting category and follow-up, clear the
        old kind's fields in the same request. Rule changes apply to calls that
        end after the update. See [Run
        rules](/api-reference/extraction-categories/overview#run-rules).
      parameters:
        - in: path
          name: category_id
          schema:
            type: string
            format: uuid
          required: true
          description: The category to update.
      requestBody:
        description: Fields to update on the category.
        content:
          application/json:
            schema:
              $ref: '#/components/schemas/ExtractionCategoryUpdate'
            examples:
              rename:
                summary: Rename
                value:
                  name: Conversion Signals
              to-follow-up:
                summary: Starting category to follow-up
                value:
                  min_duration_s: null
                  skip_voicemail: false
                  parent_disposition_id: 3fa85f64-5717-4562-b3fc-2c963f66afa6
                  match_mode: in
                  match_values:
                    - Interested
              to-starting:
                summary: Follow-up to starting category
                value:
                  parent_disposition_id: null
                  match_mode: null
                  match_values: null
                  min_duration_s: 30
        required: true
      responses:
        '200':
          description: Category updated
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/ExtractionCategory'
        '400':
          description: >-
            A category with the new name is already attached to the agent, or
            the change would break a rule (see [Refused
            changes](/api-reference/extraction-categories/overview#refused-changes)).
            `message` is written to be shown to a user as is.
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
        '404':
          description: >-
            Category not found — the id is unknown or its agent belongs to
            another account
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
        '422':
          description: >-
            Validation error — the body is empty, `model` is not one of the
            supported extraction models, `min_duration_s` is below 1 or above
            86400, `parent_disposition_id` is not a UUID, `match_mode` is not
            `in` or `not_in`, `match_values` is empty, or the body carries an
            unrecognised field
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
    ExtractionCategoryUpdate:
      type: object
      description: >-
        Request body for updating an extraction category. Only included fields
        are changed, but at least one field must be present — an empty body is
        rejected. An explicit `null` clears a rule field. Renaming a category
        rewrites the `category` label on all of its dispositions in the same
        transaction.
      minProperties: 1
      properties:
        name:
          type: string
          description: >-
            New category name. Must be unique among the agent's attached
            categories.
          example: Conversion Signals
        model:
          type: string
          description: New LLM model for the category's extraction pass.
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
            seconds, measured as the duration shown in call history. `null`
            removes the minimum. Not allowed on a follow-up.
        skip_voicemail:
          type: boolean
          nullable: true
          description: >-
            Start rule. `true` skips the category on calls that ended on
            voicemail, caught by Bolna's voicemail detection or the carrier's
            answering-machine detection; `false` or `null` turns it off. Not
            allowed on a follow-up.
        parent_disposition_id:
          type: string
          format: uuid
          nullable: true
          description: >-
            Makes the category a follow-up of this objective disposition, in
            another of the agent's categories. Send it with `match_mode` and
            `match_values`, and clear `min_duration_s` and `skip_voicemail` in
            the same request. `null` makes the category a starting category;
            clear `match_mode` and `match_values` with it.
        match_mode:
          type: string
          enum:
            - in
            - not_in
          nullable: true
          description: >-
            Follow-ups only. `in` runs the category only when the parent's
            `objective` answer is one of `match_values`; `not_in` skips it when
            it is.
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
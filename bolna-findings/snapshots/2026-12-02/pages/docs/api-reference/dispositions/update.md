> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Update disposition API

> Update a disposition. When scoped to an agent, shared dispositions are copied before editing to protect other agents.

## Scoped vs. unscoped mode

### Scoped mode (recommended) — `agent_id` provided

The API checks whether the disposition is **exclusive** to the specified agent (i.e., not shared with other agents):

* **Case 1: Disposition is exclusive to this agent → Edit in place.** Returns `200 OK`.
* **Case 2: Disposition is shared → Copy-on-write.** A new private copy is created for this agent, and the agent is re-linked to the copy. The original disposition is unchanged. Returns `201 Created`.

> [!WARNING]
>
> A `201` response means a **new disposition ID was created**. If you're storing the disposition ID (e.g., in your own database), update your reference to the new ID returned in the response. The original `disposition_id` now belongs to other agents; your agent uses the new copy.

### Unscoped mode — no `agent_id`

* Admins can update any disposition in place.
* Non-admin users can only update dispositions they own.

## Moving a disposition between categories

Send the new category in the update body:

* `category_id` (preferred) — the ID of an existing category attached to the agent.
* `category` — a category name, resolved against the agent's attached categories; an unmatched name creates a fresh category.

Send at most one of the two — a payload with both fails with a 400 error. Copy-on-write behavior is unchanged: the category placement applies to whichever disposition row the update produces. When the move empties the source category, the emptied category is deleted automatically. See [Extraction Categories](https://www.bolna.ai/docs/api-reference/extraction-categories/overview) for category lifecycle rules.

## Dispositions a follow-up runs after

When a [follow-up category](https://www.bolna.ai/docs/api-reference/extraction-categories/overview#run-rules) runs after this disposition, an update that would break it is refused with `400` and a `message` naming the follow-up: setting `is_objective` to `false`, or removing or renaming an `objective_options` value the follow-up lists in `match_values`. Change the follow-up first. See [Refused changes](https://www.bolna.ai/docs/api-reference/extraction-categories/overview#refused-changes).


## OpenAPI

````yaml PUT /dispositions/{disposition_id}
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
    put:
      description: >
        Update an existing disposition. All fields in the request body are
        optional — only fields you include are changed.


        When `agent_id` is provided (scoped mode), the API checks whether the
        disposition is exclusive to that agent:

        - If exclusive, it is edited in place and `200 OK` is returned.

        - If shared, a new private copy is created for this agent and the agent
        is re-linked to the copy; the original disposition is unchanged and `201
        Created` is returned with the new ID.


        When `agent_id` is not provided (unscoped mode), admins can update any
        disposition; non-admin users can only update dispositions they own.


        To move a disposition between categories, send the new `category_id` (or
        a `category` name). When a move empties a category, the emptied category
        is deleted automatically.
      parameters:
        - in: path
          name: disposition_id
          required: true
          schema:
            type: string
            format: uuid
          description: The ID of the disposition to update.
      requestBody:
        description: Fields to update on the disposition.
        content:
          application/json:
            schema:
              $ref: '#/components/schemas/DispositionUpdate'
        required: true
      responses:
        '200':
          description: Disposition updated in place
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/DispositionCreateResponse'
              example:
                message: Disposition updated successfully
                id: 3fa85f64-5717-4562-b3fc-2c963f66afa6
        '201':
          description: >-
            Copy-on-write — a new disposition copy was created and linked to the
            agent
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/DispositionCreateResponse'
              example:
                message: Disposition copy created and linked to agent
                id: 9ab12c34-5678-4321-b3fc-7d852f33caf1
        '400':
          description: >-
            No valid fields to update; both `category_id` and `category` sent
            (send at most one); or the change would break a follow-up category
            that runs after this disposition, such as setting `is_objective` to
            `false` or removing an answer the follow-up checks
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
        '403':
          description: Access denied
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
        '404':
          description: >-
            Disposition not found, or the given category_id does not resolve to
            a category attached to the agent
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
        '422':
          description: Validation error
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
    DispositionUpdate:
      type: object
      description: >-
        Request body for updating a disposition. All fields are optional — only
        included fields are changed.
      properties:
        agent_id:
          type: string
          format: uuid
          description: If provided, enables scoped (copy-on-write) mode.
        name:
          type: string
          description: New display name.
          example: Next Step Agreed
        question:
          type: string
          description: Updated LLM evaluation prompt.
        category:
          type: string
          description: >-
            Category name. Resolved against the agent's attached categories; an
            unmatched name creates a fresh category and moves the disposition
            into it.
          example: Conversion
        category_id:
          type: string
          format: uuid
          description: >-
            ID of an existing extraction category attached to the agent. Moves
            the disposition into that category. Preferred over `category`;
            provide at most one of the two — a payload containing both fails
            with a 400 error. An ID that does not resolve to a category attached
            to the agent fails with a 404 error.
          example: 9b2e8f10-4c7d-4e2a-9f31-6a8d5c1b0e42
        model:
          type: string
          description: Updated LLM model.
          example: gpt-4.1-mini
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
        is_subjective:
          type: boolean
          description: Enable or disable free-text response.
        is_objective:
          type: boolean
          description: Enable or disable pre-defined value selection.
        subjective_type:
          type: string
          description: Format constraint for free-text responses.
          enum:
            - text
            - timestamp
            - numeric
            - boolean
            - email
            - regex
        subjective_type_config:
          allOf:
            - $ref: '#/components/schemas/SubjectiveTypeConfig'
          nullable: true
          description: Configuration for the `regex` subjective type.
        objective_options:
          type: array
          description: Updated list of pre-defined options.
          items:
            $ref: '#/components/schemas/ObjectiveOption'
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
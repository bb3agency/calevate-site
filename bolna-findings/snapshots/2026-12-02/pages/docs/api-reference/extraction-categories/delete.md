> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Delete extraction category API

> Delete an extraction category and all of its dispositions via DELETE /extraction-categories/{category_id}. Deletion is permanent.

> [!WARNING]
>
> Deleting a category **deletes all of its dispositions** — the category owns them. Deletion is permanent and cannot be undone. Historical call execution results that already contain output from this category's dispositions are not affected; only future calls stop evaluating them. To keep a disposition, move it to another category first by updating it with a different `category_id`.

If a follow-up category runs after one of this category's dispositions, the delete is refused with `400` and a `message` naming the follow-up. Change or delete the follow-up first; see [Refused changes](https://www.bolna.ai/docs/api-reference/extraction-categories/overview#refused-changes).


## OpenAPI

````yaml DELETE /extraction-categories/{category_id}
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
    delete:
      description: >
        Delete an extraction category. The category owns its dispositions, so
        this deletes the category **and all of its dispositions**, and detaches
        the category from the agent.


        Historical call execution results that already contain output from this
        category's dispositions are not affected — only future calls stop
        evaluating them.


        A delete that would leave a follow-up category without its parent
        disposition is refused with `400`.
      parameters:
        - in: path
          name: category_id
          schema:
            type: string
            format: uuid
          required: true
          description: The category to delete.
      responses:
        '200':
          description: Category and its dispositions deleted
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/ExtractionCategoryDeleteResponse'
        '400':
          description: >-
            A follow-up category runs after one of this category's dispositions.
            `message` names it and is written to be shown to a user as is.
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
        '500':
          description: Internal server error
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
components:
  schemas:
    ExtractionCategoryDeleteResponse:
      type: object
      description: >-
        Response returned after deleting an extraction category. Deleting a
        category also deletes all of its dispositions.
      properties:
        message:
          type: string
          example: Category deleted successfully
        id:
          type: string
          format: uuid
          description: ID of the deleted category.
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
  securitySchemes:
    bearerAuth:
      type: http
      scheme: bearer

````

This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
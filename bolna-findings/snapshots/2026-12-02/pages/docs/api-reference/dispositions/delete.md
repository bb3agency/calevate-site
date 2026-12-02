> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Delete disposition API

> Delete a disposition from your account via DELETE /dispositions/{disposition_id}. Only the owning user or an admin can delete it; the action is permanent.

> [!WARNING]
>
> Deletion is permanent and cannot be undone. Historical call execution results that already contain this disposition's output are not affected — only future calls will stop evaluating it. Deleting a category's last disposition also deletes the category itself.

### Authorization

* **Regular users** can only delete dispositions they own (`created_by` matches their user ID).
* **Admins** can delete any disposition.

### Dispositions a follow-up runs after

If a [follow-up category](https://www.bolna.ai/docs/api-reference/extraction-categories/overview#run-rules) runs after this disposition, the delete is refused with `400` and a `message` naming the follow-up. Change or delete the follow-up first.


## OpenAPI

````yaml DELETE /dispositions/{disposition_id}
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
    delete:
      description: >
        Permanently delete a disposition and remove its link to any associated
        agents.


        Regular users can only delete dispositions they own (`created_by`
        matches their user ID). Admins can delete any disposition. Historical
        call execution results already containing this disposition's output are
        not affected — only future calls will stop evaluating it. Deleting a
        category's last disposition also deletes the category itself.
      parameters:
        - in: path
          name: disposition_id
          required: true
          schema:
            type: string
            format: uuid
          description: The ID of the disposition to delete.
      responses:
        '200':
          description: Disposition deleted successfully
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/DispositionDeleteResponse'
              example:
                message: Disposition deleted successfully
                id: 3fa85f64-5717-4562-b3fc-2c963f66afa6
        '400':
          description: >-
            A follow-up category runs after this disposition. `message` names it
            and is written to be shown to a user as is.
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
        '403':
          description: Access denied — you do not own this disposition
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
    DispositionDeleteResponse:
      type: object
      description: Response returned after deleting a disposition.
      properties:
        message:
          type: string
          example: Disposition deleted successfully
        id:
          type: string
          format: uuid
          example: 3fa85f64-5717-4562-b3fc-2c963f66afa6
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
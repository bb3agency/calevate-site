> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Disconnect WhatsApp Business Account

> Disconnect a WhatsApp Business Account from Bolna, along with every phone number connected under it.



## OpenAPI

````yaml DELETE /whatsapp/integrations/{integration_id}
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
  /whatsapp/integrations/{integration_id}:
    delete:
      description: >-
        Disconnect a WhatsApp Business Account from Bolna. Every phone number
        under it is disconnected and stops answering WhatsApp calls. The calling
        settings on Meta are left as they are.
      parameters:
        - in: path
          name: integration_id
          required: true
          schema:
            type: string
          description: >-
            The `id` of the integration, from the [list integrations
            API](/api-reference/whatsapp/list_integrations)
      responses:
        '200':
          description: WhatsApp Business Account disconnected
          content:
            application/json:
              example:
                integration_id: 6f1c2a7e-3b4d-4e5f-9a8b-7c6d5e4f3a2b
                deleted: true
        '404':
          description: integration not found for this account
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
components:
  schemas:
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
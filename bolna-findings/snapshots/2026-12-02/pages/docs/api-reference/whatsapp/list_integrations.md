> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# List WhatsApp Business Accounts

> List the WhatsApp Business Accounts connected to Bolna, with each phone number, its calling state, and the agent that answers it.



## OpenAPI

````yaml GET /whatsapp/integrations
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
  /whatsapp/integrations:
    get:
      description: >-
        List the WhatsApp Business Accounts connected to your account, with each
        phone number's calling state and the agent that answers it
      responses:
        '200':
          description: List of connected WhatsApp Business Accounts
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/WhatsappIntegrationList'
components:
  schemas:
    WhatsappIntegrationList:
      type: object
      properties:
        integrations:
          type: array
          items:
            $ref: '#/components/schemas/WhatsappIntegration'
    WhatsappIntegration:
      type: object
      description: A WhatsApp Business Account connected to Bolna.
      properties:
        id:
          type: string
          description: The `integration_id` of the WhatsApp Business Account on Bolna.
          example: 6f1c2a7e-3b4d-4e5f-9a8b-7c6d5e4f3a2b
        waba_id:
          type: string
          description: Your WhatsApp Business Account ID.
          example: '1624864819249082'
        created_at:
          type: string
          format: date-time
          description: ISO timestamp when the WhatsApp Business Account was connected.
          example: '2026-11-20T09:15:42.120000+00:00'
        numbers:
          type: array
          items:
            $ref: '#/components/schemas/WhatsappNumber'
    WhatsappNumber:
      type: object
      description: A WhatsApp Business number connected to Bolna.
      properties:
        id:
          type: string
          description: The `number_id` of the phone number on Bolna.
          example: 9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d
        phone_number:
          type: string
          description: The phone number in E.164 format.
          example: '+15556548796'
        phone_number_id:
          type: string
          description: Meta's phone number ID.
          example: '1286951411170717'
        state:
          type: string
          enum:
            - created
            - calling_enabled
            - live
            - error
          description: >-
            `created`: connected, calling not enabled yet. `calling_enabled`:
            calling is on, no agent answers yet. `live`: an agent answers calls.
            `error`: calling could not be enabled, see `last_error`.
          example: live
        last_error:
          type: string
          nullable: true
          description: >-
            Why enabling calling failed (usually Meta's reason), otherwise
            `null`.
          example: null
        agent_id:
          type: string
          nullable: true
          description: >-
            The agent that answers calls on this number, or `null` when none is
            linked.
          example: 3c90c3cc-0d44-4b50-8888-8dd25736052a
  securitySchemes:
    bearerAuth:
      type: http
      scheme: bearer

````

This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
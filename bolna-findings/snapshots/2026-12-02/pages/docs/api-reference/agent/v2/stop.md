> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Stop agent queued calls API

> Use Bolna APIs to stop all queued calls for a specific agent, preventing any pending calls from being executed.

> [!WARNING]
>
> This stops **ALL** the queued calls for a given agent.

This endpoint stops all queued calls for the specified agent. Any calls that are currently in the queue waiting to be executed will be canceled and will not be processed.


## OpenAPI

````yaml POST /v2/agent/{agent_id}/stop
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
  /v2/agent/{agent_id}/stop:
    post:
      description: Stop all queued calls for a given agent_id
      parameters:
        - in: path
          name: agent_id
          required: true
          schema:
            type: string
            format: uuid
      responses:
        '200':
          description: agent execution stopped response
          content:
            application/json:
              example:
                stopped_executions:
                  - e7c1a2b3-4d5e-4f60-8a1b-2c3d4e5f6a7b
        '400':
          description: unexpected error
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
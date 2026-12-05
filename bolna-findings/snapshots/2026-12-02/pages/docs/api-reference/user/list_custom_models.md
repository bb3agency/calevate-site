> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# List your custom LLM models

> List the custom LLMs in your account or sub-account, each with the ID needed to delete it. Sub-accounts also see the account's models.

Returns the custom models you can use, each with the `id` needed to delete it. A sub-account sees the models added on the account plus its own. Read more in [Custom LLMs](https://www.bolna.ai/docs/custom-llm-inference).


## OpenAPI

````yaml GET /user/model/custom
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
  /user/model/custom:
    get:
      description: List your custom LLM models
      responses:
        '200':
          description: the custom models available in the current scope
          content:
            application/json:
              schema:
                type: object
                properties:
                  models:
                    type: array
                    items:
                      type: object
                      properties:
                        id:
                          type: string
                          description: Identifier used to delete the model
                        model:
                          type: string
                        display_name:
                          type: string
                        provider:
                          type: string
                          example: custom
                        family:
                          type: string
                        base_url:
                          type: string
                          format: uri
components:
  securitySchemes:
    bearerAuth:
      type: http
      scheme: bearer

````

This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
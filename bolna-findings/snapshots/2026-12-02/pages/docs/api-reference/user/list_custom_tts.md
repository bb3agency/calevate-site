> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# List your custom TTS voices

> List the custom text-to-speech voices in your account or sub-account, each with its ID. Sub-accounts also see the account's voices.

Returns the custom TTS voices you can use, each with the `id` needed to delete it. A sub-account sees the voices added on the account plus its own. Read more in [Custom TTS](https://www.bolna.ai/docs/custom-tts.md).


## OpenAPI

````yaml GET /user/tts/custom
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
  /user/tts/custom:
    get:
      description: List your custom TTS voices
      responses:
        '200':
          description: the custom TTS voices available in the current scope
          content:
            application/json:
              schema:
                type: object
                properties:
                  voices:
                    type: array
                    items:
                      type: object
                      properties:
                        id:
                          type: string
                          description: Identifier used to delete the voice
                        provider:
                          type: string
                          example: custom
                        voice:
                          type: string
                          description: >-
                            The voice name, used as provider_config.voice on an
                            agent
                        model:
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
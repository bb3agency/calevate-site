> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Add a new custom LLM model

> Add your own custom Large Language Model to Bolna via API and select it as the LLM for your Bolna voice AI agents.

This request specifies how to add your own Custom LLM Models and use it with Bolna Voice AI agents. Please read about it more from [Custom LLMs](https://www.bolna.ai/docs/custom-llm-inference)


## OpenAPI

````yaml POST /user/model/custom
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
    post:
      description: Add a custom LLM Model
      requestBody:
        description: Add a custom LLM Model
        content:
          application/json:
            schema:
              required:
                - custom_model_name
                - custom_model_url
                - custom_model_key
                - custom_model_family
              properties:
                custom_model_name:
                  type: string
                  description: The model id your endpoint serves, passed through unchanged
                custom_model_url:
                  type: string
                  format: uri
                  description: OpenAI-compatible base URL, including the version segment
                custom_model_key:
                  type: string
                  description: Bearer token sent to your endpoint. Stored encrypted
                custom_model_family:
                  type: string
                  description: Model family, for example qwen, llama or mistral
                custom_model_languages:
                  type: string
                  description: Comma separated language codes. Defaults to en
            examples:
              example-1:
                summary: Example of adding a custom LLM model
                value:
                  custom_model_name: Qwen/Qwen2.5-3B-Instruct
                  custom_model_url: https://your-host/v1
                  custom_model_key: your-endpoint-key
                  custom_model_family: qwen
        required: true
      responses:
        '200':
          description: agent status response
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/AddModelResponse'
        '400':
          description: >-
            The endpoint URL is not reachable publicly, rejected the API key, or
            does not serve the model
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
        '409':
          description: A custom model with this name already exists in this scope
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
components:
  schemas:
    AddModelResponse:
      properties:
        message:
          type: string
          example: model added successfully
          description: Success message for adding the custom model
        status:
          type: string
          enum:
            - added
          example: added
          description: status for the model sent in the request to be added
      type: object
      title: addmodelstatus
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
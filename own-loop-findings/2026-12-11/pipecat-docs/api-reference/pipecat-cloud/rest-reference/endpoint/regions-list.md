---
agent:
  instructions: Use this search API to find relevant content across this site with keywords or natural-language queries, instead of crawling individual pages. Results are returned in Markdown.
  endpoint: https://docs.pipecat.ai/.well-known/search?q={query}
  method: GET
  documentation: https://developers.cloudflare.com/ai-search/how-to/search-for-agents/
---

> ## Documentation Index
> Fetch the complete documentation index at: https://docs.pipecat.ai/llms.txt
> Use this file to discover all available pages before exploring further.

# List Regions

> GET /regions lists all available Pipecat Cloud regions for deploying agents and storing secrets.



## OpenAPI

````yaml GET /regions
openapi: 3.0.0
info:
  title: Pipecat Cloud
  version: 1.0.0
  description: >-
    REST API for Pipecat Cloud. The public API (`/v1/public`, authenticated with
    a public API key) starts agent sessions and proxies requests to them. The
    private API (`/v1`, authenticated with a private API key) manages agents,
    secrets, builds, regions, and organization settings.
servers:
  - url: https://api.pipecat.daily.co/v1
    description: Private API server
security: []
paths:
  /regions:
    get:
      summary: List available regions
      description: >-
        Retrieve a list of all regions available for deploying agents and
        storing secrets. This endpoint can be accessed using either Clerk
        authentication or a Private API key.
      operationId: listRegions
      responses:
        '200':
          description: List of available regions
          content:
            application/json:
              schema:
                type: object
                properties:
                  regions:
                    type: array
                    items:
                      $ref: '#/components/schemas/Region'
              example:
                regions:
                  - code: us-west
                    display_name: US West (Oregon)
                    supported_architectures:
                      - arm64
                    default_architecture: arm64
                    self_hosted: false
                  - code: us-east
                    display_name: US East (Virginia)
                    supported_architectures:
                      - arm64
                    default_architecture: arm64
                    self_hosted: false
                  - code: eu-central
                    display_name: Europe (Frankfurt)
                    supported_architectures:
                      - arm64
                    default_architecture: arm64
                    self_hosted: false
                  - code: ap-south
                    display_name: Asia Pacific (Mumbai)
                    supported_architectures:
                      - arm64
                    default_architecture: arm64
                    self_hosted: false
                  - code: uk-south
                    display_name: UK South (London)
                    supported_architectures:
                      - arm64
                    default_architecture: arm64
                    self_hosted: false
        '401':
          description: Unauthorized - Invalid or missing authentication
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/ErrorResponse'
              example:
                error: Unauthorized
                code: '401'
        '500':
          description: Internal server error
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/ErrorResponse'
              example:
                error: Internal server error
                code: '500'
      security:
        - PrivateKeyAuth: []
components:
  schemas:
    Region:
      type: object
      properties:
        code:
          type: string
          description: Region code identifier (e.g., 'us-west', 'eu-central')
          example: us-west
        display_name:
          type: string
          description: Human-readable region name
          example: US West (Oregon)
        supported_architectures:
          type: array
          items:
            type: string
            enum:
              - amd64
              - arm64
          description: CPU architectures agents can be deployed with in this region.
          example:
            - arm64
        default_architecture:
          type: string
          enum:
            - amd64
            - arm64
          description: The architecture used when a deploy does not specify one.
          example: arm64
        self_hosted:
          type: boolean
          description: >-
            `true` for a self-hosted region your organization operates; `false`
            for a Daily-hosted region.
          example: false
      required:
        - code
        - display_name
    ErrorResponse:
      type: object
      properties:
        error:
          type: string
          description: Error message describing what went wrong
        code:
          type: string
          description: >-
            Error code for programmatic handling. For general errors it is the
            HTTP status as a string, such as `"404"`. Deployment-related codes
            (PCC-*) are documented at
            https://docs.pipecat.ai/pipecat-cloud/fundamentals/error-codes
      required:
        - error
        - code
  securitySchemes:
    PrivateKeyAuth:
      type: http
      scheme: bearer
      description: >-
        Authentication requires a Pipecat Cloud Private API token.


        Generate a Private API key from your Dashboard (Settings > API Keys >
        Private > Create key) and include it as a Bearer token in the
        Authorization header.

````

This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
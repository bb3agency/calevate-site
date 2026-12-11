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

# Update Organization Properties

> PATCH /properties updates configurable properties for your Pipecat Cloud organization, such as organization defaults.



## OpenAPI

````yaml PATCH /properties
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
  /properties:
    patch:
      summary: Update organization properties
      description: >-
        Update one or more configurable properties for your organization. Only
        public (user-configurable) properties can be modified via this endpoint.
        Properties are validated against their schema and constraints before
        being applied. Returns the complete property schema including metadata
        for all properties.
      operationId: updateProperties
      requestBody:
        required: true
        content:
          application/json:
            schema:
              type: object
              properties:
                defaultRegion:
                  type: string
                  description: >-
                    Default region for new service deployments. Must be one of
                    the [available
                    regions](/pipecat-cloud/rest-reference/endpoint/regions-list)
                    for your organization.
                  example: us-west
              additionalProperties: false
            examples:
              updateDefaultRegion:
                summary: Update default region
                value:
                  defaultRegion: eu-central
      responses:
        '200':
          description: Properties successfully updated
          content:
            application/json:
              schema:
                type: object
                properties:
                  properties:
                    type: object
                    additionalProperties:
                      $ref: '#/components/schemas/PropertySchema'
              example:
                properties:
                  defaultRegion:
                    description: Default region for new service deployments
                    type: string
                    readOnly: false
                    currentValue: eu-central
                    default: us-west
                    availableValues:
                      - us-west
                      - us-east
                      - eu-central
                      - ap-south
                      - uk-south
        '400':
          description: Bad request - Invalid property name, value, or validation error
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/ErrorResponse'
              examples:
                invalidProperty:
                  summary: Invalid property name
                  value:
                    error: Property 'invalidProp' is not a valid property
                    code: '400'
                invalidRegion:
                  summary: Invalid region value
                  value:
                    error: >-
                      Region 'invalid-region' is not available. Available
                      regions: us-west, us-east, eu-central, ap-south, uk-south
                    code: '400'
                emptyUpdate:
                  summary: No properties provided
                  value:
                    error: No properties provided
                    code: '400'
        '401':
          description: Unauthorized - Invalid or missing API key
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
    PropertySchema:
      type: object
      description: Schema information for a single property
      properties:
        type:
          type: string
          description: Property data type (string, number, boolean, array, etc.)
          example: string
        description:
          type: string
          description: Human-readable description of the property
          example: Default region for new service deployments
        default:
          description: Default value when property is not set
        currentValue:
          description: Current value of the property for this organization
        readOnly:
          type: boolean
          description: Whether this property is read-only (cannot be modified via API)
          example: false
        availableValues:
          type: array
          description: List of valid values for this property (if applicable)
          items: {}
      required:
        - type
        - description
        - default
        - currentValue
        - readOnly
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
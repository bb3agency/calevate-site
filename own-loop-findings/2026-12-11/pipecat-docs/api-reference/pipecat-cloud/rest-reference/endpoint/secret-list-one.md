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

# Get Secret Set Details

> GET /secrets/{setName} returns the key-value pairs for a specific Pipecat Cloud secret set.



## OpenAPI

````yaml GET /secrets/{setName}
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
  /secrets/{setName}:
    get:
      summary: Get a specific secret set
      description: >-
        Retrieve the keys (not values) of a specific secret set. Image pull
        secrets cannot be retrieved.
      operationId: getSecretSet
      parameters:
        - name: setName
          in: path
          required: true
          description: Name of the secret set to retrieve
          schema:
            type: string
            pattern: ^[a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*$
            minLength: 3
            maxLength: 63
      responses:
        '200':
          description: Secret set details, including readiness status
          content:
            application/json:
              schema:
                type: object
                properties:
                  region:
                    type: string
                    description: The region where the secret set is stored
                  status:
                    type: string
                    enum:
                      - pending
                      - ready
                      - failed
                      - unknown
                    description: >-
                      Readiness state. `pending` while provisioning is in
                      flight, `ready` once the set can be bound to a deploy,
                      `failed` if provisioning could not complete. `unknown` if
                      readiness could not be verified because a self-hosted
                      region was unreachable.
                  errorMessage:
                    type: string
                    description: >-
                      Customer-facing message returned only when `status` is
                      `failed`. Generic by design — internal diagnostic details
                      are kept in platform logs.
                  secrets:
                    type: array
                    items:
                      $ref: '#/components/schemas/SecretKey'
                  source:
                    type: string
                    enum:
                      - managed
                      - referenced
                    description: >-
                      `managed` when Pipecat Cloud stores the set's values;
                      `referenced` when the set points at a Kubernetes Secret in
                      a self-hosted region and Pipecat Cloud holds only its
                      name, region, type, and readiness.
                    example: managed
              example:
                region: us-west
                status: ready
                secrets:
                  - fieldName: API_KEY
                  - fieldName: DATABASE_URL
                  - fieldName: JWT_SECRET
                source: managed
        '400':
          description: Bad request - Cannot retrieve image pull secrets
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/ErrorResponse'
              example:
                error: Cannot retrieve image pull secrets by name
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
        '404':
          description: Secret set not found
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/ErrorResponse'
              example:
                error: Set not found
                code: '404'
        '500':
          description: Internal server error
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/ErrorResponse'
      security:
        - PrivateKeyAuth: []
components:
  schemas:
    SecretKey:
      type: object
      properties:
        fieldName:
          type: string
          description: Name of the secret key (values are not returned for security)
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
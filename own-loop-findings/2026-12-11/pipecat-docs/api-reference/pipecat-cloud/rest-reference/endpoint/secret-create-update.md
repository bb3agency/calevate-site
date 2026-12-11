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

# Create or Update Secrets

> PUT /secrets/{setName} creates or updates a Pipecat Cloud secret set and its key-value pairs.



## OpenAPI

````yaml PUT /secrets/{setName}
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
    put:
      summary: Create or update a secret set
      description: >-
        Create a new secret set or update an existing one. Supports both regular
        secrets (multiple key-value pairs) and image pull secrets.


        Provisioning is **asynchronous**: the response is `202 Accepted` once
        the values have been stored, and the secret set is then provisioned into
        the target region in the background. Use `GET /secrets/{setName}` to
        observe the readiness status (`pending` → `ready`). Deploys that bind a
        secret set whose status is not `ready` are rejected with `409 Conflict`.
      operationId: upsertSecretSet
      parameters:
        - name: setName
          in: path
          required: true
          description: Name of the secret set to create or update
          schema:
            type: string
            pattern: ^[a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*$
            minLength: 3
            maxLength: 63
      requestBody:
        required: true
        content:
          application/json:
            schema:
              oneOf:
                - $ref: '#/components/schemas/RegularSecretsRequest'
                - $ref: '#/components/schemas/ImagePullSecretRequest'
            examples:
              regularSecrets:
                summary: Regular secrets
                description: Create or update a set with multiple key-value pairs
                value:
                  secrets:
                    - secretKey: API_KEY
                      secretValue: your-api-key
                    - secretKey: DATABASE_URL
                      secretValue: postgresql://user:pass@host:5432/db
                  region: us-west
              imagePullSecret:
                summary: Image pull secret
                description: Create or update an image pull secret
                value:
                  isImagePullSecret: true
                  host: https://index.docker.io/v1/
                  secretValue: your-docker-auth-token
                  region: us-west
      responses:
        '202':
          description: >-
            Secret set accepted. Values have been stored and the set is being
            provisioned into the target region in the background. Poll `GET
            /secrets/{setName}` until `status` is `ready` before binding it to a
            deploy.
          content:
            application/json:
              schema:
                type: object
                properties:
                  status:
                    type: string
                    enum:
                      - OK
                  region:
                    type: string
                    description: The region where the secret set was created or exists
                required:
                  - status
                  - region
              example:
                status: OK
                region: us-west
        '400':
          description: Bad request - Invalid parameters or operation not allowed
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/ErrorResponse'
              examples:
                invalidImagePullSecretUpdate:
                  summary: Invalid image pull secret update
                  value:
                    error: >-
                      Must provide isImagePullSecret, host, and secretValue to
                      update an image pull secret
                    code: '400'
                cannotChangeSecretType:
                  summary: Cannot change secret type
                  value:
                    error: >-
                      Cannot update existing regular secrets to image pull
                      secrets
                    code: '400'
                regionMismatch:
                  summary: Region mismatch
                  value:
                    error: >-
                      Secret already exists in region 'us-west'. Cannot change
                      region to 'us-east'.
                    code: '400'
                invalidRegion:
                  summary: Invalid region access
                  value:
                    error: Invalid region or organization does not have access
                    code: '400'
                validationError:
                  summary: Validation error
                  value:
                    error: Invalid request format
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
        '409':
          description: >-
            Conflict - Another request is modifying this secret set
            concurrently. Retry the request.
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/ErrorResponse'
              example:
                error: >-
                  Secret set 'my-secrets' was modified concurrently. Please
                  retry.
                code: '409'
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
    RegularSecretsRequest:
      type: object
      properties:
        secrets:
          type: array
          items:
            type: object
            properties:
              secretKey:
                type: string
                description: Name of the secret key
              secretValue:
                type: string
                description: Value of the secret
            required:
              - secretKey
              - secretValue
          minItems: 1
          description: Array of secret key-value pairs
        region:
          type: string
          description: >-
            The region where the secret set will be created. If not specified,
            defaults to the organization's default region. Secrets must be in
            the same region as the agents that use them. Cannot be changed after
            creation.
          example: us-west
      required:
        - secrets
    ImagePullSecretRequest:
      type: object
      properties:
        isImagePullSecret:
          type: boolean
          enum:
            - true
          description: Must be true for image pull secrets
        host:
          type: string
          format: uri
          description: >-
            Host URL. A trailing slash will be added automatically if not
            present.
          example: https://index.docker.io/v1/
        secretValue:
          type: string
          description: Authentication token or credentials
        region:
          type: string
          description: >-
            The region where the secret set will be created. If not specified,
            defaults to the organization's default region. Secrets must be in
            the same region as the agents that use them.
          example: us-west
      required:
        - isImagePullSecret
        - host
        - secretValue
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
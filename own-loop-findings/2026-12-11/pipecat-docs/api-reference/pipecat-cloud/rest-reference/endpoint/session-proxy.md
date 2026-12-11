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

# Session API

> Proxy HTTP requests to endpoints defined in your running Pipecat Cloud bot: GET, POST, PUT, PATCH, DELETE, OPTIONS, and HEAD.

Send HTTP requests to endpoints defined in your running bot. Supports `GET`, `POST`, `PUT`, `PATCH`, `DELETE`, `OPTIONS`, and `HEAD` methods.

## Request Headers

Headers are forwarded to your bot with these exceptions:

* `host` - Excluded
* `content-length` - Excluded
* `authorization` - Excluded (authentication is handled by the API gateway)
* `accept-encoding` - Replaced with `identity`. Return your response uncompressed: a `gzip` or `deflate` response is decompressed for the caller, and other codings aren't supported

## Redirects

A redirect from your bot is followed only if it stays on your bot's own server, such as the redirect FastAPI sends to add a trailing slash. Up to 5 redirects are followed per request.

Use a relative path in `Location`. An absolute URL has to match the address Pipecat Cloud used to reach your bot, so one naming `localhost` or using `https://` is treated as leaving the server.

A redirect anywhere else, or a longer chain, returns `502` to the caller. To send a caller elsewhere, return the URL in your response body.

> [!NOTE]
>
> Requires base image version `0.1.2` or later. See the [Session API
> guide](https://docs.pipecat.ai/pipecat-cloud/guides/session-api.md) for setup instructions and examples.


## OpenAPI

````yaml GET /{serviceName}/sessions/{sessionId}/{path}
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
  /{serviceName}/sessions/{sessionId}/{path}:
    servers:
      - url: https://api.pipecat.daily.co/v1/public
        description: Public API server
    get:
      summary: Send GET request to session
      description: >-
        Proxies a GET request to an endpoint defined in your running bot. The
        response is returned directly from the bot.
      operationId: sessionProxyGet
      parameters:
        - $ref: '#/components/parameters/ServiceName'
        - $ref: '#/components/parameters/SessionId'
        - $ref: '#/components/parameters/Path'
      responses:
        '200':
          description: Successful response from the bot
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/ProxiedResponse'
        '400':
          $ref: '#/components/responses/ServiceNotAvailable'
        '401':
          $ref: '#/components/responses/Unauthorized'
        '404':
          $ref: '#/components/responses/NotFound'
        '410':
          $ref: '#/components/responses/SessionEnded'
        '500':
          $ref: '#/components/responses/InternalServerError'
        '502':
          $ref: '#/components/responses/BotResponseFailed'
        '503':
          $ref: '#/components/responses/RegionUnavailable'
        '504':
          $ref: '#/components/responses/AgentTimeout'
      security:
        - PublicKeyAuth: []
components:
  parameters:
    ServiceName:
      name: serviceName
      in: path
      required: true
      description: Name of the deployed agent
      schema:
        type: string
      example: my-agent
    SessionId:
      name: sessionId
      in: path
      required: true
      description: Session ID returned from the start endpoint
      schema:
        type: string
        format: uuid
      example: 57af5437-97a2-4646-9873-a5c5935bd705
    Path:
      name: path
      in: path
      required: true
      description: The endpoint path defined in your bot using the `@app` decorator
      schema:
        type: string
      example: status
  schemas:
    ProxiedResponse:
      type: object
      description: >-
        Response from your bot endpoint. The schema depends on what your bot
        returns.
      additionalProperties: true
      example:
        status: active
        message_count: 5
        user_name: Alice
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
  responses:
    ServiceNotAvailable:
      description: Service deployment is not available
      content:
        application/json:
          schema:
            $ref: '#/components/schemas/ErrorResponse'
          example:
            error: >-
              Attempt to start agent when deployment is not in ready state. Is
              your image pull secret valid?
            code: PCC-1001
    Unauthorized:
      description: Invalid or missing API key
      content:
        application/json:
          schema:
            $ref: '#/components/schemas/ErrorResponse'
          example:
            error: Unauthorized / token expired
            code: '401'
    NotFound:
      description: Service or session not found
      content:
        application/json:
          schema:
            $ref: '#/components/schemas/ErrorResponse'
          example:
            error: Service not found
            code: '404'
    SessionEnded:
      description: The session has already ended
      content:
        application/json:
          schema:
            allOf:
              - $ref: '#/components/schemas/ErrorResponse'
              - type: object
                properties:
                  endedAt:
                    type: string
                    format: date-time
                    description: When the session ended
                  endState:
                    type: string
                    enum:
                      - completed
                      - ended_before_agent_start
                      - agent_start_timeout
                      - terminated
                      - agent_error
                      - start_refused
                      - unknown
                    description: How the session ended
          example:
            error: Session has ended.
            code: SESSION-ENDED
            endedAt: '2026-01-15T10:30:00.000Z'
            endState: completed
    InternalServerError:
      description: Internal server error
      content:
        application/json:
          schema:
            $ref: '#/components/schemas/ErrorResponse'
          example:
            error: >-
              Internal server error. Please check logs for more information or
              contact support.
            code: '500'
    BotResponseFailed:
      description: >-
        Pipecat Cloud couldn't get a usable response from your bot: the bot
        couldn't be reached, its response couldn't be read, or it sent a
        redirect that isn't followed. Can also be your bot's own `502`, passed
        through unchanged with its own body
      content:
        application/json:
          schema:
            type: object
            properties:
              error:
                type: string
                description: Error message describing what went wrong
            required:
              - error
          example:
            error: Bot redirected outside its pod
    RegionUnavailable:
      description: >-
        The region hosting the agent can't be reached right now. Retry after the
        delay in the `Retry-After` header. Can also be your bot's own `503`,
        passed through unchanged with its own body and headers
      headers:
        Retry-After:
          description: >-
            Seconds to wait before retrying. Added by Pipecat Cloud only when
            the region can't be reached
          schema:
            type: integer
      content:
        application/json:
          schema:
            type: object
            properties:
              error:
                type: string
                description: Error message describing what went wrong
              code:
                type: string
                description: Error code for programmatic handling, when present
            required:
              - error
          example:
            error: Region 'us-west' is not reachable right now. Please retry shortly.
            code: '503'
    AgentTimeout:
      description: >-
        Your bot didn't respond before the request timed out. Can also be your
        bot's own `504`, passed through unchanged with its own body
      content:
        application/json:
          schema:
            type: object
            properties:
              error:
                type: string
                description: Error message describing what went wrong
              code:
                type: string
                description: Error code for programmatic handling, when present
            required:
              - error
          example:
            error: The agent did not respond before the request timed out.
            code: '504'
  securitySchemes:
    PublicKeyAuth:
      type: http
      scheme: bearer
      description: >-
        Authentication using a Pipecat Cloud public API key.


        Generate a public API key from your Dashboard (Settings > API Keys >
        Public > Create key) and include it as a Bearer token in the
        Authorization header.

````

This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
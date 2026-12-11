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

# Start an Agent Session

> POST /{agentName}/start starts a new session with a deployed Pipecat Cloud agent.

This endpoint starts a new instance of a deployed agent. You can optionally create a Daily room for the service to connect to.


## OpenAPI

````yaml POST /{agentName}/start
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
  /{agentName}/start:
    servers:
      - url: https://api.pipecat.daily.co/v1/public
        description: Public API server
    post:
      summary: Start a service instance
      operationId: startService
      parameters:
        - name: agentName
          in: path
          required: true
          description: Name of the agent to start
          schema:
            type: string
      requestBody:
        required: true
        content:
          application/json:
            schema:
              $ref: '#/components/schemas/StartRequest'
      responses:
        '200':
          description: Service started successfully
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/StartResponse'
        '400':
          description: Invalid request
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/ErrorResponse'
        '401':
          $ref: '#/components/responses/Unauthorized'
        '409':
          description: >-
            Conflict - The agent's deployment can't take this request until it
            settles: a new deployment is still rolling out, the latest one
            hasn't finished reporting what it can serve, or the latest one
            failed while the previous one keeps serving. Retry with backoff;
            after a failed deployment, a retry succeeds only once a later
            deployment completes. See [Errors](/pipecat-cloud/guides/moq#errors)
            in the Media over QUIC guide.
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/ErrorResponse'
              example:
                error: >-
                  transport: "moq" cannot be used yet: this agent's deployment
                  has not finished reporting what it can serve. This can take a
                  few minutes after a deploy; retry with backoff, and contact
                  support if it persists.
                code: '409'
      security:
        - PublicKeyAuth: []
components:
  schemas:
    StartRequest:
      type: object
      properties:
        createDailyRoom:
          type: boolean
          default: false
          description: Whether to create a Daily room for the service instance
          example: true
        dailyRoomProperties:
          type: object
          description: >-
            Optional configuration for the Daily room. Only used when
            createDailyRoom is true.


            See [Daily API
            documentation](https://docs.daily.co/reference/rest-api/rooms/config)
            for supported properties.
          example:
            enable_recording: cloud
        dailyMeetingTokenProperties:
          type: object
          description: >-
            Optional configuration for the Daily meeting token. Only used when
            createDailyRoom is true.


            See [Daily API
            documentation](https://docs.daily.co/reference/rest-api/meeting-tokens/config)
            for supported properties.
          example:
            is_owner: true
            start_cloud_recording: true
        enableDefaultIceServers:
          type: boolean
          default: false
          description: >-
            Whether to use the default STUN/TURN ICE servers provided by Pipecat
            Cloud.
          example: true
        transport:
          type: string
          description: >-
            Explicitly specify which transport the bot should use. `moq` starts
            a Media over QUIC session: the response's `moq` field carries what
            the browser transport needs, and `createDailyRoom` and
            `enableDefaultIceServers` cannot be set to `true` with it. Around a
            deploy, a `moq` start can get `409 Conflict`; see the 409 response.
            See the [Media over QUIC guide](/pipecat-cloud/guides/moq).
          enum:
            - daily
            - webrtc
            - websocket
            - moq
          example: webrtc
        body:
          type: object
          description: >-
            Arbitrary user data / configuration object to pass to the service
            instance. Accessible as the first parameter of the `bot` method or
            custom entry point. Maximum size: 1 MB for `transport: "daily"`,
            `"webrtc"` or `"moq"`, 4 KB for `"websocket"`. For `transport:
            "websocket"`, the body is returned in the response's `body` field
            base64-encoded; the service must be deployed with `websocket_auth =
            "token"` to use this encoding convenience. See the [`Starting
            Sessions`
            docs](/pipecat-cloud/fundamentals/active-sessions#passing-data) for
            details.
          example:
            foo: bar
    StartResponse:
      type: object
      properties:
        token:
          type: string
          description: >-
            HMAC session token for WebSocket authentication (only when transport
            is "websocket")
          example: >-
            eyJzaCI6Im15LWFnZW50Lm15LW9yZyIsImV4cCI6MTcxMjgwMDAwMCwibm9uY2UiOiJhYmMxMjMifQ.dGVzdC1zaWduYXR1cmU
        wsUrl:
          type: string
          description: WebSocket URL to connect to (only when transport is "websocket")
          example: wss://us-west.api.pipecat.daily.co/ws/generic/my-agent.my-org
        body:
          type: string
          description: >-
            Base64-encoded JSON body for the bot (only when transport is
            "websocket" and the request included a `body`). URL-encode it and
            append it to `wsUrl` as the `?body=` query parameter when
            connecting.
          example: eyJjYWxsZXJfaWQiOiJhYmMxMjMifQ==
        dailyRoom:
          type: string
          description: URL of the created Daily room (if createDailyRoom was set to true)
          example: >-
            https://cloud-354b1860310a444ba0f528b6a2f467c4.daily.co/qZbK9nyXCDCmQ0zDDZta
        dailyToken:
          type: string
          description: Token to access the Daily room (if createDailyRoom was set to true)
          example: eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...
        sessionId:
          type: string
          description: Session ID for the created session
          example: 639f91d8-d511-4677-a83b-bd7564d5d92f
        moq:
          type: object
          description: >-
            What `@pipecat-ai/moq-transport` needs to join the session (only
            when transport is "moq"). Pass the whole response to the transport's
            `connect()`, which `startBotAndConnect()` does for you, and the
            transport reads this field itself. See the [Media over QUIC
            guide](/pipecat-cloud/guides/moq).
          properties:
            relayUrl:
              type: string
              description: >-
                The URL of the MoQ relays in the agent's region, with the
                browser's credential for this session in its query string. Treat
                it as a secret.
              example: >-
                https://us-west.moq.pipecat.daily.co/?jwt=eyJhbGciOiJFUzI1NiIs...
            certHash:
              type: string
              nullable: true
              description: >-
                Always null: the relays use publicly trusted certificates, so
                there is no certificate to pin.
              example: null
            namespace:
              type: string
              description: >-
                The session's namespace. The browser publishes under
                `<namespace>/<clientId>` and subscribes to
                `<namespace>/<botId>`.
              example: pcc/639f91d8-d511-4677-a83b-bd7564d5d92f
            clientId:
              type: string
              description: The browser's participant ID.
              example: request
            botId:
              type: string
              description: The bot's participant ID.
              example: response
            transcriptTrack:
              type: string
              description: >-
                The name of the track, on each side's broadcast, that carries
                that side's RTVI messages.
              example: transcript.json.z
        iceConfig:
          type: object
          description: >-
            ICE server configuration (only included when enableDefaultIceServers
            is true)
          properties:
            iceServers:
              type: array
              items:
                type: object
                properties:
                  urls:
                    type: array
                    items:
                      type: string
                    description: Array of STUN/TURN server URLs
                  username:
                    type: string
                    description: Authentication username for TURN servers
                  credential:
                    type: string
                    description: Authentication credential for TURN servers
          example:
            iceServers:
              - urls:
                  - stun:stun.cloudflare.com:3478
                  - turn:turn.cloudflare.com:3478?transport=udp
                  - turn:turn.cloudflare.com:3478?transport=tcp
                  - turns:turn.cloudflare.com:5349?transport=tcp
                username: g061f2543c0c7aab7d4b087ad407709...
                credential: e6330e0a539d4cfe9cf9f01b9eb2f...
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
    Unauthorized:
      description: Invalid or missing API key
      content:
        application/json:
          schema:
            $ref: '#/components/schemas/ErrorResponse'
          example:
            error: Unauthorized / token expired
            code: '401'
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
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

# Retrieve Agent Logs

> GET /agents/{agentName}/logs returns execution logs for a Pipecat Cloud agent, with filtering and pagination options.



## OpenAPI

````yaml GET /agents/{agentName}/logs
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
  /agents/{agentName}/logs:
    get:
      summary: Get agent logs
      description: >-
        Retrieves logs for the specified agent with optional filtering and
        pagination.
      operationId: getLogs
      parameters:
        - name: agentName
          in: path
          required: true
          description: Name of the agent to retrieve logs for
          schema:
            type: string
        - name: limit
          in: query
          required: false
          description: Maximum number of log entries to return
          schema:
            type: integer
            default: 10
        - name: offset
          in: query
          required: false
          description: Number of log entries to skip
          schema:
            type: integer
            default: 0
        - name: deploymentId
          in: query
          required: false
          description: Filter logs to a specific deployment ID
          schema:
            type: string
        - name: sessionId
          in: query
          required: false
          description: Filter logs to a specific session ID
          schema:
            type: string
        - name: query
          in: query
          required: false
          description: Free-text search query to filter logs
          schema:
            type: string
        - name: order
          in: query
          required: false
          description: Sort order for logs
          schema:
            type: string
            enum:
              - asc
              - desc
            default: desc
        - name: startTime
          in: query
          required: false
          description: Filter logs to those after this Unix timestamp
          schema:
            type: integer
        - name: endTime
          in: query
          required: false
          description: Filter logs to those before this Unix timestamp
          schema:
            type: integer
      responses:
        '200':
          description: Agent logs retrieved successfully
          content:
            application/json:
              schema:
                type: object
                properties:
                  total:
                    type: object
                    properties:
                      value:
                        type: integer
                        description: Total number of log entries matching the query
                      relation:
                        type: string
                        enum:
                          - eq
                          - gte
                        description: >-
                          Relation type for the total count (eq = exact, gte =
                          greater than or equal)
                  logs:
                    type: array
                    description: List of log entries
                    items:
                      type: object
                      properties:
                        log:
                          type: string
                          description: Log message content
                        timestamp:
                          type: string
                          format: date-time
                          description: Timestamp when the log was generated
                        deploymentId:
                          type: string
                          description: ID of the deployment that generated the log
                          nullable: true
              example:
                total:
                  value: 79
                  relation: eq
                logs:
                  - log: 'INFO:     Finished server process [1]'
                    timestamp: '2025-04-18T20:34:17.153744602Z'
                  - log: 'INFO:     Application shutdown complete.'
                    timestamp: '2025-04-18T20:34:17.153706059Z'
                  - log: 'INFO:     Waiting for application shutdown.'
                    timestamp: '2025-04-18T20:34:17.153611029Z'
                  - log: >-
                      INFO:     Uvicorn running on http://0.0.0.0:8080 (Press
                      CTRL+C to quit)
                    timestamp: '2025-04-18T20:32:42.246099974Z'
                  - log: 'INFO:     Application startup complete.'
                    timestamp: '2025-04-18T20:32:42.245760327Z'
        '400':
          description: Invalid query parameters
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/ErrorResponse'
              example:
                error: Invalid timestamp format
                code: '400'
        '404':
          description: Agent not found
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/ErrorResponse'
              example:
                error: Not found
                code: '404'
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
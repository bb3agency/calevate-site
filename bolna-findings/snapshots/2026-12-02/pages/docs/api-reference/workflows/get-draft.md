> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Get workflow draft API

> Read a workflow's stored draft definition and its current revision, the compare-and-set token you pass back when saving the draft.



## OpenAPI

````yaml GET /workflows/{workflow_id}/draft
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
  /workflows/{workflow_id}/draft:
    get:
      description: >-
        Reads the stored draft definition and its current revision. Use it to
        resync the revision before a save.
      parameters:
        - in: path
          name: workflow_id
          required: true
          schema:
            type: string
            format: uuid
          description: The unique `id` of the workflow
      responses:
        '200':
          description: The draft definition and revision
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/WorkflowDraft'
        '404':
          description: Workflow not found, or it has no draft
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/WorkflowError'
components:
  schemas:
    WorkflowDraft:
      type: object
      required:
        - definition
        - revision
      properties:
        definition:
          $ref: '#/components/schemas/WorkflowDefinition'
        revision:
          type: integer
          description: >-
            Current draft revision — send it back as `expected_revision` when
            saving.
    WorkflowError:
      type: object
      description: >-
        Error envelope returned by every workflow endpoint. `detail.code` is a
        stable machine-readable code; extra keys (such as `current_revision` on
        `revision_conflict`, `execution_id` on `duplicate_run`, or `issues` on
        `invalid_definition`) ride alongside it.
      required:
        - detail
      properties:
        detail:
          type: object
          additionalProperties: true
          required:
            - code
            - message
          properties:
            code:
              type: string
              description: Machine-readable error code.
              example: revision_conflict
            message:
              type: string
              description: Human-readable explanation.
    WorkflowDefinition:
      type: object
      description: >
        The workflow graph. `nodes` is a flat list of node envelopes — `{id,
        type, name, config, cases}` — where `type` is one of `start`, `agent`,
        `extraction`, `api`, `callback`, `time`, `retry`, `aisensy_whatsapp` or
        `end`. Each node's `cases` array routes to the next node via condition
        expressions (`time` nodes use a single `to` instead, `end` nodes have
        neither). See [Nodes](/workflows/nodes) and [Conditions and
        variables](/workflows/conditions-and-variables) for the full schema, and
        the [Node Types API](/api-reference/workflows/node-types) for every
        config parameter with defaults and bounds.
      required:
        - entry_node_id
        - on_no_match
        - nodes
      properties:
        entry_node_id:
          type: string
          description: The `id` of the workflow's single `start` node.
          example: n_start
        on_no_match:
          type: string
          description: >-
            Workflow-wide fallback — the node an execution moves to when none of
            a node's cases match and the node declares no `on_no_match` of its
            own. Usually an `end` node.
          example: n_end_unhandled
        nodes:
          type: array
          maxItems: 200
          description: The node envelopes making up the graph.
          items:
            type: object
      example:
        entry_node_id: n_start
        on_no_match: n_end_unhandled
        nodes:
          - id: n_start
            type: start
            config:
              trigger:
                kind: manual
            cases:
              - when:
                  always: true
                then:
                  to: n_call1
          - id: n_call1
            type: agent
            name: Qualify
            config:
              agent_id: 123e4567-e89b-12d3-a456-426655440000
              timeout_s: 3600
            cases:
              - when:
                  cmp: '=='
                  left:
                    var: call.status
                  right:
                    const: completed
                then:
                  to: n_end_done
          - id: n_end_done
            type: end
            config:
              label: reached
              outcome: success
          - id: n_end_unhandled
            type: end
            config:
              label: unhandled
              outcome: failure
  securitySchemes:
    bearerAuth:
      type: http
      scheme: bearer

````

This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
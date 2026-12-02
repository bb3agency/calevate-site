> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Create batch API

> Discover how to create a batch for Bolna Voice AI agent by uploading a CSV file containing user contact numbers and prompt variable details for users.

> [!NOTE]
>
> This is the API route. To run batches from the platform, upload your CSV under **Deploy → Batches** in the dashboard — see [Batch Calling from the dashboard](https://www.bolna.ai/docs/outbound/batch-calling.md#how-to-run-batches-from-the-dashboard).

Creates a new batch campaign by uploading a CSV of recipients. Returns HTTP **201** with a `batch_id`. The batch does not start calling until you call `POST /batches/{batch_id}/schedule`.

## CSV format

```csv theme={"system"}
contact_number,customer_name,appointment_day
+919876543210,Asha,Friday
+919812345678,Ravi,Monday
```

* `contact_number` is **required** — E.164 format
* Any other column becomes a `{variable}` available in your agent's prompt and welcome message
* The per-call execution stores these columns in `context_details.recipient_data`

## Example request

Use `multipart/form-data` — **not** JSON.

```bash curl theme={"system"}
curl https://api.bolna.ai/batches \
  -H "Authorization: Bearer $BOLNA_API_KEY" \
  -F "agent_id=123e4567-e89b-12d3-a456-426655440000" \
  -F "file=@recipients.csv"
```

```python Python (stdlib) theme={"system"}
import os, urllib.request
from io import BytesIO

# See public/examples/bolna_batch_test.py for a complete implementation
```

```json 201 Response theme={"system"}
{
  "batch_id": "3c90c3cc0d444b5088888dd25736052a",
  "state": "created"
}
```

## Split a batch across agent versions

Pass `version_split` to split the batch's contacts across 2 to 4 [versions of the agent](https://www.bolna.ai/docs/api-reference/agent/v2/versions/overview), by percentage:

```bash curl theme={"system"}
curl https://api.bolna.ai/batches \
  -H "Authorization: Bearer $BOLNA_API_KEY" \
  -F "agent_id=123e4567-e89b-12d3-a456-426655440000" \
  -F "file=@recipients.csv" \
  -F 'version_split={"arms":[{"agent_version_id":"0c6a5e0e-7b8f-4d1a-9f2e-3a4b5c6d7e8f","weight":70},{"agent_version_id":"9e8d7c6b-5a4f-4e3d-8c2b-1a0f9e8d7c6b","weight":30}]}'
```

* Each arm needs a different `agent_version_id` of this agent, and a whole-number `weight` from 1 to 99. The weights must add up to 100.
* Every contact is assigned a version when the batch is created. The split is exact: 70/30 of 10 contacts calls 7 on the first version and 3 on the second, in random order. Retries keep the contact's version.
* Calls outside the batch keep using the live version.
* Every version must use the live version's telephony provider.
* Batches with a workflow can't be A/B tested.

An invalid `version_split` returns **400** with a `message` saying what's wrong. [List all batches](https://www.bolna.ai/docs/api-reference/batches/get_batches.md) and [Get batch](https://www.bolna.ai/docs/api-reference/batches/get_batch.md) return the split as `version_split`, with each version's `version_name`. To see which version handled each call, read `agent_version_id` on the batch's executions. For every way to A/B test versions, see [A/B test agent versions](https://www.bolna.ai/docs/agents/ab-testing.md).

## Next step: schedule the batch

A created batch is idle until scheduled. Call `POST /batches/{batch_id}/schedule` with a `scheduled_at` timestamp:

```json Schedule request (form-data) theme={"system"}
scheduled_at=2026-06-23T18:30:00+00:00
```

> [!WARNING]
>
> Use a **numeric UTC offset** like `+00:00` — the `Z` suffix is rejected with a 500. The time must be at least 2 minutes in the future, and Bolna rounds the start up to the next 10-minute mark.

See the [Batch Quickstart](https://www.bolna.ai/docs/quickstarts/batch.md) for a complete walk-through including scheduling and result retrieval.


## OpenAPI

````yaml POST /batches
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
  /batches:
    post:
      description: Create batch for agent
      requestBody:
        content:
          multipart/form-data:
            schema:
              type: object
              properties:
                agent_id:
                  type: string
                  format: uuid
                  description: The ID of the agent
                file:
                  type: string
                  format: binary
                  description: CSV file to upload
                from_phone_numbers:
                  type: array
                  items:
                    type: string
                  description: >-
                    List of phone numbers from which the batch calls will be
                    made. Each number must include the country code in
                    [E.164](https://en.wikipedia.org/wiki/E.164) format. Pass
                    multiple values to use multiple originating numbers.
                  example:
                    - '+919876543210'
                    - '+919876543211'
                retry_config:
                  type: string
                  description: >-
                    JSON string containing retry configuration for failed calls.
                    See [auto-retry documentation](/outbound/auto-retry) for
                    details. Example -
                    `{"enabled":true,"max_retries":2,"retry_intervals_minutes":[15,30],"prioritize_retries":true}`
                webhook_url:
                  type: string
                  format: uri
                  description: >-
                    URL that Bolna POSTs the batch payload to when the batch
                    finishes processing, and again when all of its executions
                    reach a terminal state. Use it to receive the batch's
                    executions without polling. Must be a valid URL; an invalid
                    value is ignored and no webhook is sent.
                  example: https://your-server.com/batch-webhook
                version_split:
                  type: string
                  description: >-
                    JSON string that splits the batch's contacts across 2 to 4
                    [versions of the
                    agent](/api-reference/agent/v2/versions/overview) for an A/B
                    test. Each arm needs a different `agent_version_id` that
                    belongs to this agent and isn't deleted, and a whole-number
                    `weight` from 1 to 99. The weights must add up to 100. Each
                    contact is assigned a version when the batch is created, and
                    its retries keep that version. Calls outside the batch keep
                    using the live version. Every version must use the live
                    version's telephony provider. Not supported on batches with
                    a workflow. Example -
                    `{"arms":[{"agent_version_id":"0c6a5e0e-7b8f-4d1a-9f2e-3a4b5c6d7e8f","weight":50},{"agent_version_id":"9e8d7c6b-5a4f-4e3d-8c2b-1a0f9e8d7c6b","weight":50}]}`
                  example: >-
                    {"arms":[{"agent_version_id":"0c6a5e0e-7b8f-4d1a-9f2e-3a4b5c6d7e8f","weight":50},{"agent_version_id":"9e8d7c6b-5a4f-4e3d-8c2b-1a0f9e8d7c6b","weight":50}]}
              required:
                - agent_id
                - file
      responses:
        '201':
          description: batch created response
          content:
            application/json:
              schema:
                type: object
                properties:
                  batch_id:
                    type: string
                    description: The ID of the batch
                    format: ^[0-9a-fA-F]{32}$
                    example: 3c90c3cc0d444b5088888dd25736052a
                  state:
                    type: string
                    description: Status of the request
                    enum:
                      - created
                required:
                  - batch_id
                  - state
        '400':
          description: unexpected error
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
components:
  schemas:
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
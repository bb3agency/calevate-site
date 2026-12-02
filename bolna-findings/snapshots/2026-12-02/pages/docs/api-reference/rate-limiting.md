> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Rate limiting for Bolna APIs

> Rate limits for Bolna API endpoints, applied per organization or per user, including endpoint-specific limits such as 500 requests a minute.

All Bolna API endpoints are subject to rate limiting to ensure fair usage and maintain platform stability. Rate limits are applied per **organization** (if the user belongs to one) or per **user** otherwise.

## Rate limits

### Endpoint-specific limits

The following endpoints have specific rate limits:

| Endpoint | Rate Limit |
| - | - |
| [/v2/agent/{agent_id}/executions](https://www.bolna.ai/docs/api-reference/executions/get_executions.md) | 500 requests/minute |
| [/v2/agent/{agent_id}](https://www.bolna.ai/docs/api-reference/agent/v2/get.md) | 500 requests/minute |
| [/call](https://www.bolna.ai/docs/api-reference/calls/make.md) | 500 requests/minute |

### Default limit

All other API endpoints are subject to a default rate limit of **1000 requests per minute**.

## How rate limits are applied

* If your account is part of an **organization**, the rate limit is shared across all users within that organization.
* If your account is **not** part of an organization, the rate limit applies to your individual user account.

## Exceeding the rate limit

If you exceed the rate limit for an endpoint, the API will return an **HTTP 429 (Too Many Requests)** response. When this happens:

* Wait before retrying the request.
* Implement exponential backoff in your application to gracefully handle rate limit responses.

## Best practices

* **Cache responses** where possible to reduce the number of API calls.
* **Use webhooks** instead of polling for call status updates to minimize requests to execution endpoints.
* **Spread requests** evenly over time rather than sending them in bursts.
* **Monitor your usage** and implement client-side rate limiting to stay within the allowed limits.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
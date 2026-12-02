> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Using Bolna AI with n8n

> Learn how to integrate Bolna Voice AI with n8n to create custom workflows, enabling seamless automation between Bolna and other applications.

Integrating Bolna Voice AI with [n8n](https://n8n.io/) allows you to trigger powerful, custom workflows from your voice agent's activities. With this integration, a completed Bolna call can initiate actions in hundreds of apps connected through n8n, making your processes more efficient and reducing manual work. It helps streamline post-call workflows and improve productivity by automating repetitive tasks like sending emails or updating a CRM.

## Two ways to integrate

> [card] [Bolna community node](https://www.bolna.ai/docs/tutorials/n8n/community-node.md)
>
> Install the official `n8n-nodes-bolna` package to make calls, run batches and workflows, manage agents, and trigger on call events — all as native n8n nodes.

> [card] [Webhooks](https://www.bolna.ai/docs/tutorials/n8n/send-email-after-bolna-call.md)
>
> Point your agent's `webhook_url` at an n8n Webhook node to receive call data with no extra installation.

## Bolna AI triggers on n8n

The quickest way to integrate Bolna with n8n is by using a webhook. Bolna sends data to an n8n webhook URL when an event occurs, which then triggers your workflow. For a more integrated setup — with typed fields for making calls, running batches/workflows, managing agents, and a dedicated trigger node — install the [Bolna community node](https://www.bolna.ai/docs/tutorials/n8n/community-node.md) instead.

***

> [!TIP]
>
> You can get help from the n8n community at [https://community.n8n.io/](https://community.n8n.io/).


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
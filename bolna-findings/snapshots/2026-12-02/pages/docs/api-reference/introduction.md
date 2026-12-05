> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Bolna API documentation

> Use and leverage Bolna Voice AI using APIs through HTTP requests from any language in your applications and workflows.

## What is the Bolna API?

The Bolna API enables you to programmatically create, configure, and manage Voice AI agents from your own applications. Whether you are building complex workflows, automating customer support, or integrating voice capabilities into your existing products, our REST API provides everything you need.

The API uses predictable, resource-oriented URLs, accepts JSON-encoded request bodies, returns JSON-encoded responses, and uses standard HTTP response codes and authentication.

> [!WARNING]
>
> You must have an active Bolna account to generate and use API keys. If you don't have one, [sign up here](https://platform.bolna.ai).

***

## Authentication

All Bolna API endpoints require authentication using an API key. You must include this key in the `Authorization` header of all your HTTP requests using the `Bearer` scheme.

### How to generate an API key

**1. Navigate to API Keys**

Log in to the [Bolna Dashboard](https://platform.bolna.ai). In the left sidebar, expand the **Developers** group and select **API Keys**.

![Bolna dashboard sidebar showing the Developers group with the API Keys item](https://mintcdn.com/bolna-54a2d4fe/vO9SaOM8uLqcCkOh/images/api_introduction_1.1.png?fit=max\&auto=format\&n=vO9SaOM8uLqcCkOh\&q=85\&s=a2f79446775064b9ad4899455cef1eee)

Open Developers → API Keys in the Bolna Dashboard

**2. Create a new API Key**

Click the **Create a new API Key** button to generate your unique authentication credentials.

![Developers page with the Create a new API Key button above a table of existing keys listing Key Identifier, masked API Key, Created By, Last Accessed, Created At and a delete icon](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/api_introduction_2.1.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=183c060407452a3947ec0fc4adce7471)

Click 'Create a new API Key' to generate your credentials

**3. Save your API Key securely**

Your newly generated API key will be displayed in a pop-up modal. **Copy this key and save it securely.**

![Your API Key modal with the generated key in a read-only field, a copy button, the auto-generated Key Name and an I have copied and saved the API Key button](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/api_introduction_3.1.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=5e2722014c0d21d0462c36613701d334)

Copy and save your API Key - it won't be shown again

> [!WARNING]
>
> **For your security, the API key will only be shown once.** If you lose your API key, you will need to delete it and generate a new one.

> [!TIP]
>
> API keys generated for a **Subaccount** will start with `sa-`.

***


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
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

# Pipecat Cloud Regions

> Deploy Pipecat Cloud agents to geographic regions for lower latency and data residency: available regions and configuration.

Pipecat Cloud supports deploying agents to geographic regions, allowing you to reduce latency for your users and meet data residency requirements. Regions come in two kinds:

* **Daily-hosted regions**, listed below, run on Daily's infrastructure and are available to every organization.
* **Self-hosted regions** run in a Kubernetes cluster you operate and appear in your organization's region list once registered. They are available with [Pipecat Enterprise](https://docs.pipecat.ai/pipecat-cloud/enterprise/overview.md).

Everything on this page applies to both kinds unless noted.

## Available Regions

You can view all available regions using the CLI:

```bash theme={null}
pipecat cloud regions list
```

Or via the [REST API](https://docs.pipecat.ai/api-reference/pipecat-cloud/rest-reference/endpoint/regions-list.md).

Daily-hosted regions include:

* **us-west**: US West (Oregon)
* **us-east**: US East (Virginia)
* **eu-central**: Europe (Frankfurt)
* **ap-south**: Asia Pacific (Mumbai)
* **uk-south**: UK South (London)

The listing also shows each region's supported CPU architectures and its default. Daily-hosted regions are `arm64`; a self-hosted region declares what its nodes provide. See [architecture](https://docs.pipecat.ai/pipecat-cloud/enterprise/sizing.md#architecture) for how deploys target one.

## Regional Requirements

When deploying agents and managing secrets, keep these requirements in mind:

* **Agent names are globally unique**: Each agent must have a unique name across all regions
* **Secret sets are region-specific (with globally unique names)**: Create a separate secret set in each region where you deploy agents. In a self-hosted region, secrets are [referenced from your cluster](https://docs.pipecat.ai/pipecat-cloud/enterprise/secrets.md) rather than created.
* **Image pull secrets are region-specific**: Create separate image pull secrets in each region if using private registries
* **Secrets must match agent regions**: An agent can only use secrets and image pull secrets from the same region

## Regional WebSocket Endpoints

When connecting to Pipecat Cloud via WebSocket for telephony services, you can specify a region to reduce latency and ensure your traffic stays within a geographic area.

### Default Endpoint

By default, WebSocket connections use the us-west:

```
wss://api.pipecat.daily.co/ws/{service}
```

Where `{service}` is one of:

* `twilio` - For Twilio WebSocket connections
* `telnyx` - For Telnyx WebSocket connections
* `plivo` - For Plivo WebSocket connections
* `exotel` - For Exotel WebSocket connections

### Regional Endpoints

To connect to a specific region, use the regional endpoint format:

```
wss://{region}.api.pipecat.daily.co/ws/{service}
```

**Example:**

Connect to Twilio in Europe:

```
wss://eu-central.api.pipecat.daily.co/ws/twilio
```

> [!NOTE]
>
> Regional WebSocket endpoints route to agents deployed in that region. Make
> sure your agent is deployed in the same region as the WebSocket endpoint
> you're connecting to.

## Setting a Default Region

You can specify a default region for your organization via the [REST API](https://docs.pipecat.ai/api-reference/pipecat-cloud/rest-reference/endpoint/properties-update.md) or the [CLI](https://docs.pipecat.ai/api-reference/cli/cloud/organizations.md#default-region). If you don't specify a region, resources are created in your organization's default region.

## Deploying an Agent to a Region

This walkthrough will guide you through deploying an agent to a specific region.

### Step 1: Create a Secret Set

Create a secret set in your target region with the environment variables your agent needs.

```bash theme={null}
pipecat cloud secrets set my-agent-secrets \
  OPENAI_API_KEY=sk-xxx \
  DEEPGRAM_API_KEY=xxx \
  --region us-east
```

> [!TIP]
>
> Learn more about managing secrets in the
> [Secrets](https://docs.pipecat.ai/pipecat-cloud/fundamentals/secrets.md) guide.

### Step 2: Create a Deployment Configuration

Create a `pcc-deploy.toml` file in your project directory:

```toml theme={null}
agent_name = "my-agent"
region = "us-east"
secret_set = "my-agent-secrets"
agent_profile = "agent-1x"

[scaling]
min_agents = 1
max_agents = 10
```

> [!TIP]
>
> See the [deploy command
> reference](https://docs.pipecat.ai/api-reference/cli/cloud/deploy.md#configuration-file-pcc-deploy-toml)
> for all available configuration options.

### Step 3: Deploy Your Agent

Deploy your agent using the configuration file:

```bash theme={null}
pipecat cloud deploy
```

The CLI will read your `pcc-deploy.toml` file and deploy the agent to the specified region. Once the deployment is ready, you can start sessions with your agent.

## Deploying to Multiple Regions

To serve users globally, repeat the steps above for each target region. Use region-specific naming for agents, secrets, and image pull secrets (e.g., `my-agent-us-east`, `my-agent-secrets-us-east`).

Your application determines which regional agent to connect users to based on their location, preferences, or latency requirements.

## Learn More

* [Deployments](https://docs.pipecat.ai/pipecat-cloud/fundamentals/deploy.md) - Comprehensive deployment guide
* [Secrets](https://docs.pipecat.ai/pipecat-cloud/fundamentals/secrets.md) - Managing secrets and credentials
* [Pipecat Enterprise](https://docs.pipecat.ai/pipecat-cloud/enterprise/overview.md) - Run a region in your own cluster


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
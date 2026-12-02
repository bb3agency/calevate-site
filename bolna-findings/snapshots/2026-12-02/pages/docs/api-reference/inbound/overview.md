> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Inbound Bolna voice AI agent APIs overview

> Discover how to set up Bolna Voice AI agents to answer inbound calls, enabling responsive communication channels.

## Endpoints

```
POST /inbound/setup
POST /inbound/unlink
```

> [!NOTE]
>
> WhatsApp Business Calling (Beta): these endpoints also link and unlink agents on connected WhatsApp Business numbers. For a WhatsApp number, `POST /inbound/setup` accepts any of your agents, does not unlink the agent's other phone numbers or change its telephony provider, and `allow_multiple` and `ivr_config` do not apply. See [WhatsApp Business Calling](https://www.bolna.ai/docs/whatsapp.md).


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
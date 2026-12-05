> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Setup

> How to connect your Bolna API key via an environment variable or .env file so your AI assistant can authenticate and call the Bolna API directly.

Get your API key from the [Bolna Dashboard → Developers → API Keys](https://platform.bolna.ai/developers) and export it:

```bash theme={"system"}
export BOLNA_API_KEY="your-api-key"
```

You can also add it to a `.env` file in your project:

```bash theme={"system"}
BOLNA_API_KEY=your-api-key
```

> [!WARNING]
>
> Make sure `.env` is listed in your `.gitignore` to avoid committing secrets.

That's it — your AI assistant now has everything it needs to create agents, place calls, and manage your Bolna account. Try one of the [example prompts](https://www.bolna.ai/docs/build-with-ai/example-prompts.md) to see it in action.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
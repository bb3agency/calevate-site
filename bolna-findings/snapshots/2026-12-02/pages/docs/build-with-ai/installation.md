> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Install Bolna Skills for AI coding assistants

> Install all 21 Bolna Skills with one npx command, target a specific assistant like Claude Code or Cursor, or install just a single skill by name.

Install Bolna Skills in your project with a single command:

```bash theme={"system"}
npx skills add bolna-ai/skills
```

This detects any Agent Skills-compatible assistants configured in your project and installs all 21 skills for each of them.

## Install for a specific assistant

> [tab] Claude Code
>
> ```bash theme={"system"}
> npx skills add bolna-ai/skills -a claude-code
> ```

> [tab] Cursor
>
> ```bash theme={"system"}
> npx skills add bolna-ai/skills -a cursor
> ```

> [tab] Codex
>
> ```bash theme={"system"}
> npx skills add bolna-ai/skills -a codex
> ```

See [Supported AI Assistants](https://www.bolna.ai/docs/build-with-ai/supported-assistants.md) for the full list of compatible tools beyond these three.

## Install a single skill

If you only need one capability, install it by name instead of the full set:

```bash theme={"system"}
npx skills add bolna-ai/skills --skill create-agent
```

Browse every skill name in the [Skills Reference](https://www.bolna.ai/docs/skills-reference.md).

## Next step

Once installed, connect your API key in [Setup](https://www.bolna.ai/docs/build-with-ai/setup.md) so your assistant can actually call the Bolna API.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
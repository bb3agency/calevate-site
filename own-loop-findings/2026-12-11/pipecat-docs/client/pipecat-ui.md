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

# Pipecat UI

> Customizable React components for voice AI interfaces, installed as source through the Pipecat UI shadcn registry.

[Pipecat UI](https://ui.pipecat.ai/) is a shadcn registry of React components for building voice AI interfaces with Pipecat. Components install as source into your project so you can edit them and style them with your own theme.

> [!NOTE]
>
> Pipecat UI replaces Voice UI Kit. Use the shadcn registry for new projects;
> the previous `@pipecat-ai/voice-ui-kit` npm package uses a different API.

## Features

* Microphone, camera, screenshare, and connection controls
* Live transcripts and audio visualizers
* Connected components built on the Pipecat React SDK, with props-driven `*View` variants
* Source files you can customize directly

## Getting Started

Start with Node.js 22+, React 19, Tailwind CSS 4, and a shadcn/ui project using the `base-nova` style. See the [Pipecat UI documentation](https://ui.pipecat.ai/) for setup details.

Add the Pipecat registry:

```bash npm theme={null}
npx shadcn@latest registry add @pipecat
```

```bash pnpm theme={null}
pnpm dlx shadcn@latest registry add @pipecat
```

```bash Yarn (modern) theme={null}
yarn dlx shadcn@latest registry add @pipecat
```

```bash Bun theme={null}
bunx --bun shadcn@latest registry add @pipecat
```

Then add components:

```bash npm theme={null}
npx shadcn@latest add @pipecat/user-audio-control @pipecat/conversation
```

```bash pnpm theme={null}
pnpm dlx shadcn@latest add @pipecat/user-audio-control @pipecat/conversation
```

```bash Yarn (modern) theme={null}
yarn dlx shadcn@latest add @pipecat/user-audio-control @pipecat/conversation
```

```bash Bun theme={null}
bunx --bun shadcn@latest add @pipecat/user-audio-control @pipecat/conversation
```

Connected components need a [`PipecatClientProvider`](https://docs.pipecat.ai/api-reference/client/react/components). Install your chosen transport separately.

## Resources

> [card] [GitHub Repository](https://github.com/pipecat-ai/pipecat-ui)
>
> Source code, documentation, and examples.

> [card] [Documentation](https://ui.pipecat.ai/)
>
> Setup, component previews, and examples.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
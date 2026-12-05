> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Log in with the Bolna CLI

> Reference for bolna login: authenticates interactively or via --api-key for CI, storing the key in your OS's native credential store per profile.

Authenticate and store your API key in your OS's native credential store. See [Authentication](https://www.bolna.ai/docs/cli/authentication.md) for how storage and profiles work.

## Syntax

```bash theme={"system"}
bolna login [flags]
```

On a real terminal, this opens an interactive form with a masked input for your API key. The key is validated live before anything is saved.

## Flags

| Flag | Description | Default |
| - | - | - |
| `-h, --help` | Show help for the command | – |
| `--api-key string` | Pass the key directly, skipping the interactive prompt | – |

Plus the [global flags](https://www.bolna.ai/docs/cli/global-flags.md) — `--profile` in particular.

## Example

```bash theme={"system"}
bolna login
```

```
? Bolna API key: ****************************************
✓ Verified — logged in as ops@acme.com
```

```bash theme={"system"}
# Non-interactive, for CI
bolna login --api-key "$BOLNA_API_KEY"

# Log in to a second, named profile
bolna login --profile client-acme
```

> [!TIP]
>
> You rarely need to run this at all — any command that needs auth and finds none offers to log you in inline. See [Never a Dead End](https://www.bolna.ai/docs/cli/authentication.md#never-a-dead-end).


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
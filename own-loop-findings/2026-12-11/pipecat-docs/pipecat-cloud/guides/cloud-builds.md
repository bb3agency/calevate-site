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

# Pipecat Cloud Builds

> Build and deploy agents on Pipecat Cloud without managing your own container registry, using the hosted build service.

Pipecat Cloud Build lets you deploy agents directly from your source code. Instead of building Docker images locally and pushing them to a registry, just run `pipecat cloud deploy` and the CLI handles everything.

> [!TIP]
>
> The same build service backs the [GitHub
> integration](https://docs.pipecat.ai/pipecat-cloud/guides/deploy-from-github.md), which builds and
> deploys your agent on every push to a connected branch.

## Prerequisites

* A [Pipecat Cloud account](https://docs.pipecat.ai/pipecat-cloud/fundamentals/accounts-and-organizations.md) with an active organization
* The [Pipecat CLI](https://docs.pipecat.ai/api-reference/cli/overview.md) installed and authenticated (`pipecat cloud auth login`)
* A Python project using uv, pip, or poetry

## Quick start

1. Create a `pcc-deploy.toml` in your project root:

```toml theme={null}
agent_name = "my-agent"
secret_set = "my-secrets"
```

2. Deploy your agent:

```shell theme={null}
pipecat cloud deploy
```

The CLI will:

* Create a build context from your project files
* Upload and build your agent image in the cloud
* Deploy the resulting image

## Dockerfile requirement

Your project must include a `Dockerfile`. If you don't have one, use `pipecat init` to scaffold a new project with a Dockerfile included.

## How it works

When you deploy without specifying an image, the CLI runs the following flow:

1. **Dockerfile check** — Verifies a `Dockerfile` exists in your build context directory.
2. **Build context** — Creates a deterministic tarball of your project files, excluding common non-essential files (`.git`, `.env`, `__pycache__`, `.venv`, etc.). If a `.dockerignore` file exists, it is used for exclusions instead.
3. **Cache check** — Computes a content hash of your build context and checks if an identical build already exists. If so, the existing build is reused instantly.
4. **Upload & build** — Uploads the context to cloud storage and triggers a build.
5. **Deploy** — Once the build succeeds, deploys using the resulting image.

## Build caching

Cloud builds use deterministic content hashing to enable caching. When you deploy, the CLI:

1. Collects all files in your build context (respecting exclusions)
2. Creates a tarball with deterministic ordering and metadata
3. Computes a hash of the tarball contents

If a successful build with the same hash already exists, the CLI skips the upload and build entirely and reuses the cached build. This means repeated deployments of unchanged code are nearly instant.

### Exclusion patterns

The following patterns are excluded from the build context by default:

* Version control: `.git`, `.gitignore`, `.gitattributes`
* CI/CD: `.github`
* Python: `__pycache__`, `*.pyc`, `*.pyo`, `*.pyd`, `*.so`, `.Python`
* Virtual environments: `.venv`, `venv`, `ENV`, `env`
* Environment and secrets: `.env`, `.env.*`, `*.pem`, `*.key`
* Testing: `.pytest_cache`, `.coverage`, `htmlcov`, `.tox`, `.nox`
* Type checking / linting: `.mypy_cache`, `.ruff_cache`
* IDE: `.vscode`, `.idea`, `*.swp`, `*.swo`
* AI tools: `.claude`, `.codex`, `.cursor`
* OS: `.DS_Store`, `Thumbs.db`
* Build artifacts: `node_modules`, `dist`, `build`, `*.egg-info`, `*.egg`, `.eggs`
* Jupyter: `.ipynb_checkpoints`
* Caches: `.cache`
* Pipecat config: `pcc-deploy.toml`
* Misc: `*.log`

> [!NOTE]
>
> `.github` and `pcc-deploy.toml` are the two that surprise people. If your
> `Dockerfile` copies either into the image, it won't be there.

You can add custom exclusion patterns in your `pcc-deploy.toml`:

```toml theme={null}
[build.exclude]
patterns = ["*.md", "tests/", "docs/", "data/"]
```

## CI/CD usage

Use the `--yes` flag to skip all confirmation prompts, making cloud builds suitable for automated pipelines:

```shell theme={null}
pipecat cloud deploy --yes
```

In CI/CD mode, the CLI will:

* Automatically trigger a cloud build if no image is specified
* Fail with an error if no Dockerfile is found in the build context

Without `--yes`, the deploy prompts for confirmation, finds no terminal, and
exits 2 before doing anything. See [Output modes and exit
codes](https://docs.pipecat.ai/api-reference/cli/cloud/output.md) for the full contract, including how to
get machine-readable output with `--output json`.

### GitHub Actions example

```yaml theme={null}
- name: Deploy to Pipecat Cloud
  run: pipecat cloud deploy --yes
  env:
    PIPECAT_TOKEN: ${{ secrets.PIPECAT_TOKEN }}
```

The CLI reads settings from `PIPECAT_`-prefixed variables, so the token has to be `PIPECAT_TOKEN`. See [Personal access tokens](https://docs.pipecat.ai/pipecat-cloud/guides/personal-access-tokens.md) for minting one.

> [!NOTE]
>
> For more comprehensive CI/CD setup including image tagging and monorepo
> support, see the [CI with GitHub
> Actions](https://docs.pipecat.ai/pipecat-cloud/guides/ci-with-github-actions.md) guide.

## Build management

Monitor and manage your builds using the [`pipecat cloud build`](https://docs.pipecat.ai/api-reference/cli/cloud/build) commands:

```shell theme={null}
# List recent builds
pipecat cloud build list

# Check build status
pipecat cloud build status <build-id>

# View build logs
pipecat cloud build logs <build-id>
```

### Redeploying a previous build

If you need to redeploy a previously built image, use `--build-id` to skip the build step:

```shell theme={null}
pipecat cloud deploy --build-id <build-id>
```

You can also set this in `pcc-deploy.toml`:

```toml theme={null}
agent_name = "my-agent"
build_id = "abc12345-6789-0abc-def0-123456789abc"
```

## Configuration reference

All cloud build settings in `pcc-deploy.toml`:

```toml theme={null}
agent_name = "my-agent"
secret_set = "my-secrets"

[build]
context_dir = "."           # Build context directory (default: ".")
dockerfile = "Dockerfile"   # Dockerfile path (default: "Dockerfile")

[build.exclude]
patterns = ["*.md", "tests/"]  # Additional exclusion patterns
```

See the [deploy command reference](https://docs.pipecat.ai/api-reference/cli/cloud/deploy.md#configuration-file-pcc-deploy-toml) for the full list of configuration options.

## Next steps

> [card] [Agent Images](https://docs.pipecat.ai/pipecat-cloud/fundamentals/agent-images.md)
>
> Learn about base images, project structure, and custom Dockerfiles.

> [card] [CI with GitHub Actions](https://docs.pipecat.ai/pipecat-cloud/guides/ci-with-github-actions.md)
>
> Set up automated deployments with GitHub Actions.

> [card] [Container Registries](https://docs.pipecat.ai/pipecat-cloud/guides/container-registries/overview.md)
>
> Use your own container registry for advanced image management.

> [card] [Build CLI Reference](https://docs.pipecat.ai/api-reference/cli/cloud/build.md)
>
> Full reference for build management commands.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Versioning and support policy

> Understand the Bolna CLI beta status, the semantic versioning policy planned for 1.0, and which platforms are supported.

> [!WARNING]
>
> `bolna-cli` is currently in **beta** (pre-1.0). Commands, flags, and output shapes may still change between releases — pin a version in CI if you depend on exact behavior.

## Versioning policy

Once `bolna-cli` reaches 1.0, releases will follow **[Semantic Versioning (SemVer)](https://semver.org/)**: `MAJOR.MINOR.PATCH`.

**Major.** Breaking changes that are backward incompatible (renaming commands, changing flag names, changing output shapes).

**Minor.** New features that are backward compatible (new commands, new optional flags).

**Patch.** Backward-compatible bug fixes.

During beta (`0.x.y`), any release may include breaking changes — check the [Changelog](https://www.bolna.ai/docs/cli/changelog.md) before upgrading in CI.

## Platform support

The CLI is a single static Go binary, buildable for macOS, Linux, and Windows on both `arm64` and `x86_64`.

## Best practices

* **Check the version after upgrading** – Run `bolna version` to confirm what's installed.
* **Review the changelog before upgrading** – Skim the [Changelog](https://www.bolna.ai/docs/cli/changelog.md) for behavior changes, especially during beta.
* **Pin the version in CI** – Since `go install ...@latest` always resolves to the newest commit, pin an explicit tag or commit in CI pipelines to avoid unexpected differences across environments.

## Open source

`bolna-cli` is open source, hosted on [GitHub](https://github.com/bolna-ai/cli). We welcome contributions — fork the repo, open a Pull Request, and we'll review it. See [Installation](https://www.bolna.ai/docs/cli/installation.md#community-contribution).


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.
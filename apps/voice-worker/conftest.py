"""Keeps this directory out of a test run from the repository root, whose environment has no
Pipecat (`pyproject.toml` here says why). Its own run is `uv run pytest` from this directory."""

from importlib.util import find_spec

# Named `voice_worker_tests` because `tests` is the repository's own package.
if find_spec("pipecat") is None:
    collect_ignore_glob = ["*"]

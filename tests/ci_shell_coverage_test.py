"""CI's `deploy-artefacts` job parses and shellchecks EVERY tracked shell script.

Both steps selected their files with `git ls-files '*.sh'`, and the two scripts that run as
root (`infra/privileged/sbin/calevate-nginx-apply`, `calevate-predeploy-backup`) carry no
extension, because the sudoers policy grants their installed paths by name. So the scripts
with the most privilege on the host were the only ones neither gate ever saw. This test
reads each step's selection out of the workflow, runs it, and compares the result with
every tracked file whose first line is a shell shebang.
"""

from __future__ import annotations

import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
CI = REPO_ROOT / ".github" / "workflows" / "ci.yml"

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")

_SHEBANG = re.compile(rb"^#!\s*\S*(?:/|\benv\s+)(?:ba)?sh\b")
_SELECTION = re.compile(r"git ls-files ((?:'[^']*'\s*)+)")


def _tracked() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=REPO_ROOT, capture_output=True, check=True
    ).stdout
    return [name for name in out.decode().split("\0") if name]


def _shell_scripts() -> set[str]:
    found = set()
    for name in _tracked():
        path = REPO_ROOT / name
        if not path.is_file() or path.is_symlink():
            continue
        with path.open("rb") as handle:
            if _SHEBANG.match(handle.readline()):
                found.add(name)
    return found


def _step_run(name: str) -> str:
    workflow = yaml.safe_load(CI.read_text(encoding="utf-8"))
    for step in workflow["jobs"]["deploy-artefacts"]["steps"]:
        if step.get("name") == name:
            return str(step["run"])
    raise AssertionError(f"the deploy-artefacts step {name!r} is gone from ci.yml")


def _selected_by(run: str) -> set[str]:
    match = _SELECTION.search(run)
    assert match, f"no `git ls-files '<pathspec>'` selection in: {run!r}"
    pathspecs = shlex.split(match.group(1))
    out = subprocess.run(
        ["git", "ls-files", "-z", *pathspecs], cwd=REPO_ROOT, capture_output=True, check=True
    ).stdout
    return {name for name in out.decode().split("\0") if name}


def test_the_privileged_scripts_are_shell_scripts_this_test_can_see() -> None:
    """Without this the comparison below could pass by finding nothing."""
    scripts = _shell_scripts()
    assert "infra/privileged/sbin/calevate-nginx-apply" in scripts
    assert "infra/privileged/sbin/calevate-predeploy-backup" in scripts
    assert "scripts/vps-deploy.sh" in scripts


@pytest.mark.parametrize("step", ["Every shell script parses", "shellcheck"])
def test_every_tracked_shell_script_is_checked(step: str) -> None:
    missed = _shell_scripts() - _selected_by(_step_run(step))
    assert not missed, f"CI step {step!r} never checks: {sorted(missed)}"

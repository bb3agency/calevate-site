"""A deploy refuses an nginx domain the site on the host is not built for."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

SOURCE = (Path(__file__).resolve().parents[1] / "scripts" / "vps-deploy.sh").read_text("utf-8")


def _checked(root: Path, domain: str, env: str | None) -> subprocess.CompletedProcess[str]:
    found = re.search(r"^assert_site_domain\(\) \{.*?^\}", SOURCE, re.S | re.M)
    assert found is not None
    if env is not None:
        (root / "apps" / "web").mkdir(parents=True)
        (root / "apps" / "web" / ".env.local").write_text(env, encoding="utf-8")
    script = f'die() {{ echo "$1" >&2; exit 1; }}\n{found.group(0)}\nassert_site_domain'
    return subprocess.run(
        ["bash", "-euo", "pipefail", "-c", script],
        env={"ROOT": str(root), "ROOT_DOMAIN": domain, "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("quote", ["", '"', "'"])
def test_another_domain_is_refused(tmp_path: Path, quote: str) -> None:
    env = f"NEXT_PUBLIC_API_BASE_URL={quote}https://api.whybvoice.com{quote}\n"
    refused = _checked(tmp_path, "calevate.tech", env)
    assert refused.returncode == 1
    assert "this site is built for whybvoice.com" in refused.stderr
    assert "`production` environment's variables" in refused.stderr


@pytest.mark.parametrize(
    "env",
    [
        "NEXT_PUBLIC_API_BASE_URL=https://api.whybvoice.com\n",
        "NEXT_PUBLIC_API_BASE_URL=http://localhost:8000\n",
        None,
    ],
)
def test_the_sites_own_domain_passes(tmp_path: Path, env: str | None) -> None:
    passed = _checked(tmp_path, "whybvoice.com", env)
    assert passed.returncode == 0, passed.stderr


def test_the_check_runs_before_anything_is_deployed() -> None:
    preflight = SOURCE[SOURCE.index("if in_plan nginx; then") :]
    assert "assert_site_domain" in preflight[: preflight.index("THE VERSION")]

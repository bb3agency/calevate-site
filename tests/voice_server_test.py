"""The call loop's own server (D-1140): what a deploy does there, its nginx, and its set-up's parts.

The set-up itself is proved on a machine it may change (`runbooks/voice-worker.md`, "Proving the
set-up"): it installs programs, accounts and a firewall, which no test here can."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from tests.deploy_swap_gates_test import _GIT_STUB, _functions, _run

ROOT = Path(__file__).resolve().parents[1]
SETUP = ROOT / "scripts" / "deploy" / "voice-server-setup.sh"
REPORT = ROOT / "scripts" / "deploy" / "voice-server-report.sh"
DEPLOY = (ROOT / "scripts" / "vps-deploy.sh").read_text(encoding="utf-8")
NGINX = ROOT / "infra" / "nginx"

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")


def _plan(changed: str, *, mode: str = "changed", selected: str = "", here: str = "true") -> str:
    result = _run(
        _functions(
            "in_plan",
            "components_for_paths",
            "on_this_host",
            "last_deployed_sha",
            "components_since_last_deploy",
            "note_loop_elsewhere",
            "resolve_plan",
        )
        + _GIT_STUB
        + f"""
git() {{ case "$*" in *cat-file*) return 0 ;; *diff*) printf '{changed}\\n' ;; esac }}
voice_only() {{ true; }}
voice_worker_here() {{ {here}; }}
DRY_RUN=1
MODE={mode}
SELECTED=({selected})
PLAN=()
resolve_plan >/dev/null
echo "PLAN ${{PLAN[*]}}"
"""
    )
    return result.stdout.strip() if result.returncode == 0 else result.stderr


@pytest.mark.parametrize(
    ("changed", "plan"),
    [
        ("apps/voice-worker/serve.py", "PLAN voice-worker"),
        ("packages/shared/src/whyb_shared/engine.py", "PLAN voice-worker"),
        ("infra/nginx/voice.conf.template", "PLAN nginx"),
        # The application's release is nothing to this server.
        ("apps/api/crm/service.py\\nalembic/versions/x.py\\napps/web/a.tsx", ""),
    ],
)
def test_a_push_reaches_the_loops_server_only_when_the_loop_changed(
    changed: str, plan: str
) -> None:
    assert _plan(changed) == plan


def test_everything_there_is_the_loop_and_its_site() -> None:
    assert _plan("x", mode="all") == "PLAN voice-worker nginx"


def test_the_application_is_never_deployed_there_and_a_loop_without_settings_is_said() -> None:
    assert "api does not run on this server" in _plan("x", mode="explicit", selected="api")
    # Left to go on, it would record a commit as running with no loop at all.
    assert "settings are not here yet" in _plan("x", here="false")


def test_its_deploy_needs_no_secret_of_the_application() -> None:
    body = _functions("preflight")
    assert "if ! voice_only; then preflight_app_env; fi" in body
    for secret in ("PLATFORM_KEK", "AWS_SECRET_ACCESS_KEY", "$ROOT/.env "):
        assert secret not in body
        assert secret in _functions("preflight_app_env") or secret == "$ROOT/.env "


def test_one_name_for_the_role_and_the_runner_in_every_file() -> None:
    workflow = yaml.safe_load((ROOT / ".github/workflows/deploy-voice.yml").read_text("utf-8"))
    job = workflow["jobs"]["deploy"]
    assert job["runs-on"] == ["self-hosted", "whyb-voice"]
    assert "/etc/whyb/server-role" in job["steps"][0]["run"]
    assert "SERVER_ROLE_FILE:-/etc/whyb/server-role" in DEPLOY
    assert "ROLE=/etc/whyb/server-role" in SETUP.read_text(encoding="utf-8")


# --- nginx ---------------------------------------------------------------------------------------


def _names(text: str, kind: str) -> set[str]:
    live = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    if kind == "read":
        return set(re.findall(r"\$((?:whyb_\w+|connection_upgrade))\b", live))
    return set(re.findall(r"^(?:map|geo)\s.*\$(\w+)\s*\{", live, re.M)) | set(
        re.findall(r"\?<(\w+)>", live)
    )


def test_the_loops_site_finds_every_value_it_reads_without_the_applications() -> None:
    files = [
        *(NGINX / name for name in ("voice.conf.template", "000-default.conf.template")),
        *(NGINX / "snippets").glob("*.conf"),
        NGINX / "00-log-format.conf.template",
        NGINX / "rate-zones.conf.template",
        NGINX / "origin-trust.conf.template",
        NGINX / "voice-server.conf.template",
    ]
    texts = [path.read_text(encoding="utf-8") for path in files]
    read = set().union(*(_names(text, "read") for text in texts))
    assert read <= set().union(*(_names(text, "set") for text in texts))


def test_a_deploy_there_renders_the_maps_and_not_the_applications_site(tmp_path: Path) -> None:
    body = _functions("render_nginx")
    branch = body[body.index("if voice_only; then") : body.index("000-default.conf.template")]
    assert (
        branch.index("voice-server.conf.template")
        < branch.index("else")
        < branch.index("whyb.conf.template")
    )


# --- the set-up ----------------------------------------------------------------------------------


def test_the_firewall_lets_in_exactly_whom_the_origin_lock_trusts() -> None:
    source = SETUP.read_text(encoding="utf-8")
    start = source.index("cloudflare_ranges() {")
    function = source[start : source.index("\n}\n", start) + 3]
    said = _run(f"ROOT='{ROOT.as_posix()}'\n{function}cloudflare_ranges").stdout.split()
    trusted = (NGINX / "snippets/whyb-origin.conf").read_text(encoding="utf-8")
    assert set(said) == set(re.findall(r"^set_real_ip_from ([^;]+);", trusted, re.M))
    assert len(said) == len(set(said)) >= 15


@pytest.mark.parametrize("script", [SETUP, REPORT], ids=lambda p: p.name)
def test_it_parses_and_never_prints_the_secret_it_reads(script: Path) -> None:
    subprocess.run(["bash", "-n", str(script)], check=True)
    source = script.read_text(encoding="utf-8")
    # On a command line every account on the machine can read it.
    assert not re.search(r"-H ['\"]Authorization", source)


def test_updates_taken_by_themselves_never_restart_what_holds_the_calls() -> None:
    held = (ROOT / "infra/voice-server/needrestart.conf").read_text(encoding="utf-8")
    for service in ("docker", "containerd", "nginx"):
        assert f"qr(^{service})}} = 0;" in held


def _steal(tmp_path: Path, *readings: str) -> list[str]:
    source = REPORT.read_text(encoding="utf-8")
    start = source.index("steal_percent() {")
    function = source[start : source.index("\n}\n", start) + 3]
    asked = "\n".join(f"ticks() {{ echo '{reading}'; }}; steal_percent" for reading in readings)
    return _run(f"LAST='{tmp_path.as_posix()}/last'\n{function}{asked}").stdout.split()


def test_processor_time_taken_is_since_the_last_report_and_survives_a_restart(
    tmp_path: Path,
) -> None:
    # "all ticks, stolen ticks": 10% of the first thousand, half of the next, then a restart.
    assert _steal(tmp_path, "1000 100", "1200 200", "1200 200", "50 5") == ["10", "50", "0", "10"]

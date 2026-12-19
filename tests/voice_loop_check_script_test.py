"""`scripts/voice-loop-check.sh`: what the call loop still needs on a server, a line each (D-1098).

Driven with `curl`, `openssl`, `getent` and `docker` stubbed on `PATH`, so it needs no daemon, no
network and no certificate.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from tests.platform_support import requires_posix_shell

pytestmark = requires_posix_shell

REPO_ROOT = Path(__file__).resolve().parents[1]
TOKEN = "s" * 40
TAKING_CALLS = (
    '{"status": "ok", "calls": 3, "max_calls": 10, "full": false, "refused": 0, '
    '"reports_pending": 0, "api": "ok"}'
)
FINISHING = TAKING_CALLS.replace('"ok", "calls"', '"draining", "calls"')


@dataclass
class Server:
    root: Path
    bin: Path
    #: What each address answers: a body, or for our API its status.
    answers: dict[str, str] = field(default_factory=dict)
    in_dns: bool = True
    certificate: bool = True

    def settings(self, text: str, mode: int = 0o600) -> None:
        path = self.root / ".env.voice"
        path.write_text(text)
        path.chmod(mode)

    def _stub(self, name: str, body: str) -> None:
        path = self.bin / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def check(self) -> tuple[int, str]:
        cases = "\n".join(f"  *{url}*) echo '{said}';;" for url, said in self.answers.items())
        # What curl is told on standard input and on its command line, to look for the secret in.
        self._stub(
            "curl",
            f'echo "$*" >> {self.root}/curl-arguments\n'
            f'case "$*" in\n  *--config*) cat > {self.root}/curl-config;;\nesac\n'
            f'case "$*" in\n{cases}\n  *) exit 7;;\nesac',
        )
        self._stub("docker", "exit 0")
        self._stub("getent", "exit 0" if self.in_dns else "exit 2")
        does = "does" if self.certificate else "does NOT"
        self._stub(
            "openssl",
            'case "$1" in\n  s_client) echo "-----BEGIN CERTIFICATE-----";;\n'
            f'  *) cat >/dev/null; echo "Hostname $3 {does} match certificate";;\nesac',
        )
        done = subprocess.run(
            ["bash", str(self.root / "scripts" / "voice-loop-check.sh")],
            capture_output=True,
            text=True,
            env={
                "PATH": f"{self.bin}:{os.environ['PATH']}",
                "NGINX_CONF_DIR": str(self.root / "conf.d"),
            },
        )
        return done.returncode, done.stdout + done.stderr


@pytest.fixture
def ready(tmp_path: Path) -> Server:
    """A server with nothing missing. Each test takes one thing away."""
    root, stubs = tmp_path / "whyb", tmp_path / "bin"
    (root / "scripts").mkdir(parents=True)
    (root / "conf.d").mkdir()
    stubs.mkdir()
    shutil.copy(REPO_ROOT / "scripts" / "voice-loop-check.sh", root / "scripts")
    (root / "conf.d" / "whyb-voice.conf").touch()
    server = Server(root, stubs)
    server.settings(f"WORKER_API_BASE_URL=https://api.example.com\nWORKER_API_TOKEN={TOKEN}\n")
    server.answers = {
        "https://api.example.com/v1/worker/voice": "200",
        "127.0.0.1:8200/healthz": TAKING_CALLS,
        "https://voice.example.com/healthz": TAKING_CALLS,
        "https://voice.example.com/ws/plivo": "101",
    }
    return server


def test_a_ready_server_is_told_the_address_for_the_console(ready: Server) -> None:
    code, said = ready.check()
    assert code == 0, said
    assert "MISSING" not in said
    assert "voice-a takes calls: 3 on now, 10 at most" in said
    assert "wss://voice.example.com" in said.splitlines()[-1]


def test_the_secret_is_neither_printed_nor_on_a_command_line(ready: Server) -> None:
    _, said = ready.check()
    assert TOKEN not in said
    assert TOKEN not in (ready.root / "curl-arguments").read_text()
    assert TOKEN in (ready.root / "curl-config").read_text()


def test_without_its_settings_the_next_step_is_to_write_them(ready: Server) -> None:
    (ready.root / ".env.voice").unlink()
    code, said = ready.check()
    assert code == 1
    assert "MISSING  .env.voice is not in" in said
    assert said.splitlines()[-1].endswith('"Start it beside the application", step 2')


def test_a_loop_with_another_secret_still_says_it_takes_calls(ready: Server) -> None:
    ready.answers["127.0.0.1:8200/healthz"] = '{"status": "ok", "api": "refused"}'
    _, said = ready.check()
    assert "voice-a takes calls (it runs with another WORKER_API_TOKEN" in said


def test_settings_others_can_read_are_named(ready: Server) -> None:
    ready.settings((ready.root / ".env.voice").read_text(), mode=0o644)
    code, said = ready.check()
    assert code == 1
    assert "MISSING  .env.voice can be read by other accounts" in said


def test_a_short_secret_is_not_sent(ready: Server) -> None:
    ready.settings("WORKER_API_BASE_URL=https://api.example.com\nWORKER_API_TOKEN=short\n")
    code, said = ready.check()
    assert code == 1
    assert "missing or under 32 characters" in said
    assert "v1/worker/voice" not in (ready.root / "curl-arguments").read_text()


@pytest.mark.parametrize(
    ("answer", "line"),
    [
        ("401", "our API refuses WORKER_API_TOKEN"),
        ("404", "our API is older than this check"),
        ("502", "our API does not answer at https://api.example.com (502)"),
    ],
)
def test_what_our_api_says_to_the_secret(ready: Server, answer: str, line: str) -> None:
    ready.answers["https://api.example.com/v1/worker/voice"] = answer
    code, said = ready.check()
    assert code == 1
    assert f"MISSING  {line}" in said


def test_the_public_name_needs_dns_and_the_certificate(ready: Server) -> None:
    ready.in_dns = ready.certificate = False
    code, said = ready.check()
    assert code == 1
    assert "MISSING  voice.example.com is not in DNS" in said
    assert "MISSING  the certificate nginx serves does not hold voice.example.com" in said


def test_a_loop_that_is_not_running_names_the_deploy(ready: Server) -> None:
    del ready.answers["127.0.0.1:8200/healthz"]
    code, said = ready.check()
    assert code == 1
    assert "MISSING  the loop has not been started" in said
    assert said.splitlines()[-1].endswith("scripts/vps-deploy.sh --no-pull voice-worker")


def test_the_one_finishing_its_calls_is_not_a_fault(ready: Server) -> None:
    ready.answers["127.0.0.1:8201/healthz"] = FINISHING
    code, said = ready.check()
    assert code == 0, said
    assert "voice-b is finishing 3 calls" in said


def test_a_loop_the_outside_cannot_reach_is_missing(ready: Server) -> None:
    del ready.answers["https://voice.example.com/healthz"]
    code, said = ready.check()
    assert code == 1
    assert "MISSING  https://voice.example.com/healthz does not answer" in said


THROUGH_NGINX = "voice.example.com:443:127.0.0.1"


def _websocket(ready: Server, *, public: str, here: str) -> None:
    # The opening through nginx alone first: its arguments hold the public address too, and a
    # stubbed `case` pattern cannot hold a space.
    del ready.answers["https://voice.example.com/ws/plivo"]
    ready.answers = {
        THROUGH_NGINX: here,
        **ready.answers,
        "https://voice.example.com/ws/plivo": public,
    }


def test_a_websocket_cloudflare_refuses_names_cloudflare(ready: Server) -> None:
    _websocket(ready, public="403", here="101")
    code, said = ready.check()
    assert code == 1
    assert (
        "MISSING  wss://voice.example.com/ws/plivo does not open through Cloudflare (HTTP 403); "
        "nginx here is not what refuses it" in said
    )
    assert "Bot Fight Mode off" in said.splitlines()[-1]


def test_where_only_cloudflare_is_let_in_nginx_refusing_us_is_not_the_fault(ready: Server) -> None:
    site = ready.root / "conf.d" / "whyb-voice.conf"
    site.write_text("include /etc/nginx/snippets/whyb-origin-pull-on.conf;\n")
        "include /etc/nginx/snippets/whyb-origin-pull-on.conf;\n"
    )
    _websocket(ready, public="403", here="400")
    _, said = ready.check()
    assert "nginx here is not what refuses it" in said


def test_a_websocket_nginx_does_not_pass_names_nginx(ready: Server) -> None:
    _websocket(ready, public="400", here="400")
    code, said = ready.check()
    assert code == 1
    assert "nor through nginx here (HTTP 400)" in said
    assert said.splitlines()[-1].startswith("Next: sudo nginx -t")

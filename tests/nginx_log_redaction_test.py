"""Credentials in a URL never reach `/var/log/nginx/access.log`.

`nginx_config_parses_test` proves the config loads; this proves what it LOGS. The map's
regexes are read out of the template and run (PCRE's `(?<name>` spelled as Python's
`(?P<name>`), so a renamed parameter or a vhost logging with `combined` goes red here.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

INFRA = Path(__file__).resolve().parents[1] / "infra" / "nginx"
LOG_FORMAT = (INFRA / "00-log-format.conf.template").read_text(encoding="utf-8")
VHOSTS = "\n".join(
    (INFRA / name).read_text(encoding="utf-8")
    for name in ("calevate.conf.template", "voice.conf.template")
)


def _map_arms(variable: str) -> list[tuple[re.Pattern[str], str]]:
    block = re.search(r"map \S+ \$" + variable + r" \{(.*?)\n\}", LOG_FORMAT, re.S)
    assert block, f"no map for ${variable}"
    arms = []
    for regex, replacement in re.findall(r'"~(.+?)"\s+"(.+?)";', block.group(1)):
        arms.append((re.compile(regex.replace("(?<", "(?P<")), replacement))
    return arms


def _logged(variable: str, value: str) -> str:
    for pattern, replacement in _map_arms(variable):
        found = pattern.search(value)
        if found:
            groups = found.groupdict()
            return re.sub(r"\$(\w+)", lambda m, g=groups: g[m.group(1)], replacement)
    return value


@pytest.mark.parametrize(
    "uri",
    [
        "/oauth/callback/google_calendar?code=4/0AbCdSECRET&state=eyJhbGciOi.SECRET",
        "/oauth/callback/zoho_crm?state=eyJSECRET&code=1000.SECRET&accounts-server=x",
        "/auth/google/callback?code=SECRET&state=SECRET&scope=email",
        "/hooks/v1/ingest/push/0190-abc?token=SECRET",
        "/hooks/v1/ingest/meta/0190-abc?hub.mode=subscribe&hub.verify_token=SECRET&hub.challenge=1",
        "/auth/reset-password?token=SECRET",
        "/hooks/v1/engine/x?callback_key=SECRET",
    ],
)
def test_a_credential_in_the_query_is_not_logged(uri: str) -> None:
    logged = _logged("calevate_logged_uri", uri)
    assert "SECRET" not in logged
    assert logged.startswith(uri.split("?", 1)[0] + "?")


def test_a_callers_number_in_the_lookup_address_is_in_neither_log() -> None:
    """Bolna asks who is calling with the number in the query (hard rule 6)."""
    from apps.api.engine.bolna import LOOKUP_PATH

    for uri in (
        f"{LOOKUP_PATH}?contact_number=+919812345678&agent_id=a&execution_id=b",
        f"{LOOKUP_PATH}?agent_id=a&contact_number=%2B919812345678",
    ):
        assert "9812345678" not in _logged("calevate_logged_uri", uri)
    block = VHOSTS[VHOSTS.index("server_name api.") :].split("\nserver {")[0]
    quiet = re.search(r"location = " + re.escape(LOOKUP_PATH) + r" \{(.*?)\n    \}", block, re.S)
    assert quiet and "error_log /var/log/nginx/error.log crit;" in quiet.group(1)
    assert "limit_req zone=worker" in quiet.group(1)


@pytest.mark.parametrize(
    "host,uri",
    [
        ("app", "/auth/reset-password?token=SECRET"),
        ("app", "/auth/accept-invitation?token=SECRET"),
        ("app", "/auth/google/callback?code=SECRET&state=SECRET"),
        ("app", "/oauth/callback/hubspot?code=SECRET&state=SECRET"),
        ("app", "/invite?token=SECRET"),
        ("admin", "/auth/admin/bootstrap?token=SECRET"),
        ("admin", "/auth/admin/reset-password?token=SECRET"),
        ("api", "/hooks/v1/ingest/meta/0190-abc?hub.verify_token=SECRET"),
        ("api", "/hooks/v1/ingest/push/0190-abc?token=SECRET"),
        ("api", "/hooks/v1/meta/whatsapp?hub.verify_token=SECRET"),
    ],
)
def test_a_one_time_secret_in_an_address_is_not_in_the_error_log(host: str, uri: str) -> None:
    """The error log quotes the request whole when the app behind it is restarting, so the
    location that serves it logs only what is critical."""
    block = VHOSTS[VHOSTS.index(f"server_name {host}.") :].split("\nserver {")[0]
    quiet = [
        prefix
        for prefix, body in re.findall(r"location \^~ (\S+) \{(.*?)\n    \}", block, re.S)
        if "error_log /var/log/nginx/error.log crit;" in body and "limit_req zone=" in body
    ]
    assert any(uri.startswith(prefix) for prefix in quiet), quiet


def test_an_oauth_return_page_does_not_leak_through_the_referer() -> None:
    referer = "https://app.calevate.tech/oauth/callback/hubspot?code=SECRET&state=SECRET"
    assert "SECRET" not in _logged("calevate_logged_referer", referer)


def test_an_honest_query_is_logged_unchanged() -> None:
    assert _logged("calevate_logged_uri", "/v1/calls?window=30d") == "/v1/calls?window=30d"


def test_every_tls_vhost_logs_with_the_redacted_format() -> None:
    """A server block without its own `access_log` inherits the base config's `combined`,
    which logs `$request` whole — the gap the `api.` vhost had."""
    blocks = re.split(r"\nserver \{", VHOSTS)[1:]
    missing = []
    for block in blocks:
        if "listen 443" not in block:
            continue
        name = re.search(r"server_name ([^;]+);", block)
        if "access_log /var/log/nginx/access.log calevate_redacted;" not in block:
            missing.append(name.group(1) if name else "<unnamed>")
    assert not missing, f"TLS vhosts logging without redaction: {missing}"


def test_an_address_that_holds_our_callback_secret_is_not_in_the_error_log() -> None:
    from apps.api.engine.bolna import webhook_address
    from apps.api.reliability.call_claims import CARRIERS, callback_address

    block = VHOSTS[VHOSTS.index("server_name hooks.") :].split("\nserver {")[0]
    quiet = [
        re.compile(pattern)
        for pattern, body in re.findall(r"location ~ (\S+) \{(.*?)\n    \}", block, re.S)
        if "error_log /var/log/nginx/error.log crit;" in body
    ]
    held = [webhook_address("https://hooks.test/hooks/v1/engine/bolna") or ""]
    held += [callback_address("https://hooks.test", name, "status") for name in CARRIERS]
    for address in held:
        path = address.removeprefix("https://hooks.test").partition("?")[0]
        assert "callback_key=" in address and any(q.search(path) for q in quiet), path


def test_a_calls_address_reaches_neither_log() -> None:
    """It holds the call's signed claim, which the query redaction does not know."""
    voice = (INFRA / "voice.conf.template").read_text(encoding="utf-8")
    stream = re.split(r"^    \}$", voice[voice.index("location ~ ^/ws/") :], flags=re.M)[0]
    assert "access_log off;" in stream
    assert "error_log /var/log/nginx/error.log crit;" in stream

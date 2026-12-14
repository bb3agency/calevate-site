"""The edge lets through exactly what the app does.

nginx answers 413 to a body above the api vhost's `client_max_body_size` before the app sees
it, so every route the app allows more than its default needs a location of its own.
"""

from __future__ import annotations

import re
from pathlib import Path

from apps.api.core.middleware import (
    MAX_BODY_BYTES,
    ROUTE_BODY_LIMITS,
    ROUTE_BODY_PATTERN_LIMITS,
)

TEMPLATE = Path(__file__).resolve().parents[1] / "infra/nginx/calevate.conf.template"
_UNITS = {"k": 1024, "m": 1024 * 1024}
_LOCATION = re.compile(r"location\s+(?P<how>=|~)\s+(?P<path>\S+)\s*\{(?P<body>[^{}]*)\}")
_SIZE = re.compile(r"client_max_body_size\s+(\d+)([km]);")


def _api_vhost() -> str:
    config = "\n".join(
        line
        for line in TEMPLATE.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("#")
    )
    return next(
        part
        for part in re.split(r"^server \{", config, flags=re.M)
        if "server_name api.${ROOT_DOMAIN};" in part
    )


def _bytes(size: re.Match[str]) -> int:
    return int(size.group(1)) * _UNITS[size.group(2)]


def _widened(how: str) -> dict[str, int]:
    return {
        found["path"]: _bytes(size)
        for found in _LOCATION.finditer(_api_vhost())
        if found["how"] == how and (size := _SIZE.search(found["body"])) is not None
    }


def test_the_edge_refuses_what_the_app_refuses_by_default() -> None:
    first = _SIZE.search(_api_vhost())
    assert first is not None
    assert _bytes(first) == MAX_BODY_BYTES


def test_every_route_with_a_bigger_body_has_its_own_location_at_the_apps_wall() -> None:
    assert _widened("=") == {path: limit for (_, path), limit in ROUTE_BODY_LIMITS.items()}


def test_every_route_with_an_id_in_its_path_does_too() -> None:
    assert _widened("~") == {
        f"^{pattern.pattern}$": limit for _, pattern, limit in ROUTE_BODY_PATTERN_LIMITS
    }

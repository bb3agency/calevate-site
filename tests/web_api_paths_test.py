"""Every API path the frontend spells out is one the API serves.

`scripts/check_openapi_fresh.py` keeps the snapshot and `schema.d.ts` equal to the live
app, and TypeScript then checks response and body SHAPES — but a path is a plain string
handed to `apiRequest`, so a route renamed or removed on the server leaves the screen
compiling and answering 404 in a browser. This reads every `/v1/...` string and template
literal under `apps/web/src` and requires it to match a path in the committed snapshot.

A literal may be a base the caller extends (`const BASE = "/v1/inbound-lines"`, then
`${BASE}/${id}`), so a literal that is a whole-segment prefix of a served path passes; an
interpolation stands for one segment, or for a query string or trailing segments when it
ends the literal. Comment lines are skipped: they describe paths, they do not call them.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB_SRC = ROOT / "apps" / "web" / "src"
SNAPSHOT = WEB_SRC / "lib" / "api" / "openapi.json"

_LITERAL = re.compile(r"""[`"'](/v1/[^`"'\s]*)[`"']""")
_INTERPOLATION = re.compile(r"\$\{(?:[^{}]|\{[^{}]*\})*\}")
_COMMENT = re.compile(r"^\s*(//|\*|/\*)")


def _served() -> list[str]:
    paths = json.loads(SNAPSHOT.read_text(encoding="utf-8"))["paths"]
    return [re.sub(r"\{[^}]+\}", "{}", path) for path in paths]


def _segment_matches(want: str, got: str) -> bool:
    if got == "{}" or want == got:
        return True
    if "{}" not in want:
        return False
    return re.fullmatch(".*".join(map(re.escape, want.split("{}"))), got) is not None


def _matches(literal: str, served: list[str]) -> bool:
    candidate = _INTERPOLATION.sub("{}", literal.split("?")[0]).rstrip("/")
    # `/v1/calls${query(...)}`: an interpolation glued to the last segment is a query.
    last = candidate.rsplit("/", 1)[-1]
    if last.endswith("{}") and last != "{}":
        candidate = candidate[:-2]
    segments = candidate.split("/")
    return any(
        len(parts) >= len(segments)
        and all(_segment_matches(w, g) for w, g in zip(segments, parts, strict=False))
        for parts in (path.split("/") for path in served)
    )


def _web_literals() -> list[tuple[str, int, str]]:
    found: list[tuple[str, int, str]] = []
    for path in sorted(WEB_SRC.rglob("*.ts*")):
        if path.name.startswith("schema"):
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if _COMMENT.match(line):
                continue
            for match in _LITERAL.finditer(line):
                found.append((str(path.relative_to(ROOT)), number, match.group(1)))
    return found


def test_the_scan_sees_the_frontend_calls() -> None:
    literals = _web_literals()
    assert len(literals) > 200, "the scan found almost no API paths; it is blind"


def test_every_frontend_api_path_is_served() -> None:
    served = _served()
    unserved = [
        f"{where}:{number}: {literal}"
        for where, number, literal in _web_literals()
        if not _matches(literal, served)
    ]
    assert not unserved, "the frontend calls paths the API does not serve:\n" + "\n".join(unserved)


def test_a_renamed_route_is_caught() -> None:
    served = ["/v1/inbound-lines", "/v1/inbound-lines/{}/calls"]
    assert _matches("/v1/inbound-lines", served)
    assert _matches("/v1/inbound-lines/${encodeURIComponent(id)}/calls", served)
    assert _matches("/v1/inbound-lines${query({ limit })}", served)
    assert not _matches("/v1/inbound-line/${id}/calls", served)
    assert not _matches("/v1/inbound-lines/${id}/call-log", served)

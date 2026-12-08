"""Ids the ThinnestAI adapter fills into a path go out as ONE escaped segment.

The adapter's other routes already `quote(id, safe="")`; these did not, so an id holding a
`/` or a space would have been sent as two segments or refused by the path guard.
"""

from __future__ import annotations

import contextlib

import httpx
from apps.api.engine.thinnest import BASE_URL, ThinnestEngine

ODD = "c 1/x"
ESCAPED = "c%201%2Fx"


class _Vendor:
    def __init__(self, status: int) -> None:
        self.status = status
        self.paths: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.paths.append(
            f"{request.method} {request.url.raw_path.decode().removeprefix('/api/v1')}"
        )
        return httpx.Response(self.status, json={})


def _engine(vendor: _Vendor) -> ThinnestEngine:
    return ThinnestEngine(
        api_key="ta_live_test",
        client=httpx.AsyncClient(transport=httpx.MockTransport(vendor), base_url=BASE_URL),
    )


async def test_reading_a_call_escapes_its_id() -> None:
    vendor = _Vendor(404)
    with contextlib.suppress(Exception):
        await _engine(vendor).get_execution(ODD)
    assert vendor.paths == [f"GET /calls/{ESCAPED}"]


async def test_hanging_up_escapes_the_call_id() -> None:
    vendor = _Vendor(409)
    await _engine(vendor).hang_up_call(ODD)
    assert vendor.paths == [f"DELETE /calls/{ESCAPED}"]


async def test_removing_a_knowledge_part_escapes_its_handle() -> None:
    vendor = _Vendor(204)
    await _engine(vendor).detach_kb("agt_1", ODD)
    assert vendor.paths == [f"DELETE /agents/agt_1/knowledge/{ESCAPED}"]

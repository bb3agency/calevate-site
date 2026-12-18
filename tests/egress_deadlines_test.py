"""Outbound fetches end on OUR clock and on OUR terms, whatever the far end sends.

httpx's timeouts are per operation, so a sender that drips bytes never trips one; and a
redirect whose Location will not parse raises something other than `httpx.HTTPError`.
"""

from __future__ import annotations

import httpx
import pytest
from apps.api.integrations import egress_guard
from apps.workers import kb_ingest


@pytest.fixture
def public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _public(host: str, port: int) -> tuple[str, ...]:
        return ("142.250.183.10",)

    monkeypatch.setattr(egress_guard, "resolve_addresses", _public)


async def test_an_unparsable_redirect_is_an_unreadable_page_not_a_crash(
    public_dns: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://[::1"})

    monkeypatch.setattr(
        kb_ingest,
        "link_http_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    assert await kb_ingest._fetch_page("https://shop.example/about") is None

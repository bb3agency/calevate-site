"""A filled vendor path cannot be steered to another endpoint by the id inside it.

Every adapter interpolates ids into its path template, and httpx removes dot segments when it
builds the URL (RFC 3986 §5.2.4), so an id of `../agents/x` in `DELETE /contacts/{id}` would
be sent as `DELETE /agents/x`. `vendor_http.assert_safe_vendor_path` runs inside the shared
ladder, before anything is sent.
"""

from __future__ import annotations

import httpx
import pytest
from apps.api.core.errors import ProblemError
from apps.api.engine.vendor_http import assert_safe_vendor_path
from tests.engine_subjects.bolna import over


@pytest.mark.parametrize(
    "path",
    [
        "/agents/agt_123",
        "/v2/agent/3c90c3cc-0d44-4b50-8888-8dd25736052a",
        "/do-not-call/919876543210",
        "/Account/MA123/numbers/+918012345678/application",
        "/voice-clones/a%2Fb",
        "/agents/v1.2/knowledge/doc.pdf",
        "https://files.example.com/rec/abc.wav?X-Amz-Signature=x&y=../z",
    ],
)
def test_real_ids_pass(path: str) -> None:
    assert_safe_vendor_path(path)


@pytest.mark.parametrize(
    "path",
    [
        "/contacts/../agents/x",
        "/contacts/..",
        "/contacts/%2e%2e/agents/x",
        "/contacts/.%2E/agents/x",
        "/contacts/./x",
        "/contacts/x?scope=all",
        "/contacts/x#frag",
        "/contacts/x\\..\\agents",
        "/contacts/x y",
        "/contacts/x\r\nHost: evil",
    ],
)
def test_ids_that_would_reach_another_endpoint_are_refused(path: str) -> None:
    """FAILS IF: an id carrying a dot segment, a query or fragment marker, a backslash or a
    control character reaches the vendor."""
    with pytest.raises(ProblemError) as refused:
        assert_safe_vendor_path(path)
    assert refused.value.code == "engine_path_refused"


async def test_an_adapter_never_sends_a_call_id_that_climbs_out_of_its_route() -> None:
    """A call id holding a dot segment would turn `GET /executions/{id}` into a read of some
    other object of the account; the adapter's request is refused before anything leaves."""
    sent: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(f"{request.method} {request.url.raw_path.decode()}")
        return httpx.Response(200, json={})

    with pytest.raises(ProblemError) as refused:
        await over(handler).get_execution("bolna:../agent/x")
    assert refused.value.code == "engine_path_refused"
    assert sent == []

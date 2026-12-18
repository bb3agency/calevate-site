"""LeadSquared connect and disconnect, the webhook envelope's version, and the delivery log's
"Why?" (D-942, D-23).

- Connecting reads the account's lead fields (a GET that writes nothing) before anything is
  saved: keys LeadSquared refuses, a field it does not have, or no answer saves nothing.
- The attributes a capture is matched on cannot be mapped, so a retry stays one lead.
- Every documented region host is accepted, the Middle East one included.
- Stopping a LeadSquared destination deletes its sealed keys.
- Every webhook envelope names its dated version (docs/WEBHOOKS.md §0).
- A delivery that did not arrive says why, in words.

LeadSquared shapes follow apidocs.leadsquared.com/meta-data, /get-lead-field-properties and
/capture-lead, and the host list help.leadsquared.com/how-do-i-obtain-api-access-keys-in-
leadsquared (updated 07 Dec 2026).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from apps.api.db.session import tenant_session
from apps.api.integrations import leadsquared as lsq
from apps.api.integrations import service
from apps.api.public_api.version import CURRENT_VERSION
from sqlalchemy import text
from tests.api_security_test import _make_tenant
from tests.lead_source_portals_test import _client

ENDPOINT = "/v1/integrations/endpoints/leadsquared"
FIELDS = [
    {"SchemaName": "FirstName", "DisplayName": "First Name", "DataType": "String"},
    {"SchemaName": "Phone", "DisplayName": "Phone Number", "DataType": "Phone"},
    {"SchemaName": "mx_Call_Outcome", "DisplayName": "Call Outcome", "DataType": "String"},
]


def _leadsquared_answers(
    monkeypatch: pytest.MonkeyPatch, handler: Callable[[httpx.Request], httpx.Response]
) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    monkeypatch.setattr(
        lsq,
        "egress_client",
        lambda **_: httpx.AsyncClient(transport=httpx.MockTransport(record)),
    )
    return seen


async def _owner() -> tuple[uuid.UUID, dict[str, str]]:
    tenant_id, slug, token = await _make_tenant()
    return tenant_id, {
        "Authorization": f"Bearer {token}",
        "X-Org-Slug": slug,
        "X-Confirm-Action": f"create_endpoint:{slug}",
    }


def _body(**changes: Any) -> dict[str, Any]:
    return {
        "api_host": "api-in21.leadsquared.com",
        "access_key": "u$access-key",
        "secret_key": "secret-key-value",
        "events": ["lead.created", "call.completed"],
        "fields": {"mx_Call_Outcome": "outcome"},
        **changes,
    }


def _code(response: httpx.Response) -> str:
    return str(response.json()["type"]).rsplit("/", 1)[-1]


async def _saved(tenant_id: uuid.UUID) -> tuple[int, int]:
    async with tenant_session(tenant_id) as session:
        endpoints = (
            await session.execute(text("SELECT count(*) FROM outbound_webhooks"))
        ).scalar_one()
        keys = (
            await session.execute(
                text("SELECT count(*) FROM integration_credentials WHERE kind = 'leadsquared'")
            )
        ).scalar_one()
    return int(endpoints), int(keys)


def test_every_documented_region_host_is_accepted() -> None:
    for host in (
        "api.leadsquared.com",
        "api-us11.leadsquared.com",
        "api-in21.leadsquared.com",
        "api-in22.leadsquared.com",
        "api-ir31.leadsquared.com",
        "api-ca12.leadsquared.com",
        "api-me61.leadsquared.com",
    ):
        assert lsq.host_of(f"https://{host}/v2/") == host


def test_a_mapped_match_attribute_never_reaches_the_capture() -> None:
    body = lsq.capture_body(
        event="call.completed",
        data={"outcome": "interested", "name": "Kiran"},
        phone_e164="+919876509999",
        fields={"Phone": "name", "searchby": "name", "ProspectID": "name", "mx_O": "outcome"},
    )
    assert body is not None
    assert [a for a in body if a["Attribute"].lower() == "phone"] == [
        {"Attribute": "Phone", "Value": "+91-9876509999"}
    ]
    assert [a for a in body if a["Attribute"].lower() == "searchby"] == [
        {"Attribute": "SearchBy", "Value": "Phone"}
    ]
    assert not [a for a in body if a["Attribute"].lower() == "prospectid"]


async def test_a_match_attribute_is_refused_at_connect(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _leadsquared_answers(monkeypatch, lambda _: httpx.Response(200, json=FIELDS))
    tenant_id, headers = await _owner()
    async with _client() as http:
        refused = await http.post(
            ENDPOINT, json=_body(fields={"Phone": "outcome"}), headers=headers
        )
    assert refused.status_code == 422, refused.text
    assert _code(refused) == "leadsquared_field_reserved"
    assert seen == []
    assert await _saved(tenant_id) == (0, 0)


async def test_connect_reads_the_field_list_and_saves_leadsquareds_spelling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _leadsquared_answers(monkeypatch, lambda _: httpx.Response(200, json=FIELDS))
    tenant_id, headers = await _owner()
    async with _client() as http:
        created = await http.post(
            ENDPOINT, json=_body(fields={"mx_call_outcome": "outcome"}), headers=headers
        )
    assert created.status_code == 201, created.text
    assert created.json()["fields"] == {"mx_Call_Outcome": "outcome"}
    [request] = seen
    assert request.method == "GET"
    assert request.url.host == "api-in21.leadsquared.com"
    assert request.url.path == lsq.METADATA_PATH
    assert request.url.params["accessKey"] == "u$access-key"
    assert request.url.params["secretKey"] == "secret-key-value"
    assert request.url.params["excludeOptionSets"] == "1"
    async with tenant_session(tenant_id) as session:
        mapping = (
            await session.execute(
                text("SELECT mapping FROM outbound_webhooks WHERE id = :id"),
                {"id": uuid.UUID(created.json()["id"])},
            )
        ).scalar_one()
    assert mapping["fields"] == {"mx_Call_Outcome": "outcome"}


@pytest.mark.parametrize(
    ("answer", "fields", "status", "code"),
    [
        (httpx.Response(401, json={"Status": "Error"}), {}, 422, "leadsquared_keys_refused"),
        (
            httpx.Response(200, json=FIELDS),
            {"mx_Visit_Day": "outcome"},
            422,
            "leadsquared_field_unknown",
        ),
        (httpx.Response(503), {}, 503, "integration_unreachable"),
        (httpx.Response(200, text="<html>maintenance</html>"), {}, 503, "integration_unreachable"),
        (httpx.ConnectError("refused"), {}, 503, "integration_unreachable"),
    ],
)
async def test_a_connection_leadsquared_does_not_vouch_for_saves_nothing(
    monkeypatch: pytest.MonkeyPatch,
    answer: httpx.Response | Exception,
    fields: dict[str, str],
    status: int,
    code: str,
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        if isinstance(answer, Exception):
            raise answer
        return answer

    _leadsquared_answers(monkeypatch, handler)
    tenant_id, headers = await _owner()
    events = ["lead.created", "call.completed"] if fields else ["lead.created"]
    async with _client() as http:
        refused = await http.post(
            ENDPOINT, json=_body(fields=fields, events=events), headers=headers
        )
    assert refused.status_code == status, refused.text
    assert _code(refused) == code
    assert "secret-key-value" not in refused.text
    assert await _saved(tenant_id) == (0, 0)


async def test_stopping_a_leadsquared_destination_deletes_its_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _leadsquared_answers(monkeypatch, lambda _: httpx.Response(200, json=FIELDS))
    tenant_id, headers = await _owner()
    async with _client() as http:
        created = await http.post(ENDPOINT, json=_body(), headers=headers)
        assert created.status_code == 201, created.text
        assert await _saved(tenant_id) == (1, 1)
        stopped = await http.delete(
            f"/v1/integrations/endpoints/{created.json()['id']}", headers=headers
        )
        again = await http.delete(
            f"/v1/integrations/endpoints/{created.json()['id']}", headers=headers
        )
    assert stopped.status_code == 204, stopped.text
    assert again.status_code == 204, again.text
    assert await _saved(tenant_id) == (1, 0)


def test_every_envelope_names_its_api_version() -> None:
    envelope = service.build_envelope(
        event="lead.created",
        tenant_id=uuid.uuid4(),
        delivery_id=uuid.uuid4(),
        data={"lead_id": str(uuid.uuid4())},
    )
    assert envelope["api_version"] == CURRENT_VERSION


async def test_the_delivery_log_says_why_a_delivery_did_not_arrive() -> None:
    tenant_id, headers = await _owner()
    endpoint_id = uuid.uuid4()
    rows = {
        "failed": (uuid.uuid4(), "failed", lsq.AUTH_FAILED_REASON),
        "skipped": (uuid.uuid4(), "skipped", lsq.NO_PHONE_REASON),
        "delivered": (uuid.uuid4(), "delivered", None),
    }
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO outbound_webhooks (id, tenant_id, kind, url, secret_ref, events, "
                "mapping, active, created_at, updated_at) VALUES (:id, :t, 'leadsquared', "
                "'https://api-in21.leadsquared.com', :secret, ARRAY['lead.created'], "
                "CAST(:mapping AS jsonb), true, now(), now())"
            ),
            {
                "id": endpoint_id,
                "t": tenant_id,
                "secret": str(uuid.uuid4()),
                "mapping": json.dumps({"api_host": "api-in21.leadsquared.com", "fields": {}}),
            },
        )
        for delivery_id, status, reason in rows.values():
            await service.record_delivery(
                session,
                delivery_id=delivery_id,
                endpoint_id=endpoint_id,
                event="lead.created",
                status=status,
                attempts=1,
                status_code=401 if status == "failed" else None,
                channel=lsq.CHANNEL,
                reason=reason,
            )
    async with _client() as http:
        listed = await http.get("/v1/integrations/deliveries", headers=headers)
    assert listed.status_code == 200, listed.text
    why = {row["id"]: row["why"] for row in listed.json()}
    assert "refused your keys" in why[str(rows["failed"][0])]
    assert "no phone number" in why[str(rows["skipped"][0])]
    assert why[str(rows["delivered"][0])] is None


# --- the Test button on a saved LeadSquared connection ---------------------------------


@pytest.mark.parametrize(
    ("status", "ok", "reconnect"),
    [(200, True, False), (401, False, True), (503, False, False)],
)
async def test_the_saved_keys_test_reads_the_field_list_on_the_saved_region(
    status: int, ok: bool, reconnect: bool
) -> None:
    """FAILS IF: the Test button only says the key is saved, or asks a region it was not
    connected on."""
    from apps.api.actions import routes
    from apps.api.actions.credentials import ResolvedCredential

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json=FIELDS)

    resolved = ResolvedCredential(
        kind=lsq.KIND,
        secret=lsq.seal_keys("ak", "sk"),
        non_secret={"api_host": "api-in21.leadsquared.com"},
        version=1,
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        out = await routes._probe_leadsquared(http, resolved)
    assert (out.ok, out.reconnect) == (ok, reconnect)
    assert seen[0].method == "GET"
    assert seen[0].url.host == "api-in21.leadsquared.com"
    assert seen[0].url.path == lsq.METADATA_PATH


async def test_a_saved_connection_without_a_region_asks_to_connect_again() -> None:
    from apps.api.actions import routes
    from apps.api.actions.credentials import ResolvedCredential

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=FIELDS)

    resolved = ResolvedCredential(kind=lsq.KIND, secret="ak\nsk", non_secret={}, version=1)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        out = await routes._probe_leadsquared(http, resolved)
    assert (out.ok, out.reconnect) == (False, True)
    assert seen == []

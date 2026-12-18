"""Zoho CRM and HubSpot end to end, DB-free (D-700): the OAuth legs, token refresh and its
failures, the caller lookup, the after-call push with its note, and the connection test.

Every vendor shape asserted here is the one cited in `actions/crm.py` and `actions/oauth.py`.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from apps.api.actions import crm, execution, in_call, oauth, routes
from apps.api.actions.credentials import ResolvedCredential
from apps.api.actions.execution import CallFacts, ExecutionResult
from apps.api.actions.schema import CrmConfig
from apps.api.actions.service import LoadedTool
from apps.api.core.context import Principal
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.integrations import egress_guard
from apps.workers import client_actions

CALLER = "+919876500011"
ZOHO_API = "https://www.zohoapis.in"
REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _fresh_tokens() -> None:
    execution.reset_access_cache()


@pytest.fixture
def public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _public(host: str, port: int) -> tuple[str, ...]:
        return ("142.250.183.10",)

    monkeypatch.setattr(egress_guard, "resolve_addresses", _public)


@pytest.fixture
def oauth_apps(monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings()
    for prefix in ("zoho", "hubspot"):
        monkeypatch.setattr(s, f"{prefix}_oauth_client_id", f"{prefix}-id")
        monkeypatch.setattr(s, f"{prefix}_oauth_client_secret", f"{prefix}-secret")
        monkeypatch.setattr(s, f"{prefix}_oauth_redirect_uri", f"https://app.test/oauth/{prefix}")


def _connection(monkeypatch: pytest.MonkeyPatch, kind: str, secret: str = "refresh") -> None:
    non_secret: dict[str, Any] = (
        {"api_domain": ZOHO_API, "accounts_server": "https://accounts.zoho.in"}
        if kind == "zoho_crm"
        else {}
    )

    async def _resolve(session: Any, *, tenant_id: Any, credential_id: Any) -> ResolvedCredential:
        return ResolvedCredential(kind=kind, secret=secret, non_secret=non_secret, version=3)

    monkeypatch.setattr(execution, "resolve_credential", _resolve)


def _tool(kind: str, provider: str, config: dict[str, Any], **kw: Any) -> LoadedTool:
    return LoadedTool(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        agent_id=uuid.uuid4(),
        kind=kind,
        provider=provider,
        name="save_caller",
        description="Save the caller.",
        pre_call_message=None,
        trigger="after_call",
        enabled=True,
        credential_id=uuid.uuid4(),
        config=config,
        params=kw.get("params", []),
    )


def _push_tool(provider: str, module: str) -> LoadedTool:
    field = "First_Name" if provider == "zoho" else "firstname"
    return _tool(
        "crm",
        provider,
        CrmConfig(module=module, fields=[{"crm_field": field, "param": "name"}]).model_dump(),  # type: ignore[arg-type]
        params=[{"name": "name", "source": "ai", "description": "The caller's first name"}],
    )


def _lookup_tool(provider: str) -> LoadedTool:
    return _tool("caller_lookup", provider, {"module": "Leads"})


def _token(**extra: Any) -> httpx.Response:
    return httpx.Response(
        200, json={"access_token": "at", "expires_in": 3600, "api_domain": ZOHO_API, **extra}
    )


async def _run(
    tool: LoadedTool,
    handler: Any,
    *,
    received: dict[str, Any] | None = None,
    call_id: uuid.UUID | None = None,
) -> ExecutionResult:
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        return await execution.execute_action(
            object(),  # type: ignore[arg-type]  # every DB read is stubbed
            tool=tool,
            received=received or {},
            source="after_call",
            client=client,
            audit=False,
            call=CallFacts(call_ref="c1", caller_e164=CALLER, direction="inbound", call_id=call_id),
        )


def _with_note(monkeypatch: pytest.MonkeyPatch) -> datetime:
    at = datetime(2026, 12, 18, 9, 30, tzinfo=UTC)

    async def _note(session: Any, call: CallFacts) -> tuple[str, datetime] | None:
        return ("Incoming call, 18 Dec 2026, 03:00 PM IST\n\nAsked for a site visit.", at)

    monkeypatch.setattr(execution, "_call_note", _note)
    return at


# --- the consent and token legs ---------------------------------------------------------


def test_zoho_consent_asks_for_a_refresh_token_and_only_the_scopes_it_uses(
    oauth_apps: None,
) -> None:
    url = httpx.URL(oauth.authorize_url("zoho_crm", state="s"))
    params = dict(url.params)
    assert params["access_type"] == "offline" and params["prompt"] == "consent"
    scopes = params["scope"].split(",")
    assert "ZohoCRM.modules.notes.CREATE" in scopes
    assert "ZohoCRM.modules.leads.UPDATE" in scopes and "ZohoCRM.modules.contacts.UPDATE" in scopes
    assert not any(s.endswith((".ALL", ".DELETE")) for s in scopes)


def test_zoho_refresh_goes_to_the_users_own_data_centre(oauth_apps: None) -> None:
    req = oauth.refresh_request(
        "zoho_crm", refresh_token="r", accounts_server="https://accounts.zoho.com"
    )
    assert req.url == "https://accounts.zoho.com/oauth/v2/token"
    assert req.form_body is not None and req.form_body["grant_type"] == "refresh_token"


def test_hubspot_uses_the_date_versioned_token_endpoint(oauth_apps: None) -> None:
    exchange = oauth.exchange_request("hubspot", code="c")
    assert exchange.url == "https://api.hubapi.com/oauth/2026-03/token"
    assert oauth.refresh_request("hubspot", refresh_token="r").url == exchange.url


def test_disconnect_revokes_at_both_crms(oauth_apps: None) -> None:
    hub = oauth.revoke_request("hubspot", refresh_token="r")
    assert hub is not None
    assert hub.url == "https://api.hubapi.com/oauth/2026-03/token/revoke"
    assert hub.form_body == {
        "client_id": "hubspot-id",
        "client_secret": "hubspot-secret",
        "token": "r",
        "token_type_hint": "refresh_token",
    }
    zoho = oauth.revoke_request(
        "zoho_crm", refresh_token="r", accounts_server="https://accounts.zoho.eu"
    )
    assert zoho is not None and zoho.url == "https://accounts.zoho.eu/oauth/v2/revoke/token"


def test_the_hubspot_project_declares_exactly_the_scopes_we_request() -> None:
    meta = json.loads((REPO / "infra/hubspot/src/app/app-hsmeta.json").read_text("utf-8"))
    auth = meta["config"]["auth"]
    assert auth["type"] == "oauth"
    assert sorted(auth["requiredScopes"]) == sorted(oauth.HUBSPOT_SCOPES)
    assert auth["redirectUrls"] == ["https://app.whybvoice.com/oauth/callback/hubspot"]


@pytest.mark.parametrize(
    ("status", "body", "outcome"),
    [
        (200, {"access_token": "a"}, "ok"),
        (200, {"error": "invalid_code"}, "refused"),
        (400, {"error": "invalid_grant"}, "refused"),
        (200, {"error": "Access Denied", "error_description": "too many requests"}, "busy"),
        (429, None, "busy"),
        (503, None, "busy"),
        (200, None, "refused"),
    ],
)
def test_a_token_answer_is_read_for_what_it_says_about_the_connection(
    status: int, body: object, outcome: str
) -> None:
    assert oauth.refresh_outcome(status, body) == outcome


def test_hubspot_scopes_are_kept_as_one_string() -> None:
    assert oauth.granted_scopes({"scopes": ["oauth", "crm.objects.contacts.read"]}) == (
        "oauth crm.objects.contacts.read"
    )
    assert oauth.granted_scopes({"scope": "a,b"}) == "a,b"


async def test_a_spent_zoho_code_is_refused_not_mistaken_for_no_refresh_token(
    oauth_apps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Zoho answers a spent or expired code with a 200 and an `error`."""

    def _token_endpoint(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"error": "invalid_code"})

    monkeypatch.setattr(
        routes,
        "egress_client",
        lambda **_kw: httpx.AsyncClient(transport=httpx.MockTransport(_token_endpoint)),
    )
    tenant, user = uuid.uuid4(), uuid.uuid4()
    principal = Principal(realm="client", user_id=user, tenant_id=tenant, role="owner")
    payload = routes.OAuthCallbackIn(
        code="c", state=oauth.mint_state("zoho_crm", tenant_id=tenant, user_id=user)
    )
    with pytest.raises(ProblemError) as caught:
        await routes.complete_oauth(
            None,  # type: ignore[arg-type]  # refused before anything is written
            None,  # type: ignore[arg-type]
            principal,
            kind="zoho_crm",
            payload=payload,
        )
    assert caught.value.code == "crm_oauth_failed"


# --- numbers ----------------------------------------------------------------------------


def test_an_indian_number_is_searched_in_every_spelling_people_type() -> None:
    assert crm.phone_variants(CALLER) == [
        "+919876500011",
        "919876500011",
        "09876500011",
        "9876500011",
        "+91 9876500011",
        "+91-9876500011",
        "+91 98765 00011",
        "98765 00011",
    ]
    assert crm.phone_variants("+14155550100") == ["+14155550100", "14155550100"]
    criteria = crm.zoho_criteria(CALLER)
    assert criteria.startswith("((Phone:in:+919876500011,") and ")or(Mobile:in:" in criteria


def test_hubspot_searches_phone_or_mobile_without_the_country_code() -> None:
    body = crm.hubspot_search(token="t", phone_e164=CALLER).json_body
    assert body is not None
    groups = body["filterGroups"]
    assert [g["filters"][0]["propertyName"] for g in groups] == ["phone", "mobilephone"]  # type: ignore[index]
    assert {g["filters"][0]["value"] for g in groups} == {"9876500011"}  # type: ignore[index]
    assert body["sorts"] == [{"propertyName": "lastmodifieddate", "direction": "DESCENDING"}]


# --- the after-call push ----------------------------------------------------------------


async def test_zoho_push_adds_a_new_lead_and_notes_the_call(
    public_dns: None, oauth_apps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _connection(monkeypatch, "zoho_crm")
    _with_note(monkeypatch)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path == "/oauth/v2/token":
            assert request.url.host == "accounts.zoho.in"
            return _token()
        if path.endswith("/search"):
            return httpx.Response(204)
        return httpx.Response(
            201,
            json={
                "data": [
                    {"code": "SUCCESS", "details": {"id": "L1" if path.endswith("Leads") else "N1"}}
                ]
            },
        )

    result = await _run(
        _push_tool("zoho", "Leads"), handler, received={"name": "Ravi"}, call_id=uuid.uuid4()
    )
    assert result.status == "crm_saved"
    assert result.payload == {"status": "saved", "record": "created", "note": "added"}
    insert, note = seen[2], seen[3]
    assert (insert.method, insert.url.path) == ("POST", "/crm/v8/Leads")
    assert json.loads(insert.content)["data"][0] == {
        "Last_Name": crm.UNNAMED_CALLER,
        "First_Name": "Ravi",
        "Phone": CALLER,
    }
    assert insert.headers["Authorization"] == "Zoho-oauthtoken at"
    assert note.url.path == "/crm/v8/Notes"
    sent = json.loads(note.content)["data"][0]
    assert sent["Parent_Id"] == {"module": {"api_name": "Leads"}, "id": "L1"}
    assert "site visit" in sent["Note_Content"]


async def test_zoho_push_updates_the_latest_match_and_keeps_its_name(
    public_dns: None, oauth_apps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _connection(monkeypatch, "zoho_crm")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/oauth/v2/token":
            return _token()
        if request.url.path.endswith("/search"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "old",
                            "Last_Name": "Rao",
                            "Modified_Time": "2026-01-01T10:00:00+05:30",
                        },
                        {
                            "id": "new",
                            "Last_Name": "Rao",
                            "Modified_Time": "2026-12-01T10:00:00+05:30",
                        },
                    ]
                },
            )
        return httpx.Response(200, json={"data": [{"code": "SUCCESS", "details": {"id": "new"}}]})

    result = await _run(_push_tool("zoho", "Contacts"), handler, received={"name": "Ravi"})
    assert result.payload == {"status": "saved", "record": "updated"}
    update = seen[-1]
    assert (update.method, update.url.path) == ("PUT", "/crm/v8/Contacts/new")
    assert json.loads(update.content)["data"][0] == {"First_Name": "Ravi"}
    search = seen[1]
    assert "Mobile:in:" in search.url.params["criteria"]


async def test_hubspot_push_creates_then_updates_and_notes_each_call(
    public_dns: None, oauth_apps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _connection(monkeypatch, "hubspot")
    at = _with_note(monkeypatch)
    found: list[dict[str, Any]] = []
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path == "/oauth/2026-03/token":
            return httpx.Response(200, json={"access_token": "at", "refresh_token": "refresh"})
        if path.endswith("/contacts/search"):
            return httpx.Response(200, json={"results": found})
        if path.endswith("/notes"):
            return httpx.Response(201, json={"id": "n1"})
        return httpx.Response(200, json={"id": "501"})

    tool = _push_tool("hubspot", "contacts")
    first = await _run(tool, handler, received={"name": "Ravi"}, call_id=uuid.uuid4())
    assert first.payload == {"status": "saved", "record": "created", "note": "added"}
    create = next(r for r in seen if r.url.path == "/crm/objects/2026-09/contacts")
    assert create.method == "POST"
    assert json.loads(create.content) == {"properties": {"firstname": "Ravi", "phone": CALLER}}
    note = json.loads(seen[-1].content)
    assert note["properties"]["hs_timestamp"] == str(int(at.timestamp() * 1000))
    assert note["associations"][0]["to"] == {"id": "501"}
    assert note["associations"][0]["types"][0]["associationTypeId"] == 202

    found.append({"id": "501", "properties": {"firstname": "Ravi"}})
    seen.clear()
    second = await _run(tool, handler, received={"name": "Ravi"}, call_id=uuid.uuid4())
    assert second.payload["record"] == "updated"
    update = next(r for r in seen if r.url.path == "/crm/objects/2026-09/contacts/501")
    assert update.method == "PATCH"
    assert json.loads(update.content) == {"properties": {"firstname": "Ravi"}}


async def test_a_note_that_fails_leaves_the_record_saved(
    public_dns: None, oauth_apps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _connection(monkeypatch, "hubspot")
    _with_note(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "at"})
        if request.url.path.endswith("/search"):
            return httpx.Response(200, json={"results": [{"id": "9"}]})
        if request.url.path.endswith("/notes"):
            return httpx.Response(400, json={"message": "bad"})
        return httpx.Response(200, json={"id": "9"})

    result = await _run(
        _push_tool("hubspot", "contacts"), handler, received={"name": "A"}, call_id=uuid.uuid4()
    )
    assert result.ok and result.payload["note"] == "not_added"


# --- tokens: expired, revoked, busy, rotated ------------------------------------------


async def test_an_expired_access_token_is_renewed_once_and_the_call_retried(
    public_dns: None, oauth_apps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _connection(monkeypatch, "hubspot")
    tokens: list[str] = []
    auths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            tokens.append("t")
            return httpx.Response(200, json={"access_token": f"at{len(tokens)}"})
        auths.append(request.headers["Authorization"])
        if request.headers["Authorization"] == "Bearer at1":
            return httpx.Response(401, json={"category": "EXPIRED_AUTHENTICATION"})
        return httpx.Response(200, json={"results": []})

    result = await _run(_lookup_tool("hubspot"), handler)
    assert result.status == "not_found"
    assert len(tokens) == 2 and auths == ["Bearer at1", "Bearer at2"]


async def test_a_token_refused_twice_asks_the_client_to_reconnect(
    public_dns: None, oauth_apps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _connection(monkeypatch, "zoho_crm")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth/v2/token":
            return _token()
        return httpx.Response(401, json={"code": "OAUTH_SCOPE_MISMATCH"})

    result = await _run(_lookup_tool("zoho"), handler)
    assert result.status == "auth_failed"
    assert result.status in in_call.CONNECTION_BROKEN


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(400, json={"error": "invalid_grant"}),
        httpx.Response(200, json={"error": "invalid_code"}),
        httpx.Response(200, text="<html>sign in</html>"),
    ],
)
async def test_a_revoked_refresh_token_is_a_reconnect_not_a_crash(
    public_dns: None, oauth_apps: None, monkeypatch: pytest.MonkeyPatch, answer: httpx.Response
) -> None:
    _connection(monkeypatch, "zoho_crm")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/oauth/v2/token", "nothing is sent without a token"
        return answer

    result = await _run(_push_tool("zoho", "Leads"), handler, received={"name": "A"})
    assert result.status == "auth_failed"
    assert in_call.say_for(result) == in_call.NOT_AVAILABLE_SAY


async def test_a_token_endpoint_over_its_rate_is_retried_not_a_reconnect(
    public_dns: None, oauth_apps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _connection(monkeypatch, "zoho_crm")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"error": "Access Denied", "error_description": "too many"})

    result = await _run(_push_tool("zoho", "Leads"), handler, received={"name": "A"})
    assert result.status == "auth_unavailable"
    assert client_actions._transient(result.status, result.payload)


async def test_a_busy_crm_is_retried_by_the_background_job(
    public_dns: None, oauth_apps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _connection(monkeypatch, "zoho_crm")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth/v2/token":
            return _token()
        return httpx.Response(400, json={"code": "TOO_MANY_REQUESTS"})

    result = await _run(_push_tool("zoho", "Leads"), handler, received={"name": "A"})
    assert (result.status, result.payload.get("status_code")) == ("crm_error", 429)
    assert client_actions._transient(result.status, result.payload)


async def test_a_replaced_refresh_token_is_kept(
    public_dns: None, oauth_apps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _connection(monkeypatch, "hubspot", secret="old")
    kept: list[tuple[str, int]] = []

    async def _rotate(session: Any, **kw: Any) -> None:
        kept.append((kw["secret"], kw["expected_version"]))

    monkeypatch.setattr(execution, "rotate_credential", _rotate)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "at", "refresh_token": "new"})
        return httpx.Response(200, json={"results": []})

    await _run(_lookup_tool("hubspot"), handler)
    assert kept == [("new", 3)]


# --- the caller lookup ------------------------------------------------------------------


async def test_zoho_lookup_with_no_match_is_not_found(
    public_dns: None, oauth_apps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _connection(monkeypatch, "zoho_crm")

    def handler(request: httpx.Request) -> httpx.Response:
        return _token() if request.url.path == "/oauth/v2/token" else httpx.Response(204)

    result = await _run(_lookup_tool("zoho"), handler)
    assert (result.status, result.payload) == ("not_found", {"found": False})


async def test_several_matches_under_different_names_greet_no_one_by_name(
    public_dns: None, oauth_apps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _connection(monkeypatch, "zoho_crm")
    records = [
        {"id": "1", "First_Name": "Ravi", "Last_Name": "Rao", "Modified_Time": "2026-12-01"},
        {"id": "2", "First_Name": "Sita", "Last_Name": "Rao", "Modified_Time": "2026-11-01"},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth/v2/token":
            return _token()
        return httpx.Response(200, json={"data": records})

    result = await _run(_lookup_tool("zoho"), handler)
    assert result.payload == {"found": True, "details": {}, "matches": 2}

    records[1]["First_Name"] = "ravi "
    same = await _run(_lookup_tool("zoho"), handler)
    assert same.payload["details"]["First_Name"] == "Ravi"


async def test_hubspot_lookup_gives_the_newest_contact(
    public_dns: None, oauth_apps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _connection(monkeypatch, "hubspot")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "at"})
        return httpx.Response(
            200,
            json={"results": [{"id": "7", "properties": {"firstname": "Asha", "email": "a@x.in"}}]},
        )

    result = await _run(_lookup_tool("hubspot"), handler)
    assert result.status == "found"
    assert result.payload["details"]["firstname"] == "Asha"


# --- the connection test ----------------------------------------------------------------


@pytest.mark.parametrize(("status", "ok", "reconnect"), [(200, True, False), (403, False, True)])
async def test_the_connection_test_reads_one_record(
    oauth_apps: None, status: int, ok: bool, reconnect: bool
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json={"results": []})

    resolved = ResolvedCredential(kind="hubspot", secret="r", non_secret={}, version=1)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        out = await routes._probe_crm(http, resolved, "HubSpot", {"access_token": "at"})
    assert (out.ok, out.reconnect) == (ok, reconnect)
    assert seen[0].url.path == "/crm/objects/2026-09/contacts"

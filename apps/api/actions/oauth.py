"""OAuth connections a client makes in WHYB Voice: Google Calendar, Zoho CRM and HubSpot.

ONE flow for all three (D-700). The platform holds one OAuth app per vendor (the founder
registers them, OPERATIONS gates A-1..A-3); each client consents once, and the refresh token
that comes back is sealed as that client's `integration_credentials` row, whose `kind` is
the provider key below. Executing an action mints a short-lived access token from it.

THE STATE is the OAuth CSRF defence (RFC 6749 §10.12, RFC 9700 §2.1): a signed, ten-minute
token bound to the account AND the person who pressed Connect, under a per-provider audience
and key, so a state minted for one vendor or one colleague cannot complete another. Google's
audience and key label are the ones `calendar.py` has always minted under, so a consent in
flight across a deploy still completes.

Vendor facts, each read on the vendor's own page on 9 Oct 2026:

* Google: authorize `https://accounts.google.com/o/oauth2/v2/auth` with `access_type=offline`
  and `prompt=select_account consent`; token and refresh
  `POST https://oauth2.googleapis.com/token`
  (form); revoke `POST https://oauth2.googleapis.com/revoke` with `token`
  (developers.google.com/identity/protocols/oauth2/web-server). A refresh token is "only
  returned on the first authorization", which is why `prompt=consent` is sent.
* Zoho: authorize `{accounts}/oauth/v2/auth?scope=..&client_id=..&response_type=code&
  access_type=offline&redirect_uri=..&prompt=consent`; `offline` is what issues a refresh
  token and `consent` asks every time, so a reconnect gets a fresh one. The redirect returns
  `code` (valid two minutes, single use), `location` and `accounts-server`, and the token
  call goes to THAT server: `POST {accounts-server}/oauth/v2/token` (form), answering
  `api_domain` beside the tokens, `expires_in` 3600 (zoho.com/accounts/protocol/oauth/
  web-apps/authorization.html, …/oauth/multi-dc.html, zoho.com/crm/developer/docs/api/v8/
  refresh.html, read 18 Dec 2026). Revoke: `POST {accounts-server}/oauth/v2/revoke/token`,
  Basic client_id:client_secret, form `token` (+ `token_type`, default `refresh_token`)
  (zoho.com/accounts/protocol/oauth/revoke-refresh-token.html, read 18 Dec 2026). Scopes
  are comma-separated, `ZohoCRM.modules.{module}.{ALL|READ|CREATE|UPDATE|DELETE}`
  (…/v8/scopes.html); search additionally needs `ZohoSearch.securesearch.READ`.
  REPORTED, not in Zoho's reference: a token endpoint over its rate answers HTTP 200 with an
  `error` body ("Kaizen #43", help.zoho.com community post), so `refresh_outcome` reads
  the body, not the status alone.
* HubSpot: authorize `https://app.hubspot.com/oauth/authorize` with space-separated scopes;
  token and refresh `POST https://api.hubapi.com/oauth/2026-03/token` (form) — HubSpot's
  v1 migration guide moves v1 and v3 callers to this date-versioned path, "identical
  response", v1 retired 16 Feb 2027 (developers.hubspot.com/docs/api-reference/legacy/
  authentication/oauth-tokens/v1/migration-guide; …/2026-03/authentication/oauth-tokens/
  refresh-oauth-token, read 18 Dec 2026). The answer carries a `refresh_token` every time;
  when it differs from the one we hold it is kept (RFC 6749 §6). Revoke: `POST
  https://api.hubapi.com/oauth/2026-03/token/revoke` (form `client_id`, `client_secret`,
  `token`, `token_type_hint`; …/2026-03/authentication/oauth-tokens/revoke-token). The page
  gives no value for the hint; we send RFC 7009's `refresh_token`.

The accounts server Zoho names is CHECKED against Zoho's published data-centre hosts
(zoho.com/accounts/protocol/oauth/multi-dc.html) before our client secret is sent to it: a
forged redirect naming another host would otherwise receive the secret.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final, Literal
from urllib.parse import urlencode, urlsplit
from uuid import UUID

import jwt

from apps.api.actions.schema import PreparedRequest
from apps.api.core.console_links import client_console_redirect
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings, resolve_hmac_key
from apps.api.db.base import uuid7

log = get_logger(__name__)

OAuthKind = Literal["google_calendar", "google_sheets", "zoho_crm", "hubspot"]
OAUTH_KINDS: Final[tuple[OAuthKind, ...]] = (
    "google_calendar",
    "google_sheets",
    "zoho_crm",
    "hubspot",
)
#: The two Google connections share one OAuth client and ask for their scopes separately,
#: on the account the person signs in with (incremental authorization, D-703).
GOOGLE_KINDS: Final = frozenset({"google_calendar", "google_sheets"})

STATE_TTL: Final = timedelta(minutes=10)
_STATE_ALGORITHM: Final = "HS256"
_STATE_REQUIRED_CLAIMS: Final = ("aud", "sub", "act", "exp", "jti")

GOOGLE_AUTH_URL: Final = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL: Final = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_URL: Final = "https://oauth2.googleapis.com/revoke"
HUBSPOT_AUTH_URL: Final = "https://app.hubspot.com/oauth/authorize"
HUBSPOT_TOKEN_URL: Final = "https://api.hubapi.com/oauth/2026-03/token"
HUBSPOT_REVOKE_URL: Final = "https://api.hubapi.com/oauth/2026-03/token/revoke"

#: Google Calendar: read availability, insert events. No full `calendar` scope.
GOOGLE_CALENDAR_SCOPES: Final = (
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.freebusy",
)
#: Google Sheets: `drive.file` only, a NON-SENSITIVE scope that reaches just the files the
#: client opens with WHYB Voice or picks in Google's Picker (developers.google.com/workspace/
#: drive/api/guides/api-specific-auth, read 10 Oct 2026). Never `spreadsheets`, which is
#: sensitive and reaches every sheet the person owns.
GOOGLE_SHEETS_SCOPES: Final = ("https://www.googleapis.com/auth/drive.file",)
#: Zoho CRM: find a caller in Leads or Contacts (module READ + search), add a new one
#: (CREATE), update a found one (UPDATE) and leave a note of the call on it (notes CREATE).
#: Nothing reaches another module, and nothing deletes.
ZOHO_SCOPES: Final = (
    "ZohoCRM.modules.leads.READ",
    "ZohoCRM.modules.leads.CREATE",
    "ZohoCRM.modules.leads.UPDATE",
    "ZohoCRM.modules.contacts.READ",
    "ZohoCRM.modules.contacts.CREATE",
    "ZohoCRM.modules.contacts.UPDATE",
    "ZohoCRM.modules.notes.CREATE",
    "ZohoSearch.securesearch.READ",
)
#: HubSpot: read and write contacts; `oauth` is the scope every HubSpot app carries. A note
#: on a contact needs nothing more (`crm.py`). `infra/hubspot/` declares exactly these as
#: the app's required scopes, and a test holds the two equal.
HUBSPOT_SCOPES: Final = ("oauth", "crm.objects.contacts.read", "crm.objects.contacts.write")

#: Zoho's accounts servers, one per data centre (multi-dc.html).
ZOHO_ACCOUNTS_HOSTS: Final = frozenset(
    {
        "accounts.zoho.com",
        "accounts.zoho.in",
        "accounts.zoho.eu",
        "accounts.zoho.com.au",
        "accounts.zoho.jp",
        "accounts.zoho.uk",
        "accounts.zoho.sa",
        "accounts.zohocloud.ca",
    }
)


@dataclass(frozen=True, slots=True)
class StatePurpose:
    """One kind of signed, single-use connect `state`: its audience and its key label.

    The OAuth providers below are four of them; WhatsApp's Embedded Signup
    (`whatsapp/signup.py`) is a fifth, which is why this is not private to OAuth.
    """

    kind: str
    #: What the client is told the connection is for, in their words.
    label: str
    audience: str
    kdf_info: bytes
    ttl: timedelta = STATE_TTL


_Provider = StatePurpose


_PROVIDERS: Final[dict[OAuthKind, _Provider]] = {
    "google_calendar": _Provider(
        "google_calendar",
        "Google Calendar",
        "whyb:google-calendar-oauth-state",
        b"whyb:google-calendar-oauth-state:v1",
    ),
    "google_sheets": _Provider(
        "google_sheets",
        "Google Sheets",
        "whyb:google-sheets-oauth-state",
        b"whyb:google-sheets-oauth-state:v1",
    ),
    "zoho_crm": _Provider(
        "zoho_crm", "Zoho CRM", "whyb:zoho-crm-oauth-state", b"whyb:zoho-crm-oauth-state:v1"
    ),
    "hubspot": _Provider(
        "hubspot", "HubSpot", "whyb:hubspot-oauth-state", b"whyb:hubspot-oauth-state:v1"
    ),
}


def _client(kind: OAuthKind) -> tuple[str | None, str | None, str | None]:
    s = get_settings()
    if kind in GOOGLE_KINDS:
        client_id, secret, redirect = (
            s.google_oauth_client_id,
            s.google_oauth_client_secret,
            s.google_oauth_redirect_uri,
        )
    elif kind == "zoho_crm":
        client_id, secret, redirect = (
            s.zoho_oauth_client_id,
            s.zoho_oauth_client_secret,
            s.zoho_oauth_redirect_uri,
        )
    else:
        client_id, secret, redirect = (
            s.hubspot_oauth_client_id,
            s.hubspot_oauth_client_secret,
            s.hubspot_oauth_redirect_uri,
        )
    # The callback page is served on the client console only (D-732).
    return client_id, secret, client_console_redirect(redirect)


def configured(kind: OAuthKind) -> bool:
    """Whether the platform's app for this vendor exists. False disables its connect path."""
    return all(_client(kind))


def unavailable(kind: OAuthKind) -> ProblemError:
    """The client sentence when the platform app is not registered yet, and the operator's
    half in a log line naming which setting is missing."""
    names = {
        "google_calendar": "GOOGLE_OAUTH",
        "google_sheets": "GOOGLE_OAUTH",
        "zoho_crm": "ZOHO_OAUTH",
        "hubspot": "HUBSPOT_OAUTH",
    }[kind]
    missing = [
        f"{names}_{part}"
        for part, value in zip(
            ("CLIENT_ID", "CLIENT_SECRET", "REDIRECT_URI"), _client(kind), strict=True
        )
        if not value
    ]
    log.warning("oauth_app_not_configured", extra={"kind": kind, "missing": ",".join(missing)})
    label = _PROVIDERS[kind].label
    return ProblemError(
        kind="business_rule",
        code=f"{kind}_not_configured",
        title=f"Connecting {label} is not switched on yet",
        detail=(
            f"WHYB Voice's link to {label} has not been set up on our side yet, so it cannot "
            "be connected. Nothing else about your agents is affected."
        ),
        remediation=(
            f"There is nothing for you to set up. Ask your WHYB Voice team when {label} will "
            "be ready — quote the reference on this message."
        ),
    )


def require_configured(kind: OAuthKind) -> None:
    if not configured(kind):
        raise unavailable(kind)


# --- the state -------------------------------------------------------------------------


def _purpose_key(purpose: StatePurpose) -> bytes:
    """A purpose-separated subkey of `IMPERSONATION_GRANT_SECRET` (HKDF-Expand, one block),
    per purpose: the derivation `copilot/write_tools._signing_key` argues for."""
    settings = get_settings()
    parent = resolve_hmac_key(
        settings.impersonation_grant_secret,
        env_var="IMPERSONATION_GRANT_SECRET",
        purpose=f"{purpose.label} OAuth state",
        code="oauth_state_not_configured",
        title="Connecting accounts is not available",
        local_fallback=f"whyb-local-dev-impersonation-grant-key:{settings.app_env}",
        app_env=settings.app_env,
    )
    return hmac.new(parent, purpose.kdf_info + b"\x01", hashlib.sha256).digest()


def mint_purpose_state(
    purpose: StatePurpose, *, tenant_id: UUID, user_id: UUID, now: datetime | None = None
) -> str:
    """The `state` for one connect round trip, bound to the purpose, account and person."""
    at = now or datetime.now(UTC)
    claims = {
        "aud": purpose.audience,
        "sub": str(tenant_id),
        "act": str(user_id),
        "jti": str(uuid7()),
        "iat": int(at.timestamp()),
        "exp": int((at + purpose.ttl).timestamp()),
    }
    return jwt.encode(claims, _purpose_key(purpose), algorithm=_STATE_ALGORITHM)


def verify_purpose_state(
    purpose: StatePurpose, raw: str, *, tenant_id: UUID, user_id: UUID, refusal: ProblemError
) -> str:
    """Refuse a `state` this deployment did not mint for this purpose, account and person.
    Returns its `jti`, which `spend_purpose_state` then consumes."""
    try:
        claims = jwt.decode(
            raw,
            _purpose_key(purpose),
            algorithms=[_STATE_ALGORITHM],
            audience=purpose.audience,
            options={"require": list(_STATE_REQUIRED_CLAIMS)},
        )
    except jwt.PyJWTError as exc:
        log.info("oauth_state_rejected", extra={"kind": purpose.kind, "error": type(exc).__name__})
        raise refusal from exc
    if claims.get("sub") != str(tenant_id) or claims.get("act") != str(user_id):
        log.warning("oauth_state_mismatch", extra={"kind": purpose.kind})
        raise refusal
    return str(claims["jti"])


async def spend_purpose_state(purpose: StatePurpose, jti: str, *, refusal: ProblemError) -> None:
    """A `state` answers ONE callback (RFC 9700 §4.7.1: a one-time CSRF token).

    The signature and expiry bound it to this person for its lifetime; this makes a second
    redemption inside it — a replayed callback URL from a log, a history entry or a
    shoulder — a refusal before any code is exchanged. Fails CLOSED: with Redis down a
    connection cannot be completed, and starting it again is the remedy.
    """
    from apps.api.core.redis import get_redis

    key = f"oauth:state:{purpose.kind}:{jti}"
    ttl = int(purpose.ttl.total_seconds()) + 60
    try:
        first = await get_redis().set(key, "1", nx=True, ex=ttl)
    except Exception as exc:
        log.warning("oauth_state_guard_unavailable", extra={"kind": purpose.kind})
        raise refusal from exc
    if not first:
        log.warning("oauth_state_replayed", extra={"kind": purpose.kind})
        raise refusal


def mint_state(
    kind: OAuthKind, *, tenant_id: UUID, user_id: UUID, now: datetime | None = None
) -> str:
    """The `state` for one consent round trip, bound to the provider, account and person."""
    return mint_purpose_state(_PROVIDERS[kind], tenant_id=tenant_id, user_id=user_id, now=now)


def verify_state(
    kind: OAuthKind, raw: str, *, tenant_id: UUID, user_id: UUID, refusal: ProblemError
) -> str:
    """Refuse a `state` this deployment did not mint for this provider, account and person.
    Returns its `jti`, which `spend_state` then consumes."""
    return verify_purpose_state(
        _PROVIDERS[kind], raw, tenant_id=tenant_id, user_id=user_id, refusal=refusal
    )


async def spend_state(kind: OAuthKind, jti: str, *, refusal: ProblemError) -> None:
    await spend_purpose_state(_PROVIDERS[kind], jti, refusal=refusal)


def state_refused(kind: OAuthKind) -> ProblemError:
    label = _PROVIDERS[kind].label
    return ProblemError(
        kind="permission",
        code="oauth_state_invalid",
        title=f"This {label} connection was not started here",
        detail=(
            f"The connection request did not come from a {label} connection you started in "
            "this account, or it has expired."
        ),
        remediation="Start the connection again from the Integrations screen.",
    )


# --- the three legs --------------------------------------------------------------------


def authorize_url(kind: OAuthKind, *, state: str, login_hint: str | None = None) -> str:
    """The consent URL a client is sent to.

    For Google, `login_hint` is the address the person signed in to WHYB Voice with, so
    Google offers that same account, and `include_granted_scopes` keeps whatever that
    account already granted us: Calendar and Sheets end up on ONE Google account, asked
    for only when each is connected.
    """
    require_configured(kind)
    client_id, _, redirect = _client(kind)
    if kind in GOOGLE_KINDS:
        scopes = GOOGLE_CALENDAR_SCOPES if kind == "google_calendar" else GOOGLE_SHEETS_SCOPES
        params = {
            "client_id": client_id or "",
            "redirect_uri": redirect or "",
            "response_type": "code",
            "scope": " ".join(scopes),
            "access_type": "offline",
            # `select_account` shows every Google account signed in on the device instead of
            # quietly taking the default one; `consent` is what returns a refresh token. The
            # parameter is a space-delimited list (developers.google.com/identity/protocols/
            # oauth2/web-server, "prompt").
            "prompt": "select_account consent",
            "include_granted_scopes": "true",
            "state": state,
        }
        if login_hint:
            params["login_hint"] = login_hint
        return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"
    if kind == "zoho_crm":
        params = {
            "scope": ",".join(ZOHO_SCOPES),
            "client_id": client_id or "",
            "response_type": "code",
            "access_type": "offline",
            "redirect_uri": redirect or "",
            "prompt": "consent",
            "state": state,
        }
        return f"{_zoho_accounts_base()}/oauth/v2/auth?{urlencode(params)}"
    params = {
        "client_id": client_id or "",
        "redirect_uri": redirect or "",
        "scope": " ".join(HUBSPOT_SCOPES),
        "state": state,
    }
    return f"{HUBSPOT_AUTH_URL}?{urlencode(params)}"


def _zoho_accounts_base() -> str:
    base = get_settings().zoho_accounts_url.strip().rstrip("/")
    return zoho_accounts_server(base) or "https://accounts.zoho.in"


def zoho_accounts_server(raw: str | None) -> str | None:
    """`https://<host>` when `raw` names one of Zoho's accounts servers, else None."""
    if not raw:
        return None
    parts = urlsplit(raw.strip())
    if parts.scheme != "https" or (parts.hostname or "") not in ZOHO_ACCOUNTS_HOSTS:
        return None
    if parts.port is not None or parts.username or parts.password:
        return None
    return f"https://{parts.hostname}"


def _token_url(kind: OAuthKind, accounts_server: str | None) -> str:
    if kind in GOOGLE_KINDS:
        return GOOGLE_TOKEN_URL
    if kind == "hubspot":
        return HUBSPOT_TOKEN_URL
    server = zoho_accounts_server(accounts_server) or _zoho_accounts_base()
    return f"{server}/oauth/v2/token"


def exchange_request(
    kind: OAuthKind, *, code: str, accounts_server: str | None = None
) -> PreparedRequest:
    """Exchange the authorization code for tokens."""
    require_configured(kind)
    client_id, secret, redirect = _client(kind)
    return PreparedRequest(
        method="POST",
        url=_token_url(kind, accounts_server),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        form_body={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": client_id or "",
            "client_secret": secret or "",
            "redirect_uri": redirect or "",
        },
    )


def refresh_request(
    kind: OAuthKind, *, refresh_token: str, accounts_server: str | None = None
) -> PreparedRequest:
    """Mint a fresh access token from a stored refresh token."""
    require_configured(kind)
    client_id, secret, redirect = _client(kind)
    form = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": client_id or "",
        "client_secret": secret or "",
    }
    if kind == "hubspot":
        # The quickstart's refresh carries the redirect URI as well.
        form["redirect_uri"] = redirect or ""
    return PreparedRequest(
        method="POST",
        url=_token_url(kind, accounts_server),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        form_body=form,
    )


RefreshOutcome = Literal["ok", "busy", "refused"]

#: The `error` values of a 200 token answer that mean the grant itself is gone: the
#: RFC 6749 §5.2 codes, and Zoho's `invalid_code` for a revoked or unknown refresh token.
_GRANT_GONE: Final = frozenset(
    {"invalid_code", "invalid_grant", "invalid_client", "unauthorized_client", "invalid_token"}
)


def refresh_outcome(status_code: int, body: object) -> RefreshOutcome:
    """What a token endpoint's answer says about the connection.

    `busy` (429, 5xx, or a 200 whose `error` is not one that ends the grant, which is how
    Zoho is reported to answer a refresh over its rate) is retried and never sends the
    client to reconnect; `refused` is the grant gone, and the client must reconnect."""
    if status_code == 429 or status_code >= 500:
        return "busy"
    if status_code != 200 or not isinstance(body, dict):
        return "refused"
    if body.get("access_token"):
        return "ok"
    error = str(body.get("error") or "").strip().lower()
    return "busy" if error and error not in _GRANT_GONE else "refused"


def granted_scopes(body: dict[str, object]) -> str:
    """The scopes a token answer names, as one space-separated string: Google and Zoho send
    `scope` as a string, HubSpot `scopes` as a list."""
    raw = body.get("scope") or body.get("scopes") or ""
    if isinstance(raw, list):
        return " ".join(str(s) for s in raw)
    return str(raw)


def revoke_request(
    kind: OAuthKind, *, refresh_token: str, accounts_server: str | None = None
) -> PreparedRequest | None:
    """The vendor call that withdraws our access."""
    if not configured(kind):
        return None
    if kind in GOOGLE_KINDS:
        return PreparedRequest(
            method="POST",
            url=GOOGLE_REVOKE_URL,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            form_body={"token": refresh_token},
        )
    if kind == "zoho_crm":
        client_id, secret, _ = _client(kind)
        basic = base64.b64encode(f"{client_id}:{secret}".encode()).decode()
        server = zoho_accounts_server(accounts_server) or _zoho_accounts_base()
        return PreparedRequest(
            method="POST",
            url=f"{server}/oauth/v2/revoke/token",
            headers={
                "Authorization": f"Basic {basic}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            form_body={"token": refresh_token, "token_type": "refresh_token"},
        )
    client_id, secret, _ = _client(kind)
    return PreparedRequest(
        method="POST",
        url=HUBSPOT_REVOKE_URL,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        form_body={
            "client_id": client_id or "",
            "client_secret": secret or "",
            "token": refresh_token,
            "token_type_hint": "refresh_token",
        },
    )


def label(kind: OAuthKind) -> str:
    return _PROVIDERS[kind].label


__all__ = [
    "GOOGLE_CALENDAR_SCOPES",
    "GOOGLE_KINDS",
    "GOOGLE_SHEETS_SCOPES",
    "HUBSPOT_SCOPES",
    "OAUTH_KINDS",
    "STATE_TTL",
    "ZOHO_ACCOUNTS_HOSTS",
    "ZOHO_SCOPES",
    "OAuthKind",
    "RefreshOutcome",
    "StatePurpose",
    "authorize_url",
    "configured",
    "exchange_request",
    "granted_scopes",
    "label",
    "mint_purpose_state",
    "mint_state",
    "refresh_outcome",
    "refresh_request",
    "require_configured",
    "revoke_request",
    "spend_purpose_state",
    "spend_state",
    "state_refused",
    "unavailable",
    "verify_purpose_state",
    "verify_state",
    "zoho_accounts_server",
]

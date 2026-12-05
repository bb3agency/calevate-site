"""ThinnestAI custom actions and live calls over REST: the one place their shapes are read.

Every fact cites the hash-pinned snapshot `thinnest-findings/mirror/snapshots/2026-10-07/
pages/` (VERIFIED-VENDOR-DOCS), abbreviated `snap:` below:

* `POST /agents/{id}/actions` creates an action SWITCHED OFF; sending `enabled` is refused
  (snap:api-reference/actions/create-action.md:7). `name` matches `^[a-z][a-z0-9_]{2,39}$`
  (:412), `description` is at least 10 characters (:418), `headers` are up to 10, sealed on
  arrival and never returned — only `headerNames` (:457, :7).
* `PATCH /agents/{id}/actions/{actionId}` changes any field or `enabled`; leaving `headers`
  out keeps the saved ones and sending any replaces the whole set
  (snap:api-reference/actions/update-action.md:7).
* `GET /agents/{id}/actions` pages with `limit`/`cursor` and answers `{items, nextCursor}`
  (snap:api-reference/actions/list-actions.md:15-16, :133-147).
* `POST …/actions/{actionId}/test` makes the call once, for real, also while the action is
  off; a failed call is still `200` with `ok: false` (snap:api-reference/actions/
  test-action.md:7, :99-118).
* A 429 carries `Retry-After` (snap:api-reference/actions/create-action.md:614-616); the
  shared ladder in `vendor_http` honours it.
* `GET /calls?agent=&status=connected` lists the agent's live calls, each with `direction`
  and `phone`, "the customer's number" (snap:api-reference/calls/list-calls.md:262, :277,
  :494-504).

What crosses out of this module is OURS: `VendorAction` and `LiveCall` carry ids, our own
url and the customer's number for matching — never a vendor error sentence.

WHICH CALL. Placeholders with a dot are filled by the platform, never the model, so a caller
cannot talk the agent into a different value: `{{call.id}}` is the id `GET /calls` lists,
and every action call also carries an `X-Call-Id` header
(snapshots/2026-10-08/pages/agent/custom-api.md:84-119; api-reference/actions/
create-action.md:7). Every body of ours carries `{{call.id}}` as `call_id`, and the receiver
reads the call itself with `GET /calls/{id}` (`call`).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Final
from urllib.parse import quote

import httpx
from calevate_shared.engine_scope import raw_of, scope_of, scoped_handle

from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.engine.capabilities import NO_CREDENTIALS_REASON, engine_not_configured
from apps.api.engine.thinnest import (
    AUTH_HEADER,
    AUTH_SCHEME,
    BASE_URL,
    DELIVERED_AT_HEADER,
    SIGNATURE_HEADER,
    wire_str,
)
from apps.api.engine.thinnest_workspace import workspace_headers
from apps.api.engine.vendor_http import (
    REQUEST_TIMEOUT_S,
    EngineRejectedError,
    unreadable_answer,
    vendor_request,
)

log = get_logger(__name__)

ENGINE: Final = "thinnest"

#: The header our actions carry. The vendor's own guide names it (agent/custom-api.md:131,
#: guides/order-status.md:24); the value is ours and per agent.
SECRET_HEADER: Final = "X-Agent-Secret"

_PAGE_SIZE: Final = 100
_MAX_PAGES: Final = 5

#: The body field naming the call an action was made on, and the platform placeholder that
#: fills it (agent/custom-api.md:90-96). Not a declared parameter: the model never sees it.
CALL_ID_FIELD: Final = "call_id"
CALL_ID_PLACEHOLDER: Final = "{{call.id}}"
#: The header the platform sends with every action call naming the same call (:116-119).
CALL_ID_HEADER: Final = "X-Call-Id"


@dataclass(frozen=True, slots=True)
class ActionParam:
    name: str
    description: str
    required: bool


@dataclass(frozen=True, slots=True)
class ActionDefinition:
    """One action as we want it to exist at the vendor. The platform's own actions carry
    platform text only; a client's (D-700) carries their description, which
    `reliability/engine_actions.client_definitions` ends with platform text."""

    name: str
    description: str
    url: str
    parameters: tuple[ActionParam, ...]
    #: What the agent says while the action runs, on calls (`speakBefore`, at most 200
    #: characters, snap:api-reference/actions/create-action.md `CreateHttpActionRequest`).
    #: Sent only when set, so the platform's own actions keep the wire they always had.
    speak_before: str | None = None
    #: A client's action (D-700): its `speakBefore` is always sent, null included, so
    #: clearing the line in Calevate clears it at the vendor rather than leaving it held.
    client: bool = False

    def body_template(self) -> str:
        """A JSON object of every parameter, each placeholder QUOTED, as the vendor requires
        (snap:api-reference/actions/create-action.md:201-209), plus the call it was made on."""
        return json.dumps(
            {
                CALL_ID_FIELD: CALL_ID_PLACEHOLDER,
                **{p.name: "{{" + p.name + "}}" for p in self.parameters},
            }
        )

    def wire(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "method": "POST",
            "url": self.url,
            "parameters": [
                {"name": p.name, "description": p.description, "required": p.required}
                for p in self.parameters
            ],
            "bodyTemplate": self.body_template(),
            **({"speakBefore": self.speak_before} if self.speak_before or self.client else {}),
        }


#: The vendor's rules for an action, from `CreateHttpActionRequest` and
#: `HttpActionParameter` (snap:api-reference/actions/create-action.md, re-read live
#: 10 Oct 2026). Checked before the request, because the vendor's 400 names only the
#: class (`validation_failed`) on the screen and an owner cannot act on that.
_ACTION_NAME_RE: Final = re.compile(r"^[a-z][a-z0-9_]{2,39}$")
_PLACEHOLDER_RE: Final = re.compile(r"\{\{\s*([^{}\s]+)\s*\}\}")
#: Dotted placeholders the platform fills itself; any other dotted one is refused.
_PLATFORM_PLACEHOLDERS: Final = frozenset(
    {
        "call.id",
        "call.from",
        "call.to",
        "call.direction",
        "conversation.id",
        "contact.id",
        "contact.phone",
        "agent.id",
        "workspace.id",
    }
)
_MIN_DESCRIPTION: Final = 10
_MAX_URL: Final = 2048
_MAX_PARAMS: Final = 20
_MAX_BODY: Final = 8000
_MAX_SPOKEN: Final = 200
#: The agent's built-in tool ids (snapshots/2026-10-08/pages/api-reference/tools/
#: list-built-in-tools.md:672-680) and the reserved names (agent/custom-api.md:123-124).
#: On 10 Oct 2026 the vendor refused one of our action names as "one of the agent's
#: built-in tools" without saying which, and none of ours equalled an id here, so its
#: comparison is looser than equality and is not documented. Comparing with underscores
#: removed catches the one near match we had (`schedule_call_back` / `schedule_callback`).
BUILT_IN_TOOL_NAMES: Final = frozenset(
    {
        "search_knowledge",
        "capture_lead",
        "escalate_to_human",
        "schedule_callback",
        "call_them_now",
        "send_whatsapp",
        "send_sms",
        "reply_by_email",
        "send_media",
        "send_link",
    }
)


def _squashed(name: str) -> str:
    return name.replace("_", "")


_BUILT_IN_SQUASHED: Final = frozenset(_squashed(n) for n in BUILT_IN_TOOL_NAMES)


def clashes_with_built_in(name: str) -> bool:
    """Whether the vendor would read `name` as one of the agent's built-in tools."""
    return _squashed(name) in _BUILT_IN_SQUASHED


def action_problems(definition: ActionDefinition, *, has_built_ins: bool = True) -> list[str]:
    """Every documented rule `definition` breaks, as sentences an owner can act on.
    `has_built_ins` is False for an engine whose agents have no tools but ours, where
    `search_knowledge` is our own action and not a clash."""
    problems: list[str] = []
    if not _ACTION_NAME_RE.match(definition.name):
        problems.append(
            "its name must be 3 to 40 lower-case letters, numbers or underscores, "
            "starting with a letter"
        )
    elif has_built_ins and clashes_with_built_in(definition.name):
        problems.append(f"its name '{definition.name}' is taken by one of the agent's own tools")
    if len(definition.description.strip()) < _MIN_DESCRIPTION:
        problems.append("its description must say in a sentence when to use it")
    if not definition.url.startswith("https://") or len(definition.url) > _MAX_URL:
        problems.append("its address must be a secure https:// address")
    if len(definition.parameters) > _MAX_PARAMS:
        problems.append(f"it may take at most {_MAX_PARAMS} values from the conversation")
    names = [p.name for p in definition.parameters]
    if len(set(names)) != len(names):
        problems.append("two of its values have the same name")
    for param in definition.parameters:
        if not _ACTION_NAME_RE.match(param.name):
            problems.append(
                f"the value '{param.name}' needs a name of 3 to 40 lower-case letters, "
                "numbers or underscores, starting with a letter"
            )
        if not param.description.strip():
            problems.append(f"the value '{param.name}' needs a description")
    body = definition.body_template()
    if len(body) > _MAX_BODY:
        problems.append("the values it sends are too long together")
    for placeholder in _PLACEHOLDER_RE.findall(definition.url + body):
        if "." in placeholder:
            if placeholder not in _PLATFORM_PLACEHOLDERS:
                problems.append(f"'{{{{{placeholder}}}}}' is not something the call can fill")
        elif placeholder not in names:
            problems.append(f"'{{{{{placeholder}}}}}' has no value of that name")
    if definition.speak_before and len(definition.speak_before) > _MAX_SPOKEN:
        problems.append(f"what it says while it runs must be at most {_MAX_SPOKEN} characters")
    return problems


def assert_action_acceptable(definition: ActionDefinition, *, has_built_ins: bool = True) -> None:
    """Refuse, in words, an action the calling system would reject."""
    problems = action_problems(definition, has_built_ins=has_built_ins)
    if problems:
        raise ProblemError(
            kind="validation",
            code="engine_action_invalid",
            title="An action cannot be added to the calling system",
            detail=f"The action '{definition.name}' cannot be added: " + "; ".join(problems) + ".",
            remediation="Fix the action on the agent's Actions screen, then switch it on again.",
        )


@dataclass(frozen=True, slots=True)
class VendorAction:
    action_id: str
    name: str
    description: str
    method: str
    url: str
    parameters: tuple[ActionParam, ...]
    body_template: str | None
    header_names: frozenset[str]
    enabled: bool
    speak_before: str | None = None
    #: The value of our header, on an engine that returns it (ThinnestAI never does), so a
    #: secret that is not the one we hold is seen rather than assumed.
    secret: str | None = field(default=None, repr=False)

    def matches(self, wanted: ActionDefinition) -> bool:
        """Does the vendor hold exactly what we would send, our header included?"""
        return (
            self.description == wanted.description
            and self.method.upper() == "POST"
            and self.url == wanted.url
            and self.parameters == wanted.parameters
            and _same_json(self.body_template, wanted.body_template())
            and (self.speak_before or None) == (wanted.speak_before or None)
            and SECRET_HEADER.lower() in {h.lower() for h in self.header_names}
        )


@dataclass(frozen=True, slots=True)
class LiveCall:
    """One call as the vendor describes it (`GET /calls/{id}`)."""

    engine_call_id: str
    direction: str | None
    #: The customer's number as the vendor prints it (no `+`, list-calls.md:504-505).
    phone: str | None
    #: Our `reference` on a call we placed — our `calls.id` (`ThinnestEngine.start_outbound_call`).
    reference: str | None
    #: The vendor agent that is on the call.
    agent_ref: str | None = None
    #: The vendor's status word: `ringing` or `connected` while it is live.
    status: str | None = None

    @property
    def live(self) -> bool:
        return self.status in ("ringing", "connected")


@dataclass(frozen=True, slots=True)
class ActionTestResult:
    ok: bool
    status: int


def _same_json(held: str | None, wanted: str) -> bool:
    if held is None:
        return False
    try:
        return bool(json.loads(held) == json.loads(wanted))
    except ValueError:
        return False


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _bad(detail: str) -> ProblemError:
    return unreadable_answer(detail)


def _param(row: Any) -> ActionParam | None:
    if not isinstance(row, dict) or wire_str(row.get("name")) is None:
        return None
    return ActionParam(
        name=str(row["name"]),
        description=_text(row.get("description")),
        required=row.get("required") is True,
    )


def _action(row: dict[str, Any]) -> VendorAction:
    action_id = wire_str(row.get("id"))
    name = wire_str(row.get("name"))
    if action_id is None or name is None:
        raise _bad("/actions returned an action without an id or name")
    params = tuple(p for p in (_param(r) for r in row.get("parameters") or ()) if p is not None)
    headers = row.get("headerNames")
    return VendorAction(
        action_id=action_id,
        name=name,
        description=_text(row.get("description")),
        method=wire_str(row.get("method")) or "GET",
        url=wire_str(row.get("url")) or "",
        parameters=params,
        body_template=row.get("bodyTemplate") if isinstance(row.get("bodyTemplate"), str) else None,
        header_names=frozenset(h for h in headers if isinstance(h, str))
        if isinstance(headers, list)
        else frozenset(),
        # Absent is read as off: the converge then switches it on, which is harmless.
        enabled=row.get("enabled") is True,
        speak_before=wire_str(row.get("speakBefore")),
    )


@dataclass(frozen=True, slots=True)
class CallStartLookup:
    """A caller-lookup request in our terms (D-716): the vendor agent it names, whether it
    is one we answer (an inbound phone or WhatsApp call about to be answered), and the
    number the call claims to come from."""

    agent_id: str | None
    answerable: bool
    caller: str | None
    #: The call it is about; a repeat of the request carries the same one.
    call_id: str | None = None


def parse_call_start(raw: bytes) -> CallStartLookup | None:
    """`{event: "call.started", callId, surface, agentId, from, to, direction, contact,
    sentAt}` (docs.thinnest.ai channels/voice "Who-is-calling lookup", read 10 Oct 2026),
    or None when the body is not a JSON object. `contact` is not read: what we answer comes
    from our own records."""
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    caller = data.get("from")
    return CallStartLookup(
        agent_id=wire_str(data.get("agentId")),
        answerable=data.get("event") == "call.started"
        and data.get("direction") == "inbound"
        and data.get("surface") in ("phone", "whatsapp"),
        caller=caller if isinstance(caller, str) else None,
        call_id=wire_str(data.get("callId")),
    )


class ThinnestActions:
    """`/agents/{id}/actions` CRUD plus the live-call list. Tests hand in a mock transport."""

    def __init__(
        self,
        *,
        api_key: str | None,
        base_url: str = BASE_URL,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url
        self._client = client

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            if not self._api_key:
                raise engine_not_configured(f"{NO_CREDENTIALS_REASON}:{ENGINE}")
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=REQUEST_TIMEOUT_S,
                headers={AUTH_HEADER: f"{AUTH_SCHEME} {self._api_key}"},
            )
        return self._client

    async def _request(
        self, method: str, path: str, *, route: str, agent_ref: str, **kwargs: Any
    ) -> dict[str, Any]:
        """`path` names `{agent}` where the vendor agent id goes. The request acts in the
        agent's own workspace, read from its handle (D-693)."""
        return await vendor_request(
            self._http(),
            method,
            path.replace("{agent}", raw_of(agent_ref)),
            engine=ENGINE,
            route=route,
            headers=workspace_headers(method, route, scope_of(agent_ref)),
            **kwargs,
        )

    async def list_actions(self, agent_ref: str) -> list[VendorAction]:
        """Every action on the agent. Refuses rather than answering a partial list: a
        converge over a partial list would create a second action under a name we hold."""
        actions: list[VendorAction] = []
        cursor: str | None = None
        for _ in range(_MAX_PAGES):
            params: dict[str, Any] = {"limit": _PAGE_SIZE}
            if cursor:
                params["cursor"] = cursor
            page = await self._request(
                "GET",
                "/agents/{agent}/actions",
                route="/agents/{id}/actions",
                agent_ref=agent_ref,
                params=params,
            )
            rows = page.get("items")
            if not isinstance(rows, list):
                raise _bad("/actions returned a list without `items`")
            actions.extend(_action(r) for r in rows if isinstance(r, dict))
            cursor = wire_str(page.get("nextCursor"))
            if cursor is None:
                return actions
        raise _bad(f"/actions listed more than {_MAX_PAGES} pages")

    async def create(
        self, agent_ref: str, definition: ActionDefinition, *, secret: str
    ) -> VendorAction:
        assert_action_acceptable(definition)
        try:
            created = await self._request(
                "POST",
                "/agents/{agent}/actions",
                route="/agents/{id}/actions",
                agent_ref=agent_ref,
                json={**definition.wire(), "headers": {SECRET_HEADER: secret}},
            )
        except ProblemError:
            # The vendor's refusal does not say which action it was about; this line does.
            log.warning("engine_action_create_refused", extra={"action_name": definition.name})
            raise
        return _action(created)

    async def update(
        self,
        agent_ref: str,
        action_id: str,
        *,
        definition: ActionDefinition | None = None,
        secret: str | None = None,
        enabled: bool | None = None,
    ) -> VendorAction:
        if definition is not None:
            assert_action_acceptable(definition)
        body: dict[str, Any] = dict(definition.wire()) if definition is not None else {}
        if secret is not None:
            body["headers"] = {SECRET_HEADER: secret}
        if enabled is not None:
            body["enabled"] = enabled
        return _action(
            await self._request(
                "PATCH",
                f"/agents/{{agent}}/actions/{action_id}",
                route="/agents/{id}/actions/{actionId}",
                agent_ref=agent_ref,
                json=body,
            )
        )

    async def delete(self, agent_ref: str, action_id: str) -> None:
        await self._request(
            "DELETE",
            f"/agents/{{agent}}/actions/{action_id}",
            route="/agents/{id}/actions/{actionId}",
            agent_ref=agent_ref,
            absent_is_success=True,
        )

    async def test(
        self, agent_ref: str, action_id: str, arguments: dict[str, str]
    ) -> ActionTestResult:
        """One real call through the vendor to our endpoint. A failed call is `ok: false`."""
        data = await self._request(
            "POST",
            f"/agents/{{agent}}/actions/{action_id}/test",
            route="/agents/{id}/actions/{actionId}/test",
            agent_ref=agent_ref,
            json={"arguments": arguments},
        )
        status = data.get("status")
        return ActionTestResult(
            ok=data.get("ok") is True, status=status if isinstance(status, int) else 0
        )

    async def has_live_call(self, agent_ref: str) -> bool:
        """Is any call connected on this agent right now? `GET /calls?agent=&status=connected`
        (snap:api-reference/calls/list-calls.md:262, :277), one row is enough."""
        page = await self._request(
            "GET",
            "/calls",
            route="/calls",
            agent_ref=agent_ref,
            params={"agent": raw_of(agent_ref), "status": "connected", "limit": 1},
        )
        rows = page.get("items")
        return isinstance(rows, list) and any(isinstance(row, dict) for row in rows)

    async def call(self, agent_ref: str, call_id: str) -> LiveCall | None:
        """`GET /calls/{id}`: the call an action names, or None when the vendor holds no
        such call. `agent` is `{id, name}` and `phone` the customer's number
        (snapshots/2026-10-08/pages/api-reference/calls/get-call.md:7)."""
        row = await self._request(
            "GET",
            f"/calls/{quote(call_id, safe='')}",
            route="/calls/{id}",
            agent_ref=agent_ref,
            absent_is_success=True,
        )
        if wire_str(row.get("id")) is None:
            return None
        agent = row.get("agent")
        workspace = scope_of(agent_ref)
        vendor_agent = wire_str(agent.get("id")) if isinstance(agent, dict) else wire_str(agent)
        return LiveCall(
            engine_call_id=scoped_handle(str(row["id"]), workspace),
            direction=wire_str(row.get("direction")),
            phone=wire_str(row.get("phone")),
            reference=wire_str(row.get("reference")),
            agent_ref=scoped_handle(vendor_agent, workspace) if vendor_agent else None,
            status=wire_str(row.get("status")),
        )

    # --- caller lookup (`voice.callStartUrl`, D-716) ------------------------------------
    #
    # docs.thinnest.ai, read 10 Oct 2026 (live; the 8 Oct mirror predates the field):
    # api-reference/agents/update-agent `AgentVoiceInput.callStartUrl` / `callStartSecret`
    # and the 500/503 answers; channels/voice "Who-is-calling lookup". The vendor MINTS the
    # secret and returns it once, as `voice.callStartSecret` on the response to the request
    # that set a new address or sent `callStartSecret: "rotate"`; repeating the same address
    # mints nothing. `503 signing_unavailable` saves nothing.

    async def call_start_url(self, agent_ref: str) -> str | None:
        """The lookup address the agent holds now (`voice.callStartUrl`), or None."""
        agent = await self._request(
            "GET", "/agents/{agent}", route="/agents/{id}", agent_ref=agent_ref
        )
        voice = agent.get("voice")
        return wire_str(voice.get("callStartUrl")) if isinstance(voice, dict) else None

    async def set_call_start(self, agent_ref: str, url: str, *, rotate: bool) -> str | None:
        """Point the agent's lookup at `url` (and mint a new secret when `rotate`). Returns
        the secret the response carries, or None when it carries none."""
        voice: dict[str, Any] = {"callStartUrl": url}
        if rotate:
            voice["callStartSecret"] = "rotate"
        try:
            saved = await self._request(
                "PATCH",
                "/agents/{agent}",
                route="/agents/{id}",
                agent_ref=agent_ref,
                json={"voice": voice},
            )
        except EngineRejectedError as exc:
            if exc.vendor_code == "signing_unavailable":
                raise ProblemError(
                    kind="dependency",
                    code="engine_call_start_signing_unavailable",
                    title="The voice platform cannot sign caller lookups right now",
                    detail="The caller lookup was not switched on; nothing was saved.",
                    remediation="It is retried by the next settings check.",
                ) from exc
            raise
        held = saved.get("voice")
        if not isinstance(held, dict):
            return None
        if wire_str(held.get("callStartUrl")) != url:
            raise _bad("the agent did not save the caller lookup address")
        return wire_str(held.get("callStartSecret"))


_DEFAULT: ThinnestActions | None = None


def thinnest_actions() -> ThinnestActions:
    global _DEFAULT
    if _DEFAULT is None:
        cfg = get_settings()
        _DEFAULT = ThinnestActions(api_key=cfg.thinnest_api_key, base_url=cfg.thinnest_api_base_url)
    return _DEFAULT


def set_thinnest_actions(client: ThinnestActions | None) -> None:
    """Test seam: install a client built on a mock transport, or reset to settings."""
    global _DEFAULT
    _DEFAULT = client


__all__ = [
    "CALL_ID_FIELD",
    "CALL_ID_HEADER",
    "CALL_ID_PLACEHOLDER",
    "DELIVERED_AT_HEADER",
    "SECRET_HEADER",
    "SIGNATURE_HEADER",
    "ActionDefinition",
    "ActionParam",
    "ActionTestResult",
    "LiveCall",
    "ThinnestActions",
    "VendorAction",
    "set_thinnest_actions",
    "thinnest_actions",
]

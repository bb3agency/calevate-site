"""Our in-call tools on Bolna, and the live call a tool request is about (D-1097).

A tool on Bolna is part of the agent's document, in two halves: what the model reads
(`api_tools.tools`) and the request Bolna makes (`api_tools.tools_params`), and an agent has
two documents, the version that answers and the one that places (`bolna.PLACED_VERSION`). So
every change here is one locked read, change and write of both (`BolnaEngine.edit_tools`).

Paths below are under `bolna-findings/snapshots/2026-12-02/pages/docs/`; "source" is
`github.com/bolna-ai/bolna@dd8c71d`, the engine Bolna runs agents on.

* **The call a request is about** is a value Bolna corrects. The model is asked for
  `execution_id`, reads it from the prompt, and the engine overwrites whatever it sent with
  the running call's own id (source, `TaskManager.__execute_function_call`). The receiver
  trusts it no further than that: it reads the call back and requires it to be live on this
  agent.
* **Values are filled as `{"$var": name}`**, not `"%(name)s"`. The second form pastes the value
  into JSON text, so a caller's own words with a quotation mark in them, or an optional value
  the model left out, break the request and the tool does nothing (source,
  `helpers/function_calling_helpers.prepare_api_request`). The first fills the value as it is.
* **No filler of Bolna's.** A tool with no line of its own is announced in English on every
  call (source, `compute_function_pre_call_message`), so a tool that should be silent carries a
  line that is empty.
* **Some names mean something to the engine** (`book_appointment…` answers that the host is
  not available), so a client's action of that name is sent under another.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import httpx
from whyb_shared.engine_scope import named_handle, vendor_id

from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.engine.bolna import EXECUTION_VARIABLE, BolnaEngine, held_tools
from apps.api.engine.in_call_actions import (
    CALL_ID_FIELD,
    SECRET_HEADER,
    ActionDefinition,
    ActionParam,
    ActionTestResult,
    LiveCall,
    VendorAction,
)
from apps.api.engine.vendor_http import REQUEST_TIMEOUT_S

log = get_logger(__name__)

TOOL_KEY: Final = "custom_task"
#: What the dashboard puts before a custom tool's name; a model may use either
#: (source, `CUSTOM_TOOL_PREFIX`).
_VENDOR_PREFIX: Final = "custom_task_"
#: The starts of a name the engine acts on itself (source, `TaskManager`).
_RESERVED: Final = (
    "transfer_call",
    "end_call",
    "check_availability_of_slots",
    "book_appointment",
    "switch_language",
    "web_search",
)
_OUR_PREFIX: Final = "our_"
#: The longest a call of ours runs is an hour; a live one started inside this.
_LIVE_WINDOW: Final = timedelta(hours=2)
#: Bolna's words for a call that has not ended. `queued` and `scheduled` are calls nobody is on.
_LIVE: Final[dict[str, str]] = {
    "initiated": "ringing",
    "ringing": "ringing",
    "in-progress": "connected",
}


def wire_name(name: str) -> str:
    return f"{_OUR_PREFIX}{name}" if name.startswith(_RESERVED) else name


def our_name(held: str) -> str:
    """The name we gave a tool, from the one the agent's document holds."""
    bare = held.removeprefix(_VENDOR_PREFIX)
    plain = bare.removeprefix(_OUR_PREFIX)
    return plain if bare != plain and plain.startswith(_RESERVED) else bare


def _filled(names: Sequence[str]) -> dict[str, dict[str, str]]:
    return {name: {"$var": name} for name in names}


def tool_document(
    definition: ActionDefinition, *, secret: str
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """`(name, what the model reads, the request Bolna makes)` for one of our actions."""
    name = wire_name(definition.name)
    said = definition.speak_before or {"en": ""}
    tool = {
        "name": name,
        "key": TOOL_KEY,
        "description": definition.description,
        "pre_call_message": said,
        "parameters": {
            "type": "object",
            "properties": {
                **{
                    p.name: {"type": "string", "description": p.description}
                    for p in definition.parameters
                },
                EXECUTION_VARIABLE: {
                    "type": "string",
                    "description": "The call id written at the end of your instructions.",
                },
            },
            "required": [
                *(p.name for p in definition.parameters if p.required),
                EXECUTION_VARIABLE,
            ],
        },
    }
    request = {
        "method": "POST",
        "url": definition.url,
        "param": {
            CALL_ID_FIELD: {"$var": EXECUTION_VARIABLE},
            **_filled([p.name for p in definition.parameters]),
        },
        "api_token": None,
        "headers": {"Content-Type": "application/json", SECRET_HEADER: secret},
        "pre_call_message": said,
    }
    return name, tool, request


def _mapping(value: Any) -> dict[str, Any]:
    """An object, or one sent as JSON text: the docs show `param` and `headers` both ways."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _vendor_action(tool: Mapping[str, Any], request: Mapping[str, Any]) -> VendorAction:
    name = str(tool.get("name") or "")
    schema = _mapping(tool.get("parameters"))
    required = schema.get("required")
    required = required if isinstance(required, list) else []
    params = tuple(
        ActionParam(
            name=key,
            description=str(_mapping(spec).get("description") or ""),
            required=key in required,
        )
        for key, spec in _mapping(schema.get("properties")).items()
        if key != EXECUTION_VARIABLE
    )
    headers = _mapping(request.get("headers"))
    held = {str(key).lower(): value for key, value in headers.items()}.get(SECRET_HEADER.lower())
    said = request.get("pre_call_message") or tool.get("pre_call_message")
    action = VendorAction(
        action_id=name,
        name=our_name(name),
        description=str(tool.get("description") or ""),
        method=str(request.get("method") or "GET"),
        url=str(request.get("url") or ""),
        parameters=params,
        body_template=None,
        header_names=frozenset(str(key) for key in headers),
        enabled=True,
        speak_before=said if isinstance(said, str) and said.strip() else None,
        secret=held if isinstance(held, str) else None,
    )
    ours = ActionDefinition(action.name, action.description, action.url, params)
    param = _mapping(request.get("param"))
    wanted = {CALL_ID_FIELD: {"$var": EXECUTION_VARIABLE}, **_filled([p.name for p in params])}
    # Compared in our own terms, so `VendorAction.matches` needs to know one template only.
    return replace(
        action, body_template=ours.body_template() if param == wanted else json.dumps(param)
    )


def _tools_of(document: Mapping[str, Any]) -> list[VendorAction]:
    """Our kind of tool only: the hand-over is the publish's own (`bolna.handoff_tool`)."""
    params = _mapping(document.get("tools_params"))
    return [
        _vendor_action(tool, _mapping(params.get(str(tool.get("name")))))
        for tool in document.get("tools") or []
        if isinstance(tool, dict) and tool.get("key") == TOOL_KEY
    ]


def _edited(
    document: Mapping[str, Any],
    *,
    remove: frozenset[str],
    write: Sequence[ActionDefinition],
    secret: str,
) -> dict[str, Any]:
    """`document` with the tools named in `remove` gone and `write` in place, and every other
    tool as it was. `remove` holds names as the document spells them."""
    made = [tool_document(definition, secret=secret) for definition in write]
    replaced = {our_name(name) for name, _tool, _request in made}

    def goes(name: str) -> bool:
        return name in remove or our_name(name) in replaced

    tools = [
        tool
        for tool in document.get("tools") or []
        if isinstance(tool, dict)
        and not (tool.get("key") == TOOL_KEY and goes(str(tool.get("name"))))
    ]
    params = _mapping(document.get("tools_params"))
    kept = {str(tool.get("name")) for tool in tools}
    return {
        "tools": [*tools, *(tool for _name, tool, _request in made)],
        "tools_params": {
            **{key: value for key, value in params.items() if key in kept},
            **{name: request for name, _tool, request in made},
        },
    }


class BolnaActions:
    """`InCallClient` for agents on Bolna. Tests hand in an engine on a mock transport."""

    def __init__(self, engine: BolnaEngine, *, probe: httpx.AsyncClient | None = None) -> None:
        self._engine = engine
        self._probe = probe

    async def list_actions(self, agent_ref: str) -> list[VendorAction]:
        agent = await self._engine.read_agent(vendor_id(agent_ref))
        return _tools_of(held_tools(agent) or {})

    async def apply(
        self,
        agent_ref: str,
        *,
        remove: Sequence[str],
        write: Sequence[ActionDefinition],
        secret: str,
    ) -> None:
        """Every change of one converge as one write of the agent."""
        await self._engine.edit_tools(
            vendor_id(agent_ref),
            lambda held: _edited(held, remove=frozenset(remove), write=write, secret=secret),
        )

    async def _one(self, agent_ref: str, action_id: str) -> VendorAction:
        found = next(
            (a for a in await self.list_actions(agent_ref) if a.action_id == action_id), None
        )
        if found is None:
            raise ProblemError(
                kind="not_found",
                code="engine_action_absent",
                title="The action is no longer on the agent",
                detail="The agent does not hold this action.",
                remediation="Publish the agent again.",
            )
        return found

    async def create(
        self, agent_ref: str, definition: ActionDefinition, *, secret: str
    ) -> VendorAction:
        await self.apply(agent_ref, remove=(), write=(definition,), secret=secret)
        return await self._one(agent_ref, wire_name(definition.name))

    async def update(
        self,
        agent_ref: str,
        action_id: str,
        *,
        definition: ActionDefinition | None = None,
        secret: str | None = None,
        enabled: bool | None = None,
    ) -> VendorAction:
        held = await self._one(agent_ref, action_id)
        if enabled is False:
            # A tool in the document is on; switching one off is taking it out.
            await self.delete(agent_ref, action_id)
            return replace(held, enabled=False)
        if definition is None and secret is None:
            return held
        wanted = definition or ActionDefinition(
            held.name, held.description, held.url, held.parameters, held.speak_before
        )
        key = secret or held.secret
        if key is None:
            raise ProblemError(
                kind="validation",
                code="engine_action_secret_missing",
                title="The action cannot be changed without its secret",
                detail="The secret this agent's actions carry was not given.",
            )
        await self.apply(agent_ref, remove=(action_id,), write=(wanted,), secret=key)
        return await self._one(agent_ref, wire_name(wanted.name))

    async def delete(self, agent_ref: str, action_id: str) -> None:
        await self._engine.edit_tools(
            vendor_id(agent_ref),
            lambda held: _edited(held, remove=frozenset({action_id}), write=(), secret=""),
        )

    async def test(
        self, agent_ref: str, action_id: str, arguments: dict[str, str]
    ) -> ActionTestResult:
        """The tool's own address asked with the secret the agent holds. Bolna has no test of a
        tool, so this proves our door is reachable from the internet and knows this secret, and
        not that Bolna's machines can reach it."""
        action = await self._one(agent_ref, action_id)
        client = self._probe or httpx.AsyncClient(timeout=REQUEST_TIMEOUT_S)
        try:
            response = await client.post(
                action.url, json=arguments, headers={SECRET_HEADER: action.secret or ""}
            )
        except httpx.HTTPError as exc:
            log.warning("engine_action_probe_failed", extra={"error": type(exc).__name__})
            return ActionTestResult(ok=False, status=0)
        finally:
            if client is not self._probe:
                await client.aclose()
        return ActionTestResult(ok=response.is_success, status=response.status_code)

    async def has_live_call(self, agent_ref: str) -> bool:
        """`status` takes one value (`executions/get_executions.md`), so both the talking and
        the ringing are asked for."""
        now = datetime.now(UTC)
        raw = vendor_id(agent_ref)
        for status in ("in-progress", "ringing", "initiated"):
            page = await self._engine.request(
                "GET",
                f"/v2/agent/{raw}/executions",
                route="/v2/agent/{id}/executions",
                params={
                    "from": (now - _LIVE_WINDOW).isoformat(),
                    "to": now.isoformat(),
                    "status": status,
                    "page_number": 1,
                    "page_size": 1,
                },
            )
            if page.get("data"):
                return True
        return False

    async def call(self, agent_ref: str, call_id: str) -> LiveCall | None:
        """`GET /executions/{id}` for the id a tool request carried, which is Bolna's own."""
        row = await self._engine.request(
            "GET",
            f"/executions/{vendor_id(call_id)}",
            route="/executions/{id}",
            absent_is_success=True,
        )
        raw = row.get("id") or row.get("execution_id")
        if not isinstance(raw, str) or not raw:
            return None
        telephony = _mapping(row.get("telephony_data"))
        sent = _mapping(_mapping(row.get("context_details")).get("recipient_data"))
        # A call placed before the rename names it under the old key.
        reference = sent.get("whyb_call_id") or sent.get("calevate_call_id")
        reference = reference if isinstance(reference, str) and reference else None
        direction = telephony.get("call_type")
        if direction not in ("inbound", "outbound"):
            # Filed with the call only once its line is up; a call of ours says so itself.
            direction = "outbound" if reference is not None else "inbound"
        agent = row.get("agent_id")
        # The phone company's own number first, as `BolnaEngine._snapshot` reads it: with the
        # account's phone number masking on, `user_number` arrives as `+919*******10`
        # (`agnost.md`, "Phone number masking"), and an opt-out could not name the caller.
        person = telephony.get("from_number" if direction == "inbound" else "to_number") or row.get(
            "user_number"
        )
        status = str(row.get("status") or "")
        return LiveCall(
            engine_call_id=named_handle("bolna", raw),
            direction=str(direction),
            phone=person if isinstance(person, str) else None,
            reference=reference,
            agent_ref=named_handle("bolna", agent) if isinstance(agent, str) and agent else None,
            status=_LIVE.get(status, status),
        )


_DEFAULT: BolnaActions | None = None


def bolna_actions() -> BolnaActions:
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = BolnaActions(BolnaEngine(api_key=get_settings().bolna_api_key))
    return _DEFAULT


def set_bolna_actions(client: BolnaActions | None) -> None:
    """Test seam: install a client on a mock transport, or reset to settings."""
    global _DEFAULT
    _DEFAULT = client


__all__ = [
    "BolnaActions",
    "bolna_actions",
    "our_name",
    "set_bolna_actions",
    "tool_document",
    "wire_name",
]

"""In-call tools on our own call loop (`InCallClient`, D-1097).

There is no vendor to register a tool with: what an agent may do during a call is the `tools`
list on its own record, and `worker/voice_service` hands that list to the loop when a call
connects. The secret the tool presents is never kept there; it stays sealed on the agent's
`engine_agent_routes` row and joins the list only inside a session.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Final

import httpx

from apps.api.core.errors import ProblemError
from apps.api.engine import voice_records as records
from apps.api.engine.thinnest_actions import (
    SECRET_HEADER,
    ActionDefinition,
    ActionParam,
    ActionTestResult,
    LiveCall,
    VendorAction,
    assert_action_acceptable,
)
from apps.api.engine.vendor_http import REQUEST_TIMEOUT_S

#: `LiveCall.live` reads the words the other engine uses for a call still on the line.
_LIVE_WORDS: Final[dict[str, str]] = {
    "queued": "ringing",
    "ringing": "ringing",
    "in_progress": "connected",
}


def _held(definition: ActionDefinition, *, enabled: bool) -> dict[str, Any]:
    return {
        "name": definition.name,
        "description": definition.description,
        "url": definition.url,
        "parameters": [
            {"name": p.name, "description": p.description, "required": p.required}
            for p in definition.parameters
        ],
        "body_template": definition.body_template(),
        "speak_before": definition.speak_before,
        "enabled": enabled,
    }


def _action(row: dict[str, Any]) -> VendorAction:
    """Its name is its id: names are unique per agent."""
    return VendorAction(
        action_id=str(row["name"]),
        name=str(row["name"]),
        description=str(row["description"]),
        method="POST",
        url=str(row["url"]),
        parameters=tuple(
            ActionParam(str(p["name"]), str(p["description"]), bool(p["required"]))
            for p in row["parameters"]
        ),
        body_template=row.get("body_template"),
        header_names=frozenset({SECRET_HEADER}),
        enabled=bool(row["enabled"]),
        speak_before=row.get("speak_before"),
    )


class PipecatActions:
    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client

    async def list_actions(self, agent_ref: str) -> list[VendorAction]:
        return [_action(row) for row in (await records.read_agent(agent_ref)).tools]

    async def create(
        self, agent_ref: str, definition: ActionDefinition, *, secret: str
    ) -> VendorAction:
        assert_action_acceptable(definition)
        tools = [dict(row) for row in (await records.read_agent(agent_ref)).tools]
        row = _held(definition, enabled=False)
        await records.set_tools(
            agent_ref, [*(t for t in tools if t["name"] != definition.name), row]
        )
        return _action(row)

    async def update(
        self,
        agent_ref: str,
        action_id: str,
        *,
        definition: ActionDefinition | None = None,
        secret: str | None = None,
        enabled: bool | None = None,
    ) -> VendorAction:
        """A new secret needs nothing here: the session reads it from the route."""
        if definition is not None:
            assert_action_acceptable(definition)
        tools = [dict(row) for row in (await records.read_agent(agent_ref)).tools]
        for index, row in enumerate(tools):
            if row["name"] != action_id:
                continue
            on = bool(row["enabled"]) if enabled is None else enabled
            tools[index] = (
                _held(definition, enabled=on) if definition is not None else {**row, "enabled": on}
            )
            await records.set_tools(agent_ref, tools)
            return _action(tools[index])
        raise records.absent()

    async def delete(self, agent_ref: str, action_id: str) -> None:
        tools = (await records.read_agent(agent_ref)).tools
        await records.set_tools(agent_ref, [row for row in tools if row["name"] != action_id])

    async def test(
        self, agent_ref: str, action_id: str, arguments: dict[str, str]
    ) -> ActionTestResult:
        """One real request to the tool's public address with the agent's secret: what the loop
        would send, with no call to act on."""
        tool = next(
            (a for a in await self.list_actions(agent_ref) if a.action_id == action_id), None
        )
        route = await records.read_route(agent_ref)
        secret = route.secret if route is not None else None
        if tool is None or secret is None:
            raise records.absent()
        try:
            if self._client is not None:
                answer = await self._client.post(
                    tool.url, json=arguments, headers={SECRET_HEADER: secret}
                )
            else:
                async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_S) as client:
                    answer = await client.post(
                        tool.url, json=arguments, headers={SECRET_HEADER: secret}
                    )
        except httpx.HTTPError:
            return ActionTestResult(ok=False, status=0)
        return ActionTestResult(ok=answer.is_success, status=answer.status_code)

    async def has_live_call(self, agent_ref: str) -> bool:
        return await records.live_call_on(agent_ref)

    async def call(self, agent_ref: str, call_id: str) -> LiveCall | None:
        """`call_id` is the handle the session's tools carry in their call header."""
        try:
            row = await records.read_call(call_id)
        except ProblemError:
            return None
        live = LiveCall(
            engine_call_id=row.ref,
            direction=row.direction,
            phone=row.facts().person or None,
            reference=str(row.id),
            agent_ref=row.engine_agent_ref,
            status=_LIVE_WORDS.get(row.status, row.status),
        )
        return live if row.settled_at is None else replace(live, status="ended")


_DEFAULT: PipecatActions | None = None


def pipecat_actions() -> PipecatActions:
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = PipecatActions()
    return _DEFAULT


def set_pipecat_actions(client: PipecatActions | None) -> None:
    """Test seam."""
    global _DEFAULT
    _DEFAULT = client


__all__ = ["PipecatActions", "pipecat_actions", "set_pipecat_actions"]

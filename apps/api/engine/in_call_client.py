"""The one seam our in-call tools reach an engine through (D-1097).

What a tool IS (its name, words, address and parameters) is ours and the same on every engine:
`reliability/engine_actions.definitions`. How an engine is told about it differs, and so does
asking "which call is this request about". Each engine answers those two here.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from calevate_shared.config import EngineName

from apps.api.engine.thinnest_actions import (
    ActionDefinition,
    ActionTestResult,
    LiveCall,
    VendorAction,
    thinnest_actions,
)


class InCallClient(Protocol):
    """An engine's side of our in-call tools. `agent_ref` and every call id are OUR handles."""

    async def list_actions(self, agent_ref: str) -> list[VendorAction]: ...

    async def create(
        self, agent_ref: str, definition: ActionDefinition, *, secret: str
    ) -> VendorAction: ...

    async def update(
        self,
        agent_ref: str,
        action_id: str,
        *,
        definition: ActionDefinition | None = None,
        secret: str | None = None,
        enabled: bool | None = None,
    ) -> VendorAction: ...

    async def delete(self, agent_ref: str, action_id: str) -> None: ...

    async def test(
        self, agent_ref: str, action_id: str, arguments: dict[str, str]
    ) -> ActionTestResult: ...

    async def has_live_call(self, agent_ref: str) -> bool: ...

    async def call(self, agent_ref: str, call_id: str) -> LiveCall | None:
        """The call an in-call request names (`call_id` as the engine put it in the request),
        or None when the engine holds no such call."""
        ...


@runtime_checkable
class WritesActionsTogether(Protocol):
    """A client whose engine holds an agent's tools in one document, so the changes of one
    converge are one write and not one per tool."""

    async def apply(
        self,
        agent_ref: str,
        *,
        remove: Sequence[str],
        write: Sequence[ActionDefinition],
        secret: str,
    ) -> None:
        """Take out the actions whose `action_id` is in `remove` and put `write` in place,
        switched on, each over the one of its name."""
        ...


def in_call_client(engine: EngineName) -> InCallClient:
    """`engine`'s client. Raises `KeyError` for an engine with no in-call tools."""
    if engine == "thinnest":
        return thinnest_actions()
    if engine == "bolna":
        from apps.api.engine.bolna_actions import bolna_actions

        return bolna_actions()
    if engine == "pipecat":
        from apps.api.engine.pipecat_actions import pipecat_actions

        return pipecat_actions()
    raise KeyError(engine)


__all__ = ["InCallClient", "WritesActionsTogether", "in_call_client"]

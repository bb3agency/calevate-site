"""The conformance subject for our own call loop (`ENGINE=pipecat`, D-1097).

The adapter is the real one over the real tables; what is doubled is the world outside them: a
phone company that accepts every dial, and a loop that has every conversation and reports it.
Settings are pinned around each call rather than changed, so no other test meets a deployment
that can place calls.

Needs the migrated database, as every suite that touches a tenant table does. Registering it:

    ENGINE_IDS += ["pipecat"]
    _IN_PROCESS_ADAPTERS = (FakeEngine, PipecatSubject)
    make_engine: `if engine_id == "pipecat": return PipecatSubject()`
    saturated:   `if isinstance(engine, PipecatSubject): return engine.saturated()`
"""

from __future__ import annotations

import functools
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any
from uuid import UUID

from apps.api.engine import pipecat
from apps.api.engine import voice_records as records
from apps.api.engine.pipecat import PipecatEngine
from calevate_shared.engine import AgentConfig, CallContext, ExecutionListing
from tests.own_loop_fakes import FakeCarrier, a_report, configured, ensure_tenant

#: A voice the subject's agents speak, when the suite names none.
SUBJECT_VOICE = "sarvam-v4-kavitha"


def _pinned(method: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(method)
    async def run(self: PipecatSubject, *args: Any, **kwargs: Any) -> Any:
        with configured(self.carrier):
            return await method(self, *args, **kwargs)

    return run


class PipecatSubject(PipecatEngine):
    """`PipecatEngine` in a world where every dial is answered and every call reported."""

    def __init__(self, *, listing_cap: int | None = None) -> None:
        self.carrier = FakeCarrier()
        self._listing_cap = listing_cap

    def saturated(self) -> PipecatSubject:
        return PipecatSubject(listing_cap=1)

    def holds_credentials(self) -> bool:
        with configured(self.carrier):
            return super().holds_credentials()

    async def create_agent(self, cfg: AgentConfig) -> str:
        await ensure_tenant(UUID(cfg.tenant_id))
        with configured(self.carrier):
            return await super().create_agent(_voiced(cfg))

    async def update_agent(self, ref: str, cfg: AgentConfig) -> None:
        with configured(self.carrier):
            await super().update_agent(ref, _voiced(cfg))

    async def start_outbound_call(self, ref: str, to: str, ctx: CallContext) -> str:
        with configured(self.carrier):
            if not ctx.opening:
                ctx = ctx.model_copy(update={"opening": "Namaskaram, idi AI assistant."})
            handle = await super().start_outbound_call(ref, to, ctx)
            await self._have_the_conversation(handle)
            return handle

    async def _have_the_conversation(self, handle: str) -> None:
        from apps.api.reliability.call_claims import placed_claim
        from apps.api.reliability.engine_intake_keys import sign_call_claim
        from apps.api.worker.voice_service import open_session, record_report
        from calevate_shared.voice_session import OpenSession

        row = await records.read_call(handle)
        claim = placed_claim(handle, carrier_call_id=row.carrier_call_id or "")
        opened = await open_session(
            OpenSession(
                carrier="plivo",
                carrier_call_id=row.carrier_call_id or "",
                claim=claim,
                signature=sign_call_claim(claim),
            )
        )
        assert not hasattr(opened, "refused"), opened
        await record_report(handle, a_report(await records.read_call(handle)))

    async def list_executions(self, *, since: datetime) -> ExecutionListing:
        if self._listing_cap is None:
            with configured(self.carrier):
                return await super().list_executions(since=since)
        ref = await self.create_agent(_bare_config())
        for _ in range(self._listing_cap + 1):
            await self.start_outbound_call(
                ref, "+919876543210", CallContext(from_e164="+918000000009")
            )
        whole, pipecat.LISTING_CAP = pipecat.LISTING_CAP, self._listing_cap
        try:
            with configured(self.carrier):
                return await super().list_executions(since=since)
        finally:
            pipecat.LISTING_CAP = whole


for _name in (
    "override_call_script",
    "get_agent",
    "delete_agent",
    "end_call",
    "hang_up_call",
    "transfer",
    "get_execution",
    "get_call_timeline",
    "find_placed_call",
    "search_numbers",
    "provision_number",
    "release_number",
    "list_engine_numbers",
    "bind_inbound_number",
    "unbind_inbound_number",
):
    setattr(PipecatSubject, _name, _pinned(getattr(PipecatEngine, _name)))


def _voiced(cfg: AgentConfig) -> AgentConfig:
    if cfg.engine_voice_id or cfg.engine_byok_voice_id:
        return cfg
    return cfg.model_copy(update={"engine_voice_id": SUBJECT_VOICE})


def _bare_config() -> AgentConfig:
    return AgentConfig(
        tenant_id=str(uuid.uuid4()),
        agent_id=str(uuid.uuid4()),
        name="Saturated",
        direction="inbound",
        system_prompt="Receptionist.",
        opening_line="Idi AI assistant.",
    )


__all__ = ["SUBJECT_VOICE", "PipecatSubject"]

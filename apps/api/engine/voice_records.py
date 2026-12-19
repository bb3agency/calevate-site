"""What `ENGINE=pipecat` holds: its agents, and one row per call (D-1097).

Every other engine keeps these at a vendor. Ours keeps them in `pipecat_agents` and
`voice_calls`, and this module is the one place that reads and writes them: the adapter, the
routes our loop talks to, the jobs behind the phone companies' callbacks.

* **An agent is its whole config.** `AgentConfig` leaves half its fields out of a dump so
  stored digests stay put; `dump_config` puts them back, because the loop runs on them.
* **A call's row is written before the phone rings**, so an answer lost on the way back still
  leaves a record the phone company's own account of the call can settle.
* **Nobody's number or words are in the clear.** `CallFacts` and the loop's report are sealed
  under the platform key, bound to their call.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal, cast
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from pydantic_core import to_jsonable_python
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.engine import (
    AgentConfig,
    EngineAgentRef,
    HandoffSpec,
    tenant_of_pipecat_ref,
)
from whyb_shared.engine_scope import named_handle
from whyb_shared.events import TERMINAL_STATUSES, CallDirection, CallStatus
from whyb_shared.voice_session import CallReport, CarrierName

from apps.api.core.envelope import open_fields, seal_to_fields
from apps.api.db.base import uuid7
from apps.api.db.result import rowcount_of
from apps.api.db.session import (
    admin_session,
    joined_tenant_session,
    tenant_session,
    voice_call_session,
)
from apps.api.engine.vendor_http import EngineRejectedError
from apps.api.engine.voice_parts import (
    CallPart,
    earlier_report,
    on_the_calls_clock,
    one_report,
)

ENGINE: Final = "pipecat"
#: Namespace of the ids derived from a holder, so one holder is always one record.
_HOLDER_NAMESPACE: Final = UUID("6f0f0c1e-6f2f-5a0b-9a54-2b6e0d1c9a71")


#: `voice_calls.cause` of a dial whose answer was lost and which the phone company, asked, holds
#: nowhere: nobody was rung.
NEVER_PLACED: Final = "never_placed"


def absent() -> EngineRejectedError:
    """What a vendor answers for something it does not hold, so every caller that tells "gone"
    from "not answering" treats our own engine alike."""
    return EngineRejectedError(status=404)


# --- agents -----------------------------------------------------------------------------


def agent_ref(cfg: AgentConfig) -> EngineAgentRef:
    holder = uuid.uuid5(_HOLDER_NAMESPACE, f"{cfg.tenant_id}:{cfg.agent_id}:{cfg.holder or ''}")
    return named_handle(ENGINE, f"{cfg.tenant_id}:{holder}")


def dump_config(cfg: AgentConfig) -> dict[str, Any]:
    """`cfg` whole. The results address is left out: nothing of ours posts to it."""
    fields = {name: getattr(cfg, name) for name in AgentConfig.model_fields}
    return cast("dict[str, Any]", to_jsonable_python({**fields, "webhook_url": None}))


def load_config(stored: Mapping[str, Any]) -> AgentConfig:
    """A field a later release removed is passed over rather than failing a ringing phone."""
    return AgentConfig.model_validate(
        {name: value for name, value in stored.items() if name in AgentConfig.model_fields}
    )


@dataclass(frozen=True, slots=True)
class HeldAgent:
    ref: EngineAgentRef
    config: AgentConfig
    #: The opening and instructions a stopped agent says instead of its own.
    override: tuple[str, str] | None
    #: The phone every caller is put through to while the agent is stopped
    #: (`agents/service.ForwardsLine`).
    forward: HandoffSpec | None
    tools: tuple[dict[str, Any], ...]
    updated_at: datetime


async def save_agent(cfg: AgentConfig, *, ref: EngineAgentRef) -> None:
    """Make the record, or replace it whole: a publish also lifts a stop. What the agent can
    do in a call is kept, as a vendor keeps it; `pipecat_actions` converges it."""
    async with joined_tenant_session(UUID(cfg.tenant_id)) as session:
        await session.execute(
            text(
                "INSERT INTO pipecat_agents (id, tenant_id, agent_id, holder, engine_agent_ref, "
                "name, resolved_config, created_at, updated_at) VALUES (:id, :tid, :aid, :holder, "
                ":ref, :name, CAST(:cfg AS jsonb), now(), now()) "
                "ON CONFLICT (engine_agent_ref) DO UPDATE SET name = EXCLUDED.name, "
                "resolved_config = EXCLUDED.resolved_config, script_override = NULL, "
                "updated_at = clock_timestamp()"
            ),
            {
                "id": uuid7(),
                "tid": UUID(cfg.tenant_id),
                "aid": UUID(cfg.agent_id),
                "holder": cfg.holder or "",
                "ref": ref,
                "name": cfg.name,
                "cfg": json.dumps(dump_config(cfg)),
            },
        )


async def read_agent(ref: EngineAgentRef, session: AsyncSession | None = None) -> HeldAgent:
    """Raises `EngineRejectedError` (404) for a ref this engine never made or has deleted."""
    tenant_id = tenant_of_pipecat_ref(ref)
    if tenant_id is None:
        raise absent()
    if session is None:
        async with joined_tenant_session(tenant_id) as own:
            return await read_agent(ref, own)
    row = (
        await session.execute(
            text(
                "SELECT resolved_config, script_override, tools, updated_at FROM pipecat_agents "
                "WHERE engine_agent_ref = :ref"
            ),
            {"ref": ref},
        )
    ).first()
    if row is None:
        raise absent()
    override = row[1]
    return HeldAgent(
        ref=ref,
        config=load_config(row[0]),
        override=(str(override["opening_line"]), str(override["system_prompt"]))
        if override
        else None,
        forward=HandoffSpec.model_validate(override["forward"])
        if override and override.get("forward")
        else None,
        tools=tuple(row[2]),
        updated_at=row[3],
    )


_SET_OVERRIDE_SQL: Final = (
    "UPDATE pipecat_agents SET script_override = CAST(:value AS jsonb), "
    "updated_at = clock_timestamp() WHERE engine_agent_ref = :ref"
)
_SET_TOOLS_SQL: Final = (
    "UPDATE pipecat_agents SET tools = CAST(:value AS jsonb), "
    "updated_at = clock_timestamp() WHERE engine_agent_ref = :ref"
)
_SET_CONFIG_SQL: Final = (
    "UPDATE pipecat_agents SET resolved_config = CAST(:value AS jsonb), "
    "updated_at = clock_timestamp() WHERE engine_agent_ref = :ref"
)
_LOCK_CONFIG_SQL: Final = (
    "SELECT resolved_config FROM pipecat_agents WHERE engine_agent_ref = :ref FOR UPDATE"
)
_LOCK_TOOLS_SQL: Final = "SELECT tools FROM pipecat_agents WHERE engine_agent_ref = :ref FOR UPDATE"


async def set_override(
    ref: EngineAgentRef,
    *,
    opening_line: str,
    system_prompt: str,
    forward: HandoffSpec | None = None,
) -> None:
    value: dict[str, Any] = {"opening_line": opening_line, "system_prompt": system_prompt}
    if forward is not None:
        value["forward"] = forward.model_dump(mode="json")
    await _update_agent(ref, _SET_OVERRIDE_SQL, value)


async def change_config(ref: EngineAgentRef, change: Callable[[AgentConfig], AgentConfig]) -> None:
    """Rewrite the agent's settings as `change` makes them of the ones held, under the row's
    lock, as `change_tools` does. Unlike a publish it leaves a stopped agent stopped."""
    tenant_id = tenant_of_pipecat_ref(ref)
    if tenant_id is None:
        raise absent()
    async with joined_tenant_session(tenant_id) as session:
        held = (await session.execute(text(_LOCK_CONFIG_SQL), {"ref": ref})).first()
        if held is None:
            raise absent()
        wanted = json.dumps(dump_config(change(load_config(held[0]))))
        await session.execute(text(_SET_CONFIG_SQL), {"value": wanted, "ref": ref})


async def change_tools[T](
    ref: EngineAgentRef, change: Callable[[list[dict[str, Any]]], tuple[list[dict[str, Any]], T]]
) -> T:
    """Rewrite the agent's tools as `change` makes them of the ones held, and return what it
    returned. The row is locked for the read: a publish and the hourly repair converge one agent
    together, and two writes of a list each read before the other wrote would drop a tool."""
    tenant_id = tenant_of_pipecat_ref(ref)
    if tenant_id is None:
        raise absent()
    async with joined_tenant_session(tenant_id) as session:
        held = (await session.execute(text(_LOCK_TOOLS_SQL), {"ref": ref})).first()
        if held is None:
            raise absent()
        tools, answer = change([dict(row) for row in held[0]])
        await session.execute(text(_SET_TOOLS_SQL), {"value": json.dumps(tools), "ref": ref})
    return answer


async def _update_agent(ref: EngineAgentRef, statement: str, value: Any) -> None:
    tenant_id = tenant_of_pipecat_ref(ref)
    if tenant_id is None:
        raise absent()
    async with joined_tenant_session(tenant_id) as session:
        done = await session.execute(text(statement), {"value": json.dumps(value), "ref": ref})
    if rowcount_of(done) == 0:
        raise absent()


async def forget_agent(ref: EngineAgentRef) -> None:
    tenant_id = tenant_of_pipecat_ref(ref)
    if tenant_id is None:
        return
    async with joined_tenant_session(tenant_id) as session:
        await session.execute(
            text("DELETE FROM pipecat_agents WHERE engine_agent_ref = :ref"), {"ref": ref}
        )


@dataclass(frozen=True, slots=True)
class AgentRoute:
    """Who an engine agent is to us (`engine_agent_routes`), and the secret its tools present."""

    agent_id: UUID
    inbound_line_id: UUID | None
    secret: str | None


async def read_route(ref: EngineAgentRef, session: AsyncSession | None = None) -> AgentRoute | None:
    """None for an agent that was never fully published, or is withdrawn."""
    # Imported here: `reliability.engine_actions` reaches this package for its own clients.
    from apps.api.core.envelope import envelope_from_row
    from apps.api.reliability.engine_actions import open_action_secret

    tenant_id = tenant_of_pipecat_ref(ref)
    if tenant_id is None:
        return None
    if session is None:
        async with joined_tenant_session(tenant_id) as own:
            return await read_route(ref, own)
    row = (
        await session.execute(
            text(
                "SELECT agent_id, inbound_line_id, action_secret_ciphertext, action_secret_nonce, "
                "action_secret_dek_wrapped, action_secret_dek_nonce, action_secret_kek_version "
                "FROM engine_agent_routes WHERE engine = :engine AND engine_agent_ref = :ref "
                "AND active"
            ),
            {"engine": ENGINE, "ref": ref},
        )
    ).first()
    if row is None:
        return None
    envelope = envelope_from_row(tuple(row[2:7]))
    return AgentRoute(
        agent_id=UUID(str(row[0])),
        inbound_line_id=UUID(str(row[1])) if row[1] is not None else None,
        secret=open_action_secret(envelope, engine=ENGINE, engine_agent_ref=ref)
        if envelope is not None
        else None,
    )


# --- calls ------------------------------------------------------------------------------


class ChargedFacts(BaseModel):
    """What the phone company says it charged for the call, as it stated it: the raw vendor
    figure kept beside our attested cost and never used as one (hard rule 7)."""

    model_config = ConfigDict(extra="ignore")

    amount: str
    #: What `amount` and `rate` were confirmed to be in when they were kept; None: not confirmed.
    currency: str | None = None
    rate: str | None = None
    billed_s: int | None = None
    #: `callback` (the hangup notice), `record` (the call record alone) or `whole` (the record
    #: and the call's streams).
    source: str = "callback"
    #: The call's audio streams, billed apart from it and in dollars; None until read.
    streams: str | None = None


class CallFacts(BaseModel):
    """What one call needs to know about the person on it. Sealed at rest."""

    model_config = ConfigDict(extra="ignore")

    #: The other party's number, and ours.
    person: str = ""
    ours: str = ""
    #: The first words this dial brought; empty uses the agent's own.
    opening: str = ""
    #: Every value the prompt and the opening are filled with.
    values: dict[str, str] = Field(default_factory=dict)
    #: The company whose voice spoke when the call opened (`own_stack.ran_on`).
    spoken_by: str = ""
    #: That company's model, for a voice charged apart from the minute.
    spoken_model: str = ""
    #: The account had no credit when the call came in: say the neutral line and end.
    no_credit: bool = False
    #: The call opened on the stopped words (no credit, or an agent that is stopped), not on the
    #: client's agent (`ExecutionSnapshot.turned_away`).
    turned_away: bool = False
    #: The phone company can put this call through. False for one placed straight into a stream
    #: where only a call in a flow can be moved.
    movable: bool = True
    #: The caller's earlier times on the line with our loop, each ended by a transfer nobody
    #: picked up or a stream that broke, and when the present one began on the call's clock.
    parts: list[CallPart] = Field(default_factory=list)
    began_ms: int = 0
    #: The loop that has the present part runs on Pipecat Cloud, which is paid for by the minute.
    on_cloud: bool = False
    #: Seconds from our answer to the phone company to our loop asking for the call; None when the
    #: address said nothing of when it was written.
    connect_s: int | None = None
    #: A stream that closes without our loop's word is connected again, so its closing is not the
    #: call's end until the phone company says so.
    may_return: bool = False
    #: When the newest address that connected them again was written; 0 until one was.
    again_at: int = 0
    #: When the business's own phone was rung, because our loop lost them and could not have them
    #: back. Nothing after it is an agent's time.
    phoned_at: datetime | None = None
    #: The business's own phone was rung for a caller our loop never had.
    rung: bool = False
    #: How long that phone was on the call: 0 when nobody took it, None until the phone company
    #: has said.
    phone_s: int | None = None
    #: The phone company's own charge for the call, once it said.
    charged: ChargedFacts | None = None

    @property
    def transfers(self) -> int:
        """How many times they were put through and came back."""
        return sum(not part.dropped for part in self.parts)

    @property
    def drops(self) -> int:
        """How many times their stream broke and they were connected again."""
        return sum(part.dropped for part in self.parts)

    @property
    def phone_was_rung(self) -> bool:
        return self.rung or self.phoned_at is not None

    @property
    def phone_unheard(self) -> bool:
        return self.phone_was_rung and self.phone_s is None


def call_ref(tenant_id: UUID, call_id: UUID) -> str:
    return named_handle(ENGINE, f"{tenant_id}:{call_id}")


def parse_call_ref(ref: str) -> tuple[UUID, UUID]:
    """(tenant, call). 404s for anything we did not mint."""
    tenant_id = tenant_of_pipecat_ref(ref)
    if tenant_id is None:
        raise absent()
    try:
        return tenant_id, UUID(ref.rsplit(":", 1)[1])
    except ValueError:
        raise absent() from None


#: The phone company's word for a person's leg that nobody picked up (`DialStatus`,
#: `own-loop-findings/2026-12-02/plivo/voice_xml_routing.md`).
PERSON_UNREACHED: Final = frozenset(
    {"busy", "failed", "cancel", "canceled", "timeout", "no-answer"}
)


@dataclass(frozen=True, slots=True)
class CallRow:
    id: UUID
    tenant_id: UUID
    engine_agent_ref: str
    direction: CallDirection
    carrier: CarrierName
    carrier_call_id: str | None
    status: CallStatus
    cause: str
    time_limit_s: int
    opened_at: datetime | None
    answered_at: datetime | None
    ended_at: datetime | None
    duration_s: int | None
    prompt_sha256: str | None
    recorded: bool
    handed_over_at: datetime | None
    hand_over_status: str | None
    hand_over_s: int | None
    carrier_s: int | None
    reported_at: datetime | None
    carrier_over_at: datetime | None
    settled_at: datetime | None
    dial_sealed: Mapping[str, Any] | None
    report_sealed: Mapping[str, Any] | None
    created_at: datetime

    @property
    def ref(self) -> str:
        return call_ref(self.tenant_id, self.id)

    @property
    def over(self) -> bool:
        return self.status in TERMINAL_STATUSES

    @property
    def person_heard_of(self) -> bool:
        """Is it known what became of the person this caller was put through to?"""
        return self.hand_over_s is not None or self.hand_over_status in PERSON_UNREACHED

    def facts(self) -> CallFacts:
        """Empty once cleared or erased."""
        if self.dial_sealed is None:
            return CallFacts()
        return CallFacts.model_validate_json(
            open_fields(self.dial_sealed, context=_context("dial", self.id))
        )

    def own_report(self) -> CallReport | None:
        """What the loop said of the present time on the line, on its own clock. Not its last word
        while `reported_at` is empty."""
        if self.report_sealed is None:
            return None
        return CallReport.model_validate_json(
            open_fields(self.report_sealed, context=_context("report", self.id))
        )

    def report(self) -> CallReport | None:
        """The whole call as one report, every time on the line in it."""
        facts, own = self.facts(), self.own_report()
        told = [earlier_report(facts.parts)]
        if own is not None:
            told.append(on_the_calls_clock(own, facts.began_ms))
        reports = [report for report in told if report is not None]
        return one_report(reports) if reports else None


_COLUMNS: Final = (
    "id, tenant_id, engine_agent_ref, direction, carrier, carrier_call_id, status, cause, "
    "time_limit_s, opened_at, answered_at, ended_at, duration_s, prompt_sha256, recorded, "
    "handed_over_at, hand_over_status, hand_over_s, carrier_s, reported_at, carrier_over_at, "
    "settled_at, dial_sealed, report_sealed, created_at"
)
_LOAD_SQL: Final = f"SELECT {_COLUMNS} FROM voice_calls WHERE id = :id"


def _context(kind: Literal["dial", "report"], call_id: UUID) -> str:
    """Binds a sealed value to its call, so it cannot be read as another's."""
    return f"voice_call_{kind}:{call_id}"


def seal_facts(facts: CallFacts, call_id: UUID) -> str:
    return json.dumps(seal_to_fields(facts.model_dump_json(), context=_context("dial", call_id)))


def seal_report(report: CallReport, call_id: UUID) -> str:
    return json.dumps(seal_to_fields(report.model_dump_json(), context=_context("report", call_id)))


async def insert_call(
    session: AsyncSession,
    *,
    call_id: UUID,
    tenant_id: UUID,
    engine_agent_ref: str,
    direction: CallDirection,
    carrier: CarrierName,
    carrier_call_id: str | None,
    status: CallStatus,
    time_limit_s: int,
    facts: CallFacts,
) -> bool:
    """False when the call is already recorded, under its id or the phone company's."""
    done = await session.execute(
        text(
            "INSERT INTO voice_calls (id, tenant_id, engine_agent_ref, direction, carrier, "
            "carrier_call_id, status, time_limit_s, dial_sealed) VALUES (:id, :tid, :ref, :dir, "
            ":carrier, :ccid, :status, :limit, CAST(:facts AS jsonb)) ON CONFLICT DO NOTHING"
        ),
        {
            "id": call_id,
            "tid": tenant_id,
            "ref": engine_agent_ref,
            "dir": direction,
            "carrier": carrier,
            "ccid": carrier_call_id,
            "status": status,
            "limit": time_limit_s,
            "facts": seal_facts(facts, call_id),
        },
    )
    return rowcount_of(done) == 1


async def load_call(session: AsyncSession, call_id: UUID, *, lock: bool = False) -> CallRow | None:
    """One of this tenant's calls (RLS scopes it)."""
    statement = f"{_LOAD_SQL} FOR UPDATE" if lock else _LOAD_SQL
    row = (await session.execute(text(statement), {"id": call_id})).first()
    return CallRow(*row) if row is not None else None


async def save_facts(session: AsyncSession, facts: CallFacts, call_id: UUID) -> None:
    await session.execute(
        text(
            "UPDATE voice_calls SET dial_sealed = CAST(:facts AS jsonb), updated_at = now() "
            "WHERE id = :id"
        ),
        {"id": call_id, "facts": seal_facts(facts, call_id)},
    )


async def take_back(session: AsyncSession, row: CallRow, *, again_at: int = 0) -> CallRow:
    """The caller is back from a transfer nobody picked up, or on the stream that replaces one that
    broke, whose address was written at `again_at`. What our loop's part of the call was is put with
    the call's facts, and the row is once more a call the loop has."""
    assert row.answered_at is not None
    facts, told = row.facts(), row.own_report()
    if again_at:
        left = facts.phoned_at or datetime.fromtimestamp(again_at, UTC)
    else:
        assert row.handed_over_at is not None
        left = told.ended_at if told is not None and row.reported_at else row.handed_over_at
    began = row.answered_at + timedelta(milliseconds=facts.began_ms)
    part = CallPart(
        began_ms=facts.began_ms,
        seconds=max(0.0, (left - began).total_seconds()),
        report=told,
        dropped=bool(again_at),
        reported=row.reported_at is not None,
        on_cloud=facts.on_cloud,
    )
    now = datetime.now(UTC)
    facts = facts.model_copy(
        update={
            "parts": [*facts.parts, part],
            "began_ms": max(0, round((now - row.answered_at).total_seconds() * 1000)),
            "again_at": again_at or facts.again_at,
            "phoned_at": None,
            "phone_s": None,
        }
    )
    await session.execute(
        text(
            "UPDATE voice_calls SET dial_sealed = CAST(:facts AS jsonb), handed_over_at = NULL, "
            "hand_over_status = NULL, hand_over_s = NULL, reported_at = NULL, "
            "report_sealed = NULL, ended_at = NULL, duration_s = NULL, updated_at = now() "
            "WHERE id = :id"
        ),
        {"id": row.id, "facts": seal_facts(facts, row.id)},
    )
    held = await load_call(session, row.id)
    assert held is not None
    return held


async def read_call(ref: str) -> CallRow:
    tenant_id, call_id = parse_call_ref(ref)
    async with joined_tenant_session(tenant_id) as session:
        row = await load_call(session, call_id)
    if row is None:
        raise absent()
    return row


async def find_call(key: str) -> tuple[UUID, UUID] | None:
    """(tenant, call) of the call our id or the phone company's id names, whoever's it is."""
    try:
        own: UUID | None = UUID(key)
    except ValueError:
        own = None
    async with voice_call_session(key) as session:
        row = (
            await session.execute(
                text(
                    "SELECT tenant_id, id FROM voice_calls "
                    "WHERE id = :own OR carrier_call_id = :key LIMIT 1"
                ),
                {"own": own, "key": key},
            )
        ).first()
    return (UUID(str(row[0])), UUID(str(row[1]))) if row is not None else None


Wanted = Literal["unsettled", "recent", "clearable", "expired"]


async def scan_calls(wanted: Wanted, *, since: datetime, cap: int) -> list[tuple[UUID, UUID]]:
    """(tenant, call) across every account, oldest first within each (`voice_call_scan`)."""
    async with admin_session() as session:
        rows = await session.execute(
            text("SELECT scanned_tenant_id, call_id FROM voice_call_scan(:wanted, :since, :cap)"),
            {"wanted": wanted, "since": since, "cap": cap},
        )
        return [(UUID(str(row[0])), UUID(str(row[1]))) for row in rows]


async def load_calls(tenant_id: UUID, ids: Sequence[UUID]) -> list[CallRow]:
    async with tenant_session(tenant_id) as session:
        rows = await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM voice_calls WHERE id = ANY(:ids) ORDER BY created_at, id"
            ),
            {"ids": list(ids)},
        )
        return [CallRow(*row) for row in rows]


async def may_hand_over(ref: EngineAgentRef) -> bool:
    """Is this agent set to put callers through to a person, on duty now or not?"""
    tenant_id = tenant_of_pipecat_ref(ref)
    if tenant_id is None:
        return False
    async with joined_tenant_session(tenant_id) as session:
        found = await session.execute(
            text(
                "SELECT a.handoff_enabled FROM pipecat_agents p JOIN agents a ON a.id = p.agent_id "
                "WHERE p.engine_agent_ref = :ref"
            ),
            {"ref": ref},
        )
        return bool(found.scalar())


async def live_call_on(ref: EngineAgentRef) -> bool:
    """Is anybody on the line with this agent now?"""
    tenant_id = tenant_of_pipecat_ref(ref)
    if tenant_id is None:
        return False
    async with joined_tenant_session(tenant_id) as session:
        found = await session.execute(
            text(
                "SELECT 1 FROM voice_calls WHERE engine_agent_ref = :ref AND settled_at IS NULL "
                "AND status IN ('queued', 'ringing', 'in_progress') LIMIT 1"
            ),
            {"ref": ref},
        )
        return found.first() is not None


__all__ = [
    "ENGINE",
    "NEVER_PLACED",
    "PERSON_UNREACHED",
    "AgentRoute",
    "CallFacts",
    "CallRow",
    "ChargedFacts",
    "HeldAgent",
    "absent",
    "agent_ref",
    "call_ref",
    "change_config",
    "change_tools",
    "dump_config",
    "find_call",
    "forget_agent",
    "insert_call",
    "live_call_on",
    "load_call",
    "load_calls",
    "load_config",
    "may_hand_over",
    "parse_call_ref",
    "read_agent",
    "read_call",
    "read_route",
    "save_agent",
    "save_facts",
    "scan_calls",
    "seal_facts",
    "seal_report",
    "set_override",
    "take_back",
]

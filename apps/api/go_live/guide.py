"""The owner's go-live guide after the first payment (D-859, founder 23 Oct 2026).

Three steps for the owner, each read from the state the rest of the product already keeps, so
the guide can never say something the screens it links to disagree with:

1. **Verify your business**: the KYC record (`compliance/kyc.read_kyc`), the agreements
   (`legal/service.agreements_blocker`, which refuses a publish) and the no-cold-calls pledge
   (`compliance/outbound_pledge`, which refuses outbound only, so it never holds the step).
2. **Get your number**: the account's numbers, and while it has none the new number's journey
   (`campaigns/new_numbers.read_journey`, D-1117), each state naming the real reason there is no
   number yet.
3. **Switch it on**: whether calls are answered. With inbound lines that is a line live on a
   number whose agent is switched on (the line and the agent each have their own switch and
   gate reasons); an account with no lines answers through any agent switched on.

The guide is owed from the first payment (`go_live_guides`, written by
`billing/first_payment`) until the owner finishes it or puts it aside. Plain words only: no
vendor name (D-679), no money, no personal data.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.carrier import ENGINE_NUMBER_PROVIDER

from apps.api.agents.service import INBOUND_SILENCE_TRUTHFUL_ANSWER
from apps.api.campaigns.new_numbers import read_journey
from apps.api.campaigns.papers_by_itself import read_verdict
from apps.api.compliance.kyc import read_kyc
from apps.api.compliance.outbound_pledge import pledge_blocker
from apps.api.compliance.trial_access import trial_blocker
from apps.api.core.settings import get_settings
from apps.api.legal.service import agreements_blocker

VerifyState = Literal["todo", "in_review", "needs_attention", "done"]
#: Why the account has no number yet: `locked` the business is not verified; `add_credit` the
#: free trial; `ask` nobody asked for one yet; `send_certificate` one more certificate is
#: wanted; `being_got` it is ours or the phone network's to finish; `choose` the business is
#: approved and buys its own (D-1134). `done` once it has one.
NumberState = Literal[
    "locked", "add_credit", "ask", "send_certificate", "being_got", "choose", "done"
]
SwitchState = Literal["todo", "done"]
AcceptState = Literal["todo", "done"]
GuideStep = Literal["verify", "number", "switch_on", "done"]

_VERIFY_OF_KYC: Final[dict[str, VerifyState]] = {
    "verified": "done",
    "submitted": "in_review",
    "in_review": "in_review",
    "rejected": "needs_attention",
    "expired": "needs_attention",
}


@dataclass(frozen=True, slots=True)
class GuideMarker:
    owed_at: datetime
    finished_at: datetime | None
    dismissed_at: datetime | None

    @property
    def due(self) -> bool:
        return self.finished_at is None and self.dismissed_at is None


@dataclass(frozen=True, slots=True)
class GoLive:
    marker: GuideMarker | None
    verify: VerifyState
    #: The agreements going live needs (`assert_agreements_accepted`).
    agreements: AcceptState
    #: The no-cold-calls pledge every outbound call needs; inbound never waits on it.
    pledge: AcceptState
    number: NumberState
    numbers: int
    switch_on: SwitchState
    live_agents: int
    #: Inbound lines put live on at least one of the account's numbers.
    live_lines: int = 0

    @property
    def current(self) -> GuideStep:
        """The first owner step not done. Switching an agent on needs the agreements as well
        as the business check, so both close the first step; the pledge does not, because an
        agent that only answers calls never needs it."""
        if self.verify != "done" or self.agreements != "done":
            return "verify"
        if self.number != "done":
            return "number"
        if self.switch_on != "done":
            return "switch_on"
        return "done"


async def asked_number_state(
    session: AsyncSession, *, tenant_id: UUID, verified: bool
) -> NumberState:
    """Where an account without a number stands: the number is asked for, and its state is
    the new number's journey."""
    if await trial_blocker(session, tenant_id=tenant_id, locked="numbers") is not None:
        return "add_credit"
    if not verified:
        return "locked"
    journey = await read_journey(session, tenant_id=tenant_id)
    if journey.buys_for_itself:
        return "choose"
    if journey.task is None:
        # Nothing to ask for while its papers are on their way by themselves.
        going = await read_verdict(session, tenant_id=tenant_id)
        return "being_got" if going in ("send", "unanswered", "already_filed") else "ask"
    return "send_certificate" if journey.step == "certificate" else "being_got"


async def read_marker(session: AsyncSession, *, tenant_id: UUID) -> GuideMarker | None:
    row = (
        await session.execute(
            text(
                "SELECT owed_at, finished_at, dismissed_at FROM go_live_guides "
                "WHERE tenant_id = :tid"
            ),
            {"tid": tenant_id},
        )
    ).first()
    return (
        None
        if row is None
        else GuideMarker(owed_at=row[0], finished_at=row[1], dismissed_at=row[2])
    )


#: A number on a calling platform not in use answers nobody here (D-1097), so it finishes no
#: step. One outside every platform (no provider, or the client's own) still counts.
_USABLE_SQL: Final = "(n.provider IS NULL OR n.provider <> ALL(:elsewhere))"


def _providers_elsewhere() -> list[str]:
    selected = ENGINE_NUMBER_PROVIDER.get(get_settings().engine)
    if selected is None:
        return []
    return [p for p in ENGINE_NUMBER_PROVIDER.values() if p != selected]


async def read_go_live(session: AsyncSession, *, tenant_id: UUID) -> GoLive:
    """The guide's state, in the caller's tenant session."""
    marker = await read_marker(session, tenant_id=tenant_id)
    kyc = await read_kyc(session, tenant_id=tenant_id)
    verify = _VERIFY_OF_KYC.get(kyc.status or "", "todo")
    agreements: AcceptState = (
        "done" if await agreements_blocker(session, tenant_id=tenant_id) is None else "todo"
    )
    pledge: AcceptState = (
        "done" if await pledge_blocker(session, tenant_id=tenant_id) is None else "todo"
    )
    elsewhere = _providers_elsewhere()
    numbers = int(
        (
            await session.execute(
                text(
                    "SELECT count(*) FROM phone_numbers n WHERE n.tenant_id = :tid "
                    f"AND n.released_at IS NULL AND {_USABLE_SQL}"
                ),
                {"tid": tenant_id, "elsewhere": elsewhere},
            )
        ).scalar_one()
    )
    number: NumberState = (
        "done"
        if numbers
        else await asked_number_state(session, tenant_id=tenant_id, verified=kyc.is_verified)
    )
    live, answering_agents = (
        await session.execute(
            text(
                "SELECT count(*), count(*) FILTER (WHERE inbound_silence_reason IS DISTINCT "
                "FROM :truthful) FROM agents WHERE tenant_id = :tid AND deleted_at IS NULL "
                "AND status = 'live'"
            ),
            {"tid": tenant_id, "truthful": INBOUND_SILENCE_TRUTHFUL_ANSWER},
        )
    ).one()
    # A number answers with its line (D-997), but routing releases a number whose line's agent
    # is not live or is under the compliance silence (`agents/service._LINE_ANSWERS_SQL`), so a
    # line counts only once its agent may answer too. Counting the line alone would mark the
    # step done while callers hear nothing.
    live_lines = int(
        (
            await session.execute(
                text(
                    "SELECT count(DISTINCT l.id) FROM inbound_lines l "
                    "JOIN agents a ON a.id = l.agent_id AND a.deleted_at IS NULL "
                    "AND a.status = 'live' AND a.inbound_silence_reason IS DISTINCT FROM :truthful "
                    "JOIN phone_numbers n ON n.inbound_line_id = l.id AND n.released_at IS NULL "
                    f"AND {_USABLE_SQL} "
                    "WHERE l.tenant_id = :tid AND l.archived_at IS NULL "
                    "AND l.published_at IS NOT NULL AND l.engine_agent_ref IS NOT NULL"
                ),
                {
                    "tid": tenant_id,
                    "truthful": INBOUND_SILENCE_TRUTHFUL_ANSWER,
                    "elsewhere": elsewhere,
                },
            )
        ).scalar_one()
    )
    # An account with lines takes calls only through them, so an agent switched on with no
    # line live on a number answers nobody; an account without lines still answers by agent.
    has_lines = (
        await session.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM inbound_lines "
                "WHERE tenant_id = :tid AND archived_at IS NULL)"
            ),
            {"tid": tenant_id},
        )
    ).scalar_one()
    answering = live_lines if has_lines else int(answering_agents)
    return GoLive(
        marker=marker,
        verify=verify,
        agreements=agreements,
        pledge=pledge,
        number=number,
        numbers=numbers,
        switch_on="done" if answering > 0 else "todo",
        live_agents=int(live),
        live_lines=live_lines,
    )


Marker = Literal["finished", "dismissed"]


async def mark(session: AsyncSession, *, tenant_id: UUID, marker: Marker) -> bool:
    """The owner finished the guide or put it aside. True when a row changed; an account
    owed no guide (it has not paid) changes nothing."""
    result = await session.execute(
        text(_FINISH_SQL if marker == "finished" else _DISMISS_SQL),
        {"tid": tenant_id, "at": datetime.now(UTC)},
    )
    return result.first() is not None


_FINISH_SQL: Final = (
    "UPDATE go_live_guides SET finished_at = COALESCE(finished_at, :at), updated_at = now() "
    "WHERE tenant_id = :tid RETURNING id"
)
_DISMISS_SQL: Final = (
    "UPDATE go_live_guides SET dismissed_at = COALESCE(dismissed_at, :at), updated_at = now() "
    "WHERE tenant_id = :tid RETURNING id"
)


__all__ = [
    "AcceptState",
    "GoLive",
    "GuideMarker",
    "GuideStep",
    "Marker",
    "NumberState",
    "SwitchState",
    "VerifyState",
    "asked_number_state",
    "mark",
    "read_go_live",
    "read_marker",
]

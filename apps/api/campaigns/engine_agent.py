"""A campaign's own engine agent (D-1003, Phase 2 of `docs/design/CAMPAIGN-WORKER-PLAN.md`).

The campaign is the worker and its agent the voice (founder, 16 Nov 2026). Start used to put
the campaign's script on the agent itself, so a number the agent answered heard the campaign
and a second campaign in the same voice was refused. Each campaign now speaks through an
engine agent of its own, built from its agent's config over its own script and settings
(`agents/service.campaign_config`), the way an inbound line does (D-997):

* Start publishes it (`put_campaign_live`), and so does a scheduled start when it fires, never
  when it is set (D-1010, `campaigns/scheduling.claim_slot_at_start`); Pause keeps it so Resume
  dials at once, and Stop, completion, a repeat's run ending, Unschedule and Archive retire it
  (`end_campaign_agent`), freeing the workspace's agent allowance;
* every dial of the campaign rings through it (`dial_for`), on a number lent to it for the
  call, so the agent's own engine agent and the numbers it answers are never touched;
* the campaign's Test call rings it too (`campaign_test_dial`), published as a test holder;
* a call to a person the campaign produced, once it has ended (a call-back it promised, Call
  again, a follow-up's call), holds one again for that call (`hold_for_direct_call`), given
  back once the call is over (`give_back_unneeded`).

Why an engine agent per campaign rather than the script sent with each call: a per-call
override holds 4,000 characters and replaces the built-in call rules
(`thinnest-findings/mirror/snapshots/2026-10-07/pages/api-reference/calls/place-call.md:
1283-1289`), while one agent's instructions hold 20,000 (`agents/update-agent.md:426-431`).
The cost is the per-workspace agent allowance, counted before each new one is made
(`agents/service._refuse_if_allowance_full`).
"""

from __future__ import annotations

from datetime import timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents import service as agents_service
from apps.api.agents.service import (
    CAMPAIGN_AGENT_UNNEEDED_WHERE,
    CAMPAIGN_HOLDING_STATUSES,
    CampaignDial,
)
from apps.api.agents.workspace_slots import (
    DIRECT_CALL_LEAD,
    ENGINE_AGENT_ALLOWANCE_FULL_RULE,
    SLOTS_FULL_CODES,
    EngineAgentAllowanceFull,
    allowance_remediation,
    allowance_sentence,
)
from apps.api.callbacks.service import CAMPAIGN_STOPPED_REASON, CAMPAIGN_STOPPED_RULE
from apps.api.compliance.trial_access import refuse_on_trial
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.db.session import tenant_session

log = get_logger(__name__)


#: A campaign with something of its own to say: its own script (D-992) or its own settings
#: (D-994). One with neither (made before D-992, or a Pip dialling plan) says exactly what
#: its agent says, so it dials through the agent's own engine agent, as it always did, and
#: takes none of the workspace's allowance — but only while that agent still holds one: an
#: agent holds no engine agent of its own since D-1019, so its campaign publishes one.
_SPEAKS_ITS_OWN_SQL = (
    "SELECT script IS NOT NULL OR COALESCE(settings_overrides, '{}'::jsonb) <> '{}'::jsonb "
    "FROM campaigns WHERE id = :cid"
)

#: Whether the campaign's agent holds an engine agent of its own (published before D-1019),
#: the only thing a campaign can dial through besides its own.
_AGENT_HOLDS_ONE_SQL = (
    "SELECT a.engine_agent_ref IS NOT NULL AND a.engine_agent_ref <> '' "
    "FROM campaigns c JOIN agents a ON a.id = c.agent_id WHERE c.id = :cid"
)

#: Whether the campaign holds an engine agent now. One that does is republished even when it
#: no longer has anything of its own (its last override cleared while it runs): `dial_for`
#: keeps ringing a held engine agent, so leaving it unpublished would keep the old settings
#: on its calls.
_HOLDS_ONE_SQL = "SELECT engine_agent_ref IS NOT NULL FROM campaigns WHERE id = :cid"


async def speaks_its_own(session: AsyncSession, campaign_id: UUID) -> bool:
    """See `_SPEAKS_ITS_OWN_SQL`."""
    return bool((await session.execute(text(_SPEAKS_ITS_OWN_SQL), {"cid": campaign_id})).scalar())


async def _agent_holds_one(session: AsyncSession, campaign_id: UUID) -> bool:
    """See `_AGENT_HOLDS_ONE_SQL`."""
    return bool((await session.execute(text(_AGENT_HOLDS_ONE_SQL), {"cid": campaign_id})).scalar())


async def needs_its_own(session: AsyncSession, campaign_id: UUID) -> bool:
    """Whether the campaign must dial through an engine agent of its own: it says something of
    its own, it already holds one, or its agent holds none to dial through (D-1019)."""
    return (
        await speaks_its_own(session, campaign_id)
        or bool((await session.execute(text(_HOLDS_ONE_SQL), {"cid": campaign_id})).scalar())
        or not await _agent_holds_one(session, campaign_id)
    )


async def put_campaign_live(
    *, tenant_id: UUID, campaign_id: UUID, require_holding: bool = False
) -> str | None:
    """Every start's publish (`campaigns/service.put_live_for_start`), and an edit's: the
    campaign's own engine agent is created or brought up to date and read back, in its own
    committed transaction, so the dial that follows rings what the campaign says now. A
    free-trial account is refused with the step that opens campaigns, before anything reaches
    the calling platform. None for a campaign that says what its agent says (`speaks_its_own`),
    holds no engine agent yet and whose agent still holds its own (`needs_its_own`), which it
    dials through until R3 of D-1019.

    `require_holding`: only bring an engine agent the campaign holds while it runs or is
    paused up to date (an edit, a re-woven opening), re-asked under the publish's row lock;
    None, with nothing made, for one stopped or given back meanwhile."""
    async with tenant_session(tenant_id) as session:
        await refuse_on_trial(session, tenant_id=tenant_id, locked="campaigns")
        if not await needs_its_own(session, campaign_id):
            return None
        ref = await agents_service.publish_campaign_agent(
            session, tenant_id=tenant_id, campaign_id=campaign_id, require_holding=require_holding
        )
        if ref is None:
            return None
        # The agent's script version a campaign put live (before D-1003) no longer
        # describes anything: the agent's own script is untouched.
        await session.execute(
            text(
                "UPDATE campaigns SET script_live_version = NULL "
                "WHERE id = :cid AND script_live_version IS NOT NULL"
            ),
            {"cid": campaign_id},
        )
    return ref


async def check_before_schedule(
    session: AsyncSession, *, tenant_id: UUID, campaign_id: UUID
) -> None:
    """What Schedule refuses without making anything (D-1010): a free-trial account, and for a
    campaign that will need an engine agent of its own, every refusal its publish makes before
    the platform (`agents/service.check_campaign_publishable`). The engine agent, and the
    workspace slot it takes, are claimed when the start fires."""
    await refuse_on_trial(session, tenant_id=tenant_id, locked="campaigns")
    if await needs_its_own(session, campaign_id):
        await agents_service.check_campaign_publishable(
            session, tenant_id=tenant_id, campaign_id=campaign_id
        )


async def campaign_test_dial(
    *, tenant_id: UUID, campaign_id: UUID, in_client: bool = False
) -> CampaignDial:
    """Get the campaign's engine agent ready for the owner's test call, in its own committed
    transaction before the dial (`inbound/publish.line_test_dial`'s shape). Published as a
    test holder (`publish_campaign_agent(test=True)`), whatever the campaign's state: in our
    developer workspace, where the shared test line rings, unless the campaign is running or
    paused, when it is tested on its own engine agent in the client's workspace (D-1018,
    `campaign_test_in_developer`), or `in_client` (a paying account with a number of its own,
    D-1020), when it is made there and rings from the campaign's number. The dial reads
    `CampaignDial.developer` for its line."""
    async with tenant_session(tenant_id) as session:
        ref = await agents_service.publish_campaign_agent(
            session, tenant_id=tenant_id, campaign_id=campaign_id, test=True, in_client=in_client
        )
        assert ref is not None  # None only under `require_holding`
        # Read under the campaign row lock the publish took, so it is the publish's answer.
        in_developer = not in_client and await agents_service.campaign_test_in_developer(
            session, campaign_id=campaign_id
        )
    return CampaignDial(ref=ref, campaign_id=campaign_id, developer=in_developer)


async def dial_for(*, tenant_id: UUID, campaign_id: UUID) -> CampaignDial | None:
    """The engine agent a campaign's next dial rings through, or None for its agent's own.

    A campaign going with none of its own (one running at deploy, before D-1003, or one whose
    Start could not finish) has it published now, in its own transaction. None for a campaign
    that dials through its agent's own engine agent (`needs_its_own`), and for one that put
    its script on its agent before D-1003 (`campaigns.agent_held_at`) whose own engine agent
    cannot be made yet (the workspace's allowance is full, the platform refused) while that
    agent still holds one: it still speaks the campaign's script, so the campaign keeps
    dialling through it exactly as before rather than dropping a call, and the hourly sweep
    gives that agent its own script back only once the campaign has its own. Any other
    failure is raised: the campaign does not dial."""
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT c.engine_agent_ref, c.status, c.agent_held_at IS NOT NULL "
                    "AND a.engine_agent_ref IS NOT NULL AND a.engine_agent_ref <> '' "
                    "FROM campaigns c JOIN agents a ON a.id = c.agent_id "
                    "WHERE c.id = :cid AND c.archived_at IS NULL"
                ),
                {"cid": campaign_id},
            )
        ).first()
    if row is None:
        raise ProblemError.not_found("Campaign")
    if row[0] and str(row[1]) in CAMPAIGN_HOLDING_STATUSES:
        return CampaignDial(ref=str(row[0]), campaign_id=campaign_id)
    try:
        ref = await put_campaign_live(tenant_id=tenant_id, campaign_id=campaign_id)
        if ref is None:
            return None
    except Exception as exc:
        if not row[2]:
            raise
        log.warning(
            "campaign_dials_through_its_agent_until_its_own",
            extra={
                "campaign_id": str(campaign_id),
                "reason": exc.code if isinstance(exc, ProblemError) else type(exc).__name__,
            },
        )
        return None
    log.info("campaign_engine_agent_published_for_dial", extra={"campaign_id": str(campaign_id)})
    return CampaignDial(ref=ref, campaign_id=campaign_id)


async def hold_for_direct_call(*, tenant_id: UUID, campaign_id: UUID) -> str:
    """Give a campaign that holds no engine agent one for a single call to a person it
    produced (`agents/dial_through` step e): a call-back it promised, Call again, a
    follow-up's call. Published as at Start, in the client's workspace and counted against
    its allowance, in its own committed transaction before the dial; given back once the call
    is over (`give_back_unneeded`). Returns the engine agent's ref.

    Why for the call rather than keeping the engine agent while the campaign still owes
    call-backs: one can be booked days ahead, and holding one of the workspace's setups (2 on
    pay-as-you-go) all that time would refuse the owner's next Start or line for a call that
    lasts minutes; it would also do nothing for a call-back whose campaign had already ended.
    The cost is a publish per call.

    The campaign is read again under its row lock, taken after the tenant knowledge lock as
    `publish_campaign_agent` takes them: one archived or stopped since the resolver read it
    is refused and never reopened. No free setup is refused
    `ENGINE_AGENT_ALLOWANCE_FULL_RULE`, said for this call and naming what to free; idle test
    holders are given back first, as for a Start."""
    # Imported here: `kb.service` imports `agents.t0`, which imports `agents.service`.
    from apps.api.kb.service import lock_tenant_knowledge

    try:
        async with tenant_session(tenant_id) as session:
            await lock_tenant_knowledge(session, tenant_id=tenant_id)
            state = (
                await session.execute(
                    text(
                        "SELECT status, archived_at IS NOT NULL FROM campaigns "
                        "WHERE id = :cid FOR UPDATE"
                    ),
                    {"cid": campaign_id},
                )
            ).first()
            if state is None or state[1]:
                raise ProblemError.not_found("Campaign")
            if str(state[0]) == "cancelled":
                raise ProblemError.business_rule(CAMPAIGN_STOPPED_RULE, CAMPAIGN_STOPPED_REASON)
            ref = await agents_service.publish_campaign_agent(
                session, tenant_id=tenant_id, campaign_id=campaign_id
            )
    except ProblemError as refused:
        if refused.code not in SLOTS_FULL_CODES:
            raise
        raise _no_free_setup(refused) from refused
    assert ref is not None  # None only under `require_holding`
    log.info("campaign_engine_agent_held_for_direct_call", extra={"campaign_id": str(campaign_id)})
    return ref


def _no_free_setup(refused: ProblemError) -> ProblemError:
    """A full workspace's refusal, said for a call to one person. Our own count carries who
    holds the setups; the platform's refusal (`ENGINE_AGENT_ALLOWANCE_USED_CODE`) does not."""
    full = refused.extensions
    if isinstance(full, EngineAgentAllowanceFull):
        return ProblemError.business_rule(
            ENGINE_AGENT_ALLOWANCE_FULL_RULE,
            allowance_sentence(DIRECT_CALL_LEAD, full.limit, full.holders),
            remediation=allowance_remediation(full.holders),
        )
    return ProblemError.business_rule(
        ENGINE_AGENT_ALLOWANCE_FULL_RULE,
        f"{DIRECT_CALL_LEAD} Your account has none free.",
        remediation=allowance_remediation([]),
    )


#: Candidates only, read without a lock: each is asked again under its row lock.
_UNNEEDED_SQL = f"SELECT id FROM campaigns WHERE {CAMPAIGN_AGENT_UNNEEDED_WHERE} ORDER BY id"
#: The ones a direct call holds: ended campaigns, which no Start is publishing, so the row
#: lock the retire takes is not queued behind a publish at the platform.
_ENDED_UNNEEDED_SQL = (
    "SELECT id FROM campaigns WHERE status IN ('completed', 'cancelled') "
    f"AND {CAMPAIGN_AGENT_UNNEEDED_WHERE} ORDER BY id"
)


async def give_back_unneeded(
    session: AsyncSession, *, tenant_id: UUID, idle: timedelta, ended_only: bool = False
) -> int:
    """Retire every engine agent this account's campaigns no longer need
    (`CAMPAIGN_AGENT_UNNEEDED_WHERE`), each asked again under its row lock and kept while a
    call on it may still be connected (`agents/service.retire_campaign_agent`). `idle` is how
    long a campaign not started may keep a test holder unused. Run hourly by the sweep, and
    with `ended_only` by every call-back tick that visits the account, which gives a direct
    call's engine agent back soon after its call ends. Returns how many were retired."""
    seconds = idle.total_seconds()
    rows = (
        await session.execute(
            text(_ENDED_UNNEEDED_SQL if ended_only else _UNNEEDED_SQL),
            {"holding": list(CAMPAIGN_HOLDING_STATUSES), "idle": seconds},
        )
    ).scalars()
    retired = 0
    for campaign_id in list(rows):
        if await agents_service.retire_campaign_agent(
            session, tenant_id=tenant_id, campaign_id=UUID(str(campaign_id)), idle_seconds=seconds
        ):
            retired += 1
    return retired


async def end_campaign_agent(
    session: AsyncSession, *, campaign_id: UUID, deleting: bool = False
) -> bool:
    """A campaign stopped, completed, unscheduled, archived or about to be deleted gives its
    engine agent back, in the caller's transaction (`agents/service.retire_campaign_agent`).
    True when it had one. A campaign still going keeps it; the hourly sweep
    (`workers/campaign_engine_agents`) retires any a path here missed."""
    row = (
        await session.execute(
            text(
                "SELECT tenant_id, status, archived_at IS NOT NULL, engine_agent_ref IS NOT NULL "
                "FROM campaigns WHERE id = :cid"
            ),
            {"cid": campaign_id},
        )
    ).first()
    if row is None or not row[3]:
        return False
    if not deleting and str(row[1]) in CAMPAIGN_HOLDING_STATUSES and not row[2]:
        return False
    return (
        await agents_service.retire_campaign_agent(
            session, tenant_id=UUID(str(row[0])), campaign_id=campaign_id
        )
        is not None
    )


__all__ = [
    "campaign_test_dial",
    "check_before_schedule",
    "dial_for",
    "end_campaign_agent",
    "give_back_unneeded",
    "hold_for_direct_call",
    "needs_its_own",
    "put_campaign_live",
]

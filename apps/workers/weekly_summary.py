"""The Monday run writing each account's weekly summary (`campaigns/weekly_summary`).

One model call per account per IST week (two when the first answer needs its repair), on the
background leg (`background_leg`: our Gemini
first, Azure only where configured, never the Sarvam standby, whose terms permit training on
its inputs). The input is `WeekFigures`, counts and the account's own campaign and step names,
never a transcript (hard rule 6), and it waits for the owner to have turned Pip on, as every
background read of account content does (`account_content_may_reach_models`).

IDEMPOTENCY. Each account is written inside one transaction holding a transaction-scoped
advisory lock on (account, week): a retried or overlapping run either waits out the first or
finds its row (`has_summary`) and pays for nothing. The row and its `usage_events` row commit
together, so a paragraph we paid for is never off the books (hard rule 7); the spend is ours,
`ASSIST_FEATURE_WEEKLY_SUMMARY` is absorbed.

The schedule does not decide the week: `closed_week` converts the firing instant to IST and
only ever names the week that has ended.

THE CHECK. The answer is held to the facts it was given (`insight_check.problems`: no number
the facts lack, none spelled out, the week's calls said, a rate never without its base, no
provider named). A failing answer gets the console's `weekly_summary_repairs` (one as
shipped), each told only which digits and fact keys are wrong; one still failing is
replaced by `weekly_summary.composed_summary`, written by our code from the same facts. A
bad paragraph is never stored, and the owner still gets the week.

Temperature 0.2: the job is restating given facts, where a low temperature is the vendor's
advice for "a more deterministic or less open-ended response" (Gemini prompting strategies,
aistudio.google.com/docs/prompting-strategies, read 29 Nov 2026). No `reasoning_effort` is
sent: the Azure rung's model takes none, and on Gemini the platform model's default applies
(gemini-2.5-flash-lite thinks "Off" by default, aistudio.google.com/docs/thinking, read
29 Nov 2026), which suits a task with nothing to work out.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Final
from uuid import UUID

import httpx
from arq import Retry
from calevate_shared.backoff import jittered_delay_s, ladder_delay_s
from calevate_shared.config import setting_default
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.billing.ai_quota import new_assist_ref, platform_brake_tripped, record_ai_assist_usage
from apps.api.billing.models import ASSIST_FEATURE_WEEKLY_SUMMARY
from apps.api.campaigns import weekly_summary
from apps.api.copilot.consent import account_content_may_reach_models
from apps.api.core import provider_health
from apps.api.core.alerting import alert
from apps.api.core.logging import get_logger
from apps.api.core.queue import WORKER_MAX_TRIES, job_try
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session, untenanted_session
from apps.workers import chat, insight_check
from apps.workers.background_leg import BackgroundLeg, background_leg
from apps.workers.extraction import azure_credentials
from apps.workers.fleet_walk import FLEET_CURSOR_KEY, WalkBudget, resumed_walk

log = get_logger(__name__)

#: Monday 07:50 IST (`settings.CRON_TIMEZONE`): after the week closed at midnight and after
#: the QA draw at 07:20, before an owner opens the console.
SUMMARY_WEEKDAY: Final = 0
SUMMARY_HOUR: Final = 7
SUMMARY_MINUTE: Final = 50

#: Accounts written per run; the rest are reached the next Monday, because the walk resumes
#: after the last account a run reached (`fleet_walk.resumed_walk`).
MAX_TENANTS_PER_RUN: Final = 500
SUMMARY_TIMEOUT_S: Final = 60.0
#: About 80 words of English, with room: the paragraph is cut to the column's limit anyway.
SUMMARY_MAX_TOKENS: Final = 300
#: Repairs after a first answer that fails `insight_check`, then our own paragraph is used:
#: the console's `weekly_summary_repairs`, whose shipped default this is.
REPAIRS: Final[int] = setting_default("weekly_summary_repairs")
REPAIR_ASK: Final = (
    "That paragraph does not keep to the facts. Write it again, keeping every rule, and fix "
    "these:\n"
)

#: Seconds before each retry of a run that left an account without its week: the next Monday
#: writes the next week, so what this run does not write is never written.
RETRY_BACKOFF_S: Final = (300.0, 900.0)

#: The walk's name for its resume cursor.
WALK: Final = "weekly_summary"
WALK_CURSOR_KEY: Final = FLEET_CURSOR_KEY.format(walk=WALK)

_TENANTS_SQL: Final = "SELECT DISTINCT tenant_id FROM engine_agent_routes WHERE active"
_LOCK_SQL: Final = "SELECT pg_try_advisory_xact_lock(hashtext(:key))"


async def summarise_tenant(tenant_id: UUID, *, leg: BackgroundLeg, moment: datetime) -> str:
    """One account's week → its stored summary. Returns what happened, for the run's log."""
    async with tenant_session(tenant_id) as session:
        if not await account_content_may_reach_models(session, tenant_id=tenant_id):
            return "pip_off"
        monday, _, _ = weekly_summary.closed_week(moment)
        locked = (
            await session.execute(
                text(_LOCK_SQL), {"key": f"weekly_summary:{tenant_id}:{monday.isoformat()}"}
            )
        ).scalar()
        if not locked or await weekly_summary.has_summary(session, monday):
            return "done"
        figures = await weekly_summary.week_figures(session, moment)
        if figures.calls < weekly_summary.MIN_CALLS:
            return "quiet"
        facts = weekly_summary.insight_facts(figures)
        messages: list[chat.ChatMessage] = [
            {"role": "system", "content": weekly_summary.SYSTEM_PROMPT},
            {"role": "user", "content": weekly_summary.prompt_facts(figures)},
        ]
        summary, result, found = "", "composed", 0
        for attempt in range(1 + get_settings().weekly_summary_repairs):
            try:
                async with provider_health.watch(
                    "weekly_summary", chat.provider_of(leg.leg), model=leg.leg.wire_model
                ):
                    outcome, tier = await leg.complete(
                        messages,
                        timeout_s=SUMMARY_TIMEOUT_S,
                        task="weekly_summary",
                        max_tokens=SUMMARY_MAX_TOKENS,
                    )
            except (httpx.HTTPError, TimeoutError):
                if attempt == 0:
                    raise
                # A repair that fails must not roll back this transaction: the answers
                # before it are paid for and metered in it (hard rule 7). Our own
                # paragraph stands in, as for a repair that kept failing its check.
                break
            await _meter(session, tenant_id=tenant_id, leg=leg, outcome=outcome, tier=tier)
            candidate = weekly_summary.clean_summary(outcome.content)
            problems = insight_check.problems(
                candidate,
                facts,
                required=weekly_summary.REQUIRED_FACTS,
                pairs=weekly_summary.PAIRED_FACTS,
            )
            if not problems:
                summary, result = candidate, "written" if attempt == 0 else "repaired"
                break
            found += len(problems)
            messages = [
                *messages,
                {"role": "assistant", "content": candidate},
                {"role": "user", "content": REPAIR_ASK + "\n".join(problems)},
            ]
        if not summary:
            summary = weekly_summary.composed_summary(figures)
        await weekly_summary.store(
            session, tenant_id=tenant_id, figures=figures, summary=summary, model=leg.meter_model
        )
        # Counts only: a problem's text names digits and fact keys, the paragraph none of it.
        log.info(
            "weekly_summary_checked",
            extra={"tenant_id": str(tenant_id), "result": result, "problems": found},
        )
        return result


async def _meter(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    leg: BackgroundLeg,
    outcome: chat.ChatOutcome,
    tier: chat.ServiceTier,
) -> None:
    """Every answer paid for is on the ledger, the repaired one too (hard rule 7)."""
    if outcome.usage is None:
        alert(
            "CORE_LOGIC",
            "weekly_summary_unmeterable",
            detail=(
                "A weekly summary was paid for and the provider returned no usage block, "
                "so it could not be metered. Nothing was estimated."
            ),
            tenant_id=str(tenant_id),
        )
        return
    await record_ai_assist_usage(
        session,
        tenant_id=tenant_id,
        ref=new_assist_ref(),
        tokens_in=outcome.usage.prompt_tokens,
        tokens_out=outcome.usage.output_tokens,
        cached_tokens_in=outcome.usage.cached_tokens_in,
        model=leg.meter_model,
        feature=ASSIST_FEATURE_WEEKLY_SUMMARY,
        service_tier=tier,
    )


async def live_tenants(session: AsyncSession) -> list[UUID]:
    """Every account with a live agent, from the global route table."""
    return [UUID(str(row)) for row in (await session.execute(text(_TENANTS_SQL))).scalars()]


async def write_weekly_summaries(ctx: dict[str, Any]) -> str:
    """Weekly. Each account with a live agent gets one paragraph about the week that closed."""
    leg = background_leg(azure_credentials(), call="weekly_summary")
    if leg is None:
        log.info("weekly_summary_no_provider")
        return "no_provider"
    try:
        async with untenanted_session() as session:
            tenants = await live_tenants(session)
            brake = await platform_brake_tripped(session)
    except Exception as failure:
        attempt = job_try(ctx)
        if attempt < WORKER_MAX_TRIES:
            raise Retry(defer=jittered_delay_s(attempt * 30)) from failure
        alert(
            "WORKER_TERMINAL",
            "weekly_summary_worklist_failed",
            detail="the weekly summary run could not read which accounts have live agents",
            error=type(failure).__name__,
        )
        raise
    if brake:
        log.warning("weekly_summary_brake_tripped")
        return "brake_tripped"

    moment = datetime.now(UTC)
    clock = WalkBudget()
    tally: dict[str, int] = {}
    failed = reached = 0
    # Resumed after the last account the previous run reached: a fixed order cut by the cap
    # or the time budget would leave the same accounts without a summary every week.
    async for tenant_id in resumed_walk(WALK, tenants, clock):
        if reached >= MAX_TENANTS_PER_RUN:
            break
        reached += 1
        try:
            result = await summarise_tenant(tenant_id, leg=leg, moment=moment)
        except (httpx.HTTPError, TimeoutError) as failure:
            log.warning(
                "weekly_summary_provider_failed",
                extra={"tenant_id": str(tenant_id), "error": type(failure).__name__},
            )
            result = "provider_failed"
        except Exception:
            log.exception("weekly_summary_tenant_failed", extra={"tenant_id": str(tenant_id)})
            failed += 1
            continue
        tally[result] = tally.get(result, 0) + 1
    unanswered = tally.get("provider_failed", 0)
    if failed or unanswered or clock.exhausted:
        attempt = job_try(ctx)
        if attempt < WORKER_MAX_TRIES:
            # An account already written is found by its row and pays for nothing again.
            raise Retry(defer=ladder_delay_s(RETRY_BACKOFF_S, attempt))
        alert(
            "WORKER_TERMINAL",
            "weekly_summary_sweep_incomplete",
            detail=(
                f"{failed} of {len(tenants)} account(s) failed the weekly summary run and "
                f"{unanswered} got no answer from the model after {attempt} tries"
                + ("; the run ran out of time before the rest" if clock.exhausted else "")
            ),
        )
    log.info("weekly_summary_tick", extra={"tenants": len(tenants), **tally})
    return " ".join(f"{key}={value}" for key, value in sorted(tally.items())) or "none"


__all__ = [
    "MAX_TENANTS_PER_RUN",
    "SUMMARY_HOUR",
    "SUMMARY_MINUTE",
    "SUMMARY_WEEKDAY",
    "summarise_tenant",
    "write_weekly_summaries",
]

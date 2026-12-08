"""The jobs that keep a bought phone number from costing money nobody can see (D-537),
and the one that collects its rental from the client (D-665).

    meter_number_rentals      daily, IST — records what each number cost this month, once
    reconcile_engine_numbers  daily — finds a rental nothing here knows about
    renew_number_rentals      daily — collects each client-priced number's current period

**WHY A CRON AT ALL, WHEN EVERY OTHER COST IN THIS SYSTEM IS EVENT-DRIVEN.** A call
produces a webhook, and the webhook produces a ledger row; a phone number produces
nothing. The vendor debits its own wallet on a renewal date we do not observe and issues
no event, so the only way a monthly cost enters this ledger is that we go and write it.
That is exactly the shape a cron is for, and it is also why the reconciliation job beside
it is not optional: a cron writes what it can SEE, and a number we bought and failed to
record is invisible to it for ever while renewing every month.

WHAT MAKES THIS SAFE TO RUN TWICE
----------------------------------
`billing/number_rental.record_number_rental` is idempotent in the DATABASE on
`number_rental:<number_id>:<YYYY-MM>` — a partial unique index, not an `if` — so a retried
job, two workers, or a manual re-run all produce one row per number per month. The job's
own report distinguishes rows it WROTE from replays, because a job that says "metered 40"
when 39 were replays is a job whose output means nothing.

**THE MONTH IS THE ONE THE JOB IS RUNNING IN, IST, RECORDED ON ITS FIRST RUN IN IT.** The
vendor charges a whole month on the number's own renewal date, which differs per number
and which `GET /phone-numbers/all` reports only as a human string ("17th Dec, 2024",
`get_all.md:88-91`). Metering on each number's own renewal date would need that string
parsed, which is a vendor format nobody has verified; metering the whole estate once per
IST billing month costs the same rupees over any number's lifetime, lands in the month a
client's statement is drawn for, and needs no unverified parsing. The cron runs daily so a
missed 1st is caught up the next day; every other run of the month is a replay. What it is
NOT is a proration: a number bought on the 28th is charged a full month, because the
vendor charged us a full month.

A ZERO-BALANCE OR MISSING PRICE IS AN ALARM, NOT A SKIP. A number with no
`monthly_rental_usd` is one whose cost we could not read; recording ₹0 would put a
permanent lie into an append-only ledger, and skipping it silently is the leak this whole
job exists to close. So it is counted and alarmed, and the row is simply absent — which
`reconcile_engine_numbers` then also sees.

HARD RULE 1, AND THE THING THAT ACTUALLY BIT
--------------------------------------------
Both jobs need the whole estate, across tenants, and neither may use the admin DB role.
`phone_numbers` is FORCE-RLS'd, so an `untenanted_session` reads zero rows from it, and
`SET LOCAL row_security = off` is not available either — the app role holds no BYPASSRLS,
and Postgres answers *"query would be affected by row-level security policy"*. That was
measured, not reasoned about: the first version of this file did exactly that and failed
on the first tick.

So the shape is the one every fleet walk in this package already uses — `qa_sampling`,
`topup_settlement`, `trials`, `dispatcher` — and it is the ONLY thing the admin role is
used for here: **one `admin_session` that reads the DIRECTORY (`SELECT id FROM
organizations`) and nothing else, then a `tenant_session` per tenant for every row that is
actually about a client.** No client data is read under the admin role and nothing is
written under it. `organizations` is the right directory rather than the
`engine_agent_routes` roster the retention sweep walks: a tenant can hold a bought number
before it has ever published an agent, so that roster would miss exactly the account that
was set up yesterday and is already being charged.

HARD RULE 6: ids and counts in every log line and every alarm. No E.164 anywhere.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import asdict
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Final
from uuid import UUID

from arq import Retry
from calevate_shared.backoff import ladder_delay_s
from calevate_shared.carrier import ENGINE_NUMBER_PROVIDER
from sqlalchemy import text

from apps.api.agents.models import number_on_hold_sql
from apps.api.billing.cost_attestations import ENGINE_NUMBER_RENT_SUBJECTS, attested_cost
from apps.api.billing.engine_minutes import wallet_topup_fee
from apps.api.billing.number_rental import (
    collect_number_rental,
    ist_date,
    record_engine_number_rental,
    record_number_rental,
    rental_period_start,
    today_ist,
)
from apps.api.billing.service import current_billing_month
from apps.api.campaigns.engine_numbers import (
    alarm_lapsed_business_details,
    engine_number_provider,
    is_platform_line,
    price_recorded_number,
    read_business_details,
    reconcile_engine_number_attachments,
)
from apps.api.campaigns.provisioning import PURCHASABLE_SERIES
from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import WORKER_MAX_TRIES, job_try
from apps.api.db.session import admin_session, tenant_session, untenanted_session
from apps.api.engine import (
    acting_engine_name,
    get_engine,
    number_holder_in_reach,
    sweeps_every_engine,
)
from apps.api.engine.carriers import stranded_carrier
from apps.workers.fleet_walk import WalkBudget, resumed_walk

log = get_logger(__name__)

#: Numbers we bought and have not given back — one tenant's share of the billable estate.
#: The partial index `ix_phone_numbers_engine_owned_live` carries exactly this predicate.
#: Read inside a `tenant_session`, so the policy answers it rather than being worked around.
_LIVE_BOUGHT = (
    "SELECT id, provider, monthly_rental_usd, engine_number_ref "
    "FROM phone_numbers WHERE engine_owned AND released_at IS NULL ORDER BY created_at, id"
)

#: The engine whose own console rents each number provider's numbers (ThinnestAI, D-691).
#: Such a number carries no USD quote: the engine charges its rent from the wallet, so it is
#: metered at the operator-attested rent with the wallet's top-up fee (D-840).
_CONSOLE_ENGINE_OF_PROVIDER: Final[dict[str, str]] = {
    provider: engine
    for engine, provider in ENGINE_NUMBER_PROVIDER.items()
    if engine in ENGINE_NUMBER_RENT_SUBJECTS
}


async def _console_rent(provider: str) -> tuple[Decimal, Decimal] | None:
    """The attested monthly rent and the wallet fee for a number rented in an engine's own
    console, now; None while either is unattested."""
    engine = _CONSOLE_ENGINE_OF_PROVIDER[provider]
    at = datetime.now(UTC)
    async with untenanted_session() as session:
        rent = await attested_cost(session, subject=ENGINE_NUMBER_RENT_SUBJECTS[engine], at=at)
        fee = await wallet_topup_fee(session, engine=engine, at=at)
    if rent is None or fee is None:
        return None
    return rent.value, fee


#: The directory, and the only statement in this module that runs as the admin role.
#: `ORDER BY id` is load-bearing rather than tidy, for `qa_sampling._DIRECTORY`'s reason:
#: an unordered walk that runs out of budget starves a different arbitrary slice of the
#: fleet every run, so no client is reliably metered and nobody can say which were missed.
#: `deleted_at IS NULL` matches the other fleet walks — a soft-deleted organization's
#: numbers are released by the offboarding path, not by a meter.
_ALL_TENANTS = "SELECT id FROM organizations WHERE deleted_at IS NULL ORDER BY id"


async def _bought_numbers() -> list[tuple[UUID, UUID, str | None, Decimal | None, str | None]]:
    """The whole billable estate, tenant by tenant, each read under its own policy.

    N+1 BY CONSTRUCTION AND THAT IS THE PRICE OF HARD RULE 1: the numbers themselves are
    never read under the admin role, only the list of tenant ids is, so the policy answers
    every query about a client's data. The N is the number of CLIENTS, once a day, and each
    query is an index scan of a partial index over a handful of rows.
    """
    estate: list[tuple[UUID, UUID, str | None, Decimal | None, str | None]] = []
    for tenant_id in await _directory():
        for number_id, provider, rental_usd, ref in await _tenant_bought(tenant_id):
            estate.append((number_id, tenant_id, provider, rental_usd, ref))
    return estate


async def _directory() -> list[UUID]:
    async with admin_session() as directory:
        return [UUID(str(t)) for t in (await directory.execute(text(_ALL_TENANTS))).scalars()]


async def _tenant_bought(
    tenant_id: UUID,
) -> list[tuple[UUID, str | None, Decimal | None, str | None]]:
    """One tenant's share of the billable estate, read under its own policy."""
    async with tenant_session(tenant_id) as scoped:
        return [
            (UUID(str(row[0])), row[1], row[2], row[3])
            for row in (await scoped.execute(text(_LIVE_BOUGHT))).all()
        ]


async def meter_number_rentals(ctx: dict[str, Any]) -> str:
    """Write one `number_rental` usage event per bought number for the current IST month."""
    month = current_billing_month()
    tenants = await _directory()
    rents: dict[str, tuple[Decimal, Decimal] | None] = {}
    metered = replayed = unpriced = failed = probed = 0
    # Budgeted and resumed (`fleet_walk`), each tenant read and metered in one step: past
    # `job_timeout` arq cancels the tick and never retries it, so the newest accounts (last in
    # uuid7 order) would go unmetered. A pass cut short retries below; the record is
    # idempotent on (number, month), so the accounts already reached only replay.
    budget = WalkBudget()
    async for tenant_id in resumed_walk("number_rental_meter", tenants, budget):
        probed += 1
        try:
            numbers = await _tenant_bought(tenant_id)
        except Exception as exc:
            failed += 1
            log.error(
                "number_rental_metering_failed",
                extra={"tenant_id": str(tenant_id), "error": exc.__class__.__name__},
            )
            continue
        for number_id, provider, rental_usd, _ref in numbers:
            console = provider is not None and provider in _CONSOLE_ENGINE_OF_PROVIDER
            if console and provider is not None and provider not in rents:
                rents[provider] = await _console_rent(provider)
            rent = rents.get(provider) if console and provider is not None else None
            priced = rent is not None if console else rental_usd is not None and rental_usd > 0
            if not priced:
                unpriced += 1
                alert(
                    "CORE_LOGIC",
                    "number_rental_price_missing",
                    detail=(
                        "a phone number bought through the voice platform has no monthly "
                        "rental on file, so its recurring cost is not being recorded. It is "
                        "still being charged to us every month."
                        + (
                            " Attest the number rent and the wallet top-up fee in the ops "
                            "engine-minute panel."
                            if console
                            else ""
                        )
                    ),
                    number_id=str(number_id),
                )
                continue
            try:
                async with tenant_session(tenant_id) as scoped:
                    if rent is not None and provider is not None:
                        outcome = await record_engine_number_rental(
                            scoped,
                            tenant_id=tenant_id,
                            number_id=number_id,
                            month=month,
                            inr_per_month=rent[0],
                            topup_fee=rent[1],
                            provider=provider,
                        )
                    else:
                        assert rental_usd is not None
                        outcome = await record_number_rental(
                            scoped,
                            tenant_id=tenant_id,
                            number_id=number_id,
                            month=month,
                            monthly_rental_usd=rental_usd,
                            provider=provider,
                        )
                metered += 1 if outcome.recorded else 0
                replayed += 0 if outcome.recorded else 1
            except Exception as exc:
                # ISOLATED PER NUMBER, deliberately: one tenant's failure must not cost every
                # other tenant their month's cost record. The failure count is what alarms.
                failed += 1
                log.error(
                    "number_rental_metering_failed",
                    extra={"number_id": str(number_id), "error": exc.__class__.__name__},
                )
    unreached = len(tenants) - probed
    attempt = job_try(ctx)
    if (failed or unreached) and attempt < WORKER_MAX_TRIES:
        # This cron runs once a month, so a transient failure is retried here or lost for
        # the month; the record is idempotent on (number, month), so a retry costs nothing.
        log.warning(
            "number_rentals_metering_retry",
            extra={"month": month, "failed": failed, "unreached": unreached},
        )
        raise Retry(defer=ladder_delay_s(_RENEWAL_RETRY_AFTER_S, attempt))
    if failed or unpriced or unreached:
        alert(
            "WORKER_TERMINAL",
            "number_rentals_incomplete",
            detail=(
                f"{failed} number(s) could not be metered, {unpriced} had no price on file "
                f"and {unreached} account(s) were not reached inside the time budget for "
                f"{month}. Their monthly cost is missing from this month's figures while "
                "the vendor keeps charging for them."
            ),
            month=month,
        )
    summary = {
        "month": month,
        "metered": metered,
        "replayed": replayed,
        "unpriced": unpriced,
        "failed": failed,
        "unreached": unreached,
    }
    log.info("number_rentals_metered", extra=summary)
    return str(summary)


@sweeps_every_engine
async def reconcile_engine_numbers(ctx: dict[str, Any]) -> str:
    """Compare the vendor's own number list against ours, and alarm on either direction.

    **THE JOB THAT FINDS A PAID ASSET NOBODY OWNS.** Two failures produce one, and neither
    is visible to any other query in this system:

    * a number bought at the vendor whose row never landed here (the purchase succeeded and
      our INSERT did not — `number_supply.buy_number` alarms at the time, and this is what
      keeps saying so until somebody acts); and
    * a number we think we hold that the vendor has stopped listing, which means our
      routing table points at a handle that no longer answers.

    IT ALARMS AND CHANGES NOTHING. Writing a row for a number nobody chose, or deleting a
    row because a listing was truncated, would each turn an alarm into an incident — and
    the vendor's listing endpoint declares no pagination and answers a bare array
    (`get_all.md:29-51`), so it may be partial and this job must never act as if it is
    complete. A vendor number missing from our records is therefore reported; one of OUR
    records missing from the vendor's page is reported at a lower confidence, in the same
    line, saying so.

    ON AN ENGINE WHOSE NUMBERS ARE RENTED IN ITS OWN CONSOLE (ThinnestAI, D-691) the job is
    `engine_numbers.reconcile_engine_number_attachments` instead: every number either side
    holds, both ways, with each attachment put back to our binding, and the workspace's
    business-details application checked.

    SKIPPED ENTIRELY on an engine that holds no numbers: there is nothing to reconcile. A
    deployment that may not BUY one still holds the numbers already in its account.
    """
    if engine_number_provider() is not None:
        return await _reconcile_console_numbers()
    if not get_engine().capabilities.provisions(PURCHASABLE_SERIES):
        log.info("number_reconciliation_skipped", extra={"reason": "supply_unavailable"})
        return "skipped"
    listed = await get_engine().list_engine_numbers()
    held = {number.engine_number_ref for number in listed}
    async with untenanted_session() as glob:
        test_lines = {n.engine_number_ref for n in listed if await is_platform_line(glob, n.e164)}
    # Only the numbers the engine being asked holds: another's are not missing from its list.
    here = ENGINE_NUMBER_PROVIDER.get(acting_engine_name())
    rows = [row for row in await _bought_numbers() if here is None or row[2] == here]
    ours = {str(row[4]) for row in rows if row[4]}
    for number_id, tenant_id, *_rest in rows:
        # One given to a client before a monthly price was set is charged from its next renewal.
        async with tenant_session(tenant_id) as scoped:
            await price_recorded_number(scoped, number_id=number_id)
    unknown_to_us = {ref for ref in held if ref and ref not in ours and ref not in test_lines}
    missing_at_vendor = ours - {ref for ref in held if ref}
    # A carrier of our own loop whose keys were removed is not listed at all, so its numbers are
    # not missing at the vendor: they are out of our reach, and say so in their own words.
    stranded = Counter(c for ref in missing_at_vendor if (c := stranded_carrier(ref)) is not None)
    missing_at_vendor = {ref for ref in missing_at_vendor if stranded_carrier(ref) is None}
    if stranded:
        alert(
            "CORE_LOGIC",
            "carrier_numbers_without_credentials",
            detail=(
                f"{stranded.total()} client number(s) are on a phone carrier whose account "
                f"keys are no longer saved ({', '.join(sorted(stranded))}): no call can be placed "
                "from them or put through to a person on Plivo, an unreported call on them is "
                "not settled, and none can be given back. Save that carrier's keys again."
            ),
            count=str(stranded.total()),
            carriers=",".join(sorted(stranded)),
        )
    if unknown_to_us:
        alert(
            "CORE_LOGIC",
            "number_rented_but_unrecorded",
            detail=(
                f"{len(unknown_to_us)} phone number(s) are held at the voice platform with "
                "no record here, so they are being rented every month for nobody. Record "
                "or release them — do not buy replacements."
            ),
            count=str(len(unknown_to_us)),
        )
    if missing_at_vendor:
        alert(
            "CORE_LOGIC",
            "number_recorded_but_not_held",
            detail=(
                f"{len(missing_at_vendor)} phone number(s) are recorded here as bought and "
                "did not appear in the voice platform's list, so any agent bound to them "
                "may be answering nothing. The vendor's list declares no pagination and "
                "may be partial, so confirm before releasing anything."
            ),
            count=str(len(missing_at_vendor)),
        )
    summary = {
        "vendor": len(held),
        "ours": len(ours),
        "unknown_to_us": len(unknown_to_us),
        "missing_at_vendor": len(missing_at_vendor),
        "stranded": stranded.total(),
    }
    log.info("number_reconciliation", extra=summary)
    return str(summary)


async def _reconcile_console_numbers() -> str:
    summary = await reconcile_engine_number_attachments()
    try:
        details = await read_business_details()
    except ProblemError as exc:
        # The numbers half is done and must not be retried for this; the status is read
        # again tomorrow and on the ops page on demand.
        log.warning("engine_business_details_unreadable", extra={"code": exc.code})
        return str({**asdict(summary), "business_details": "unreadable"})
    status = details.status if details is not None else "not_applicable"
    if details is not None:
        alarm_lapsed_business_details(details)
    return str({**asdict(summary), "business_details": status})


#: A tenant's numbers that renew: priced for the client, not given back, and not held. Read
#: inside the tenant's own session, so the policy answers it. `created_at` is the anchor the
#: purchase collected its first month on (`number_catalog.purchase_number`).
#:
#: A held number (D-860) is charged nothing: it is released before its next renewal unless
#: the hold ends first. Skipping it writes nothing, so once a hold ends the next tick asks
#: for the period containing that day like for any other number and collects it.
_RENEWING = (
    "SELECT n.id, n.created_at, n.client_inr_per_month, n.rental_charged_from, n.provider "
    "FROM phone_numbers n WHERE n.client_inr_per_month IS NOT NULL "
    f"AND n.released_at IS NULL AND NOT {number_on_hold_sql('n')} ORDER BY n.created_at, n.id"
)

_RENEWAL_RETRY_AFTER_S = (60, 600)


async def _tenant_renewing(tenant_id: UUID) -> list[Any]:
    """One tenant's renewing numbers (`_RENEWING`), read under its own policy."""
    async with tenant_session(tenant_id) as scoped:
        return list((await scoped.execute(text(_RENEWING))).all())


async def renew_number_rentals(ctx: dict[str, Any]) -> str:
    """Daily. Collect each live client-priced number's CURRENT rental period, if not yet.

    Daily rather than on each number's renewal date because renewal dates differ per
    number and a missed tick must not skip a month: every tick asks "is the period that
    contains today collected?", and collection is idempotent on (number, period), so the
    answer lands on the renewal date or on the first tick after it, and never twice.

    `collect_number_rental` decides the route and the exemptions: a prepaid account is
    debited, an invoiced one gets a statement line, and a closed account, a period that
    began in a trial and a period before `rental_charged_from` are collected from nobody.
    The directory excludes erased tenants (`_ALL_TENANTS`); a released or held number
    (D-860) drops out of `_RENEWING`. Each number is collected in its own transaction, so
    one failure costs nobody else theirs. Failures retry the whole tick (free, by the key),
    then alarm.
    """
    attempt = job_try(ctx)
    today = today_ist()
    tenants = await _directory()
    counts: Counter[str] = Counter()
    failed = probed = 0
    # Budgeted and resumed (`fleet_walk`): past `job_timeout` arq cancels the tick and never
    # retries it, so the newest accounts would go uncharged. A pass cut short retries below;
    # collection is idempotent on (number, period), so the accounts already reached replay.
    budget = WalkBudget()
    async for tenant_id in resumed_walk("number_rental_renewal", tenants, budget):
        probed += 1
        try:
            numbers = await _tenant_renewing(tenant_id)
        except Exception as exc:
            # Counted like a number that failed, so the tick retries and then alarms; raised,
            # it ended the walk and every account after this one went uncharged.
            failed += 1
            log.error(
                "number_rental_renewal_failed",
                extra={"tenant_id": str(tenant_id), "error": exc.__class__.__name__},
            )
            continue
        for number_id, created_at, inr_per_month, charged_from, provider in numbers:
            if not number_holder_in_reach(provider):
                # Nobody can answer it, so the client is not charged. Nothing is given up for it:
                # a key put back charges from the next tick, and an engine gone for good is said
                # on its set-up page, which releases its numbers.
                counts["holder_out_of_reach"] += 1
                continue
            try:
                async with tenant_session(tenant_id) as scoped:
                    outcome = await collect_number_rental(
                        scoped,
                        tenant_id=tenant_id,
                        number_id=UUID(str(number_id)),
                        recorded_at=created_at,
                        charged_from=charged_from,
                        period_start=rental_period_start(ist_date(created_at), today),
                        inr_per_month=Decimal(str(inr_per_month)),
                    )
                counts[outcome] += 1
            except Exception as exc:
                failed += 1
                log.error(
                    "number_rental_renewal_failed",
                    extra={"number_id": str(number_id), "error": exc.__class__.__name__},
                )
    summary: dict[str, Any] = {"day": today.isoformat(), **dict(sorted(counts.items()))}
    summary["failed"] = failed
    summary["unreached"] = unreached = len(tenants) - probed
    log.info("number_rentals_renewed", extra=summary)
    if failed or unreached:
        if attempt < WORKER_MAX_TRIES:
            raise Retry(defer=ladder_delay_s(_RENEWAL_RETRY_AFTER_S, attempt))
        alert(
            "WORKER_TERMINAL",
            "number_rental_renewals_unrecorded",
            detail=(
                f"{failed} phone number rental renewal(s) for {today.isoformat()} could not "
                f"be charged and {unreached} account(s) were not reached inside the time "
                f"budget after {attempt} attempt(s). Those clients have not been "
                "charged for a number that is still renewing at the carrier."
            ),
            day=today.isoformat(),
        )
        raise RuntimeError(
            f"{failed} number rental renewal(s) could not be charged, {unreached} account(s) "
            "not reached"
        )
    return json.dumps(summary)


__all__ = ["meter_number_rentals", "reconcile_engine_numbers", "renew_number_rentals"]

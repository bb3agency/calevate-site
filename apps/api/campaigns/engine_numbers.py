"""Numbers on the voice platform: rent, record, attach, release, reconcile (D-691, D-693).

Each client has its own ThinnestAI customer workspace (D-693), and a client's numbers are
rented THERE, in the client's own business name, once its business details are approved.
Everything about a number happens in the workspace it lives in, and that workspace travels
in the number's handle (`phone_numbers.engine_number_ref`, `<digits>@<org_…>`). A number
rented in our developer workspace before D-693 has an unscoped handle: it is "held in the
platform account", may be recorded against a client for testing only, and can answer only
an agent that still lives in the developer workspace.

**WE ARE THE MASTER OF THE ATTACHMENT.** `phone_numbers.agent_id` says which agent a number
belongs to; the vendor's `agent` / `callingAgent` are made to agree with it, at the moment
a number is recorded or attached and again by the daily sweep, which repairs any drift. The
wanted state, from our rows:

* a released number, or one bound to no live published agent: nobody answers, nobody calls;
* an agent that answers (`inbound`, `both`): it is the number's line (`agent`). An agent can
  call out on its own line ("its own, or one lent to it", `calls/place-call.md:974`), so
  `callingAgent` is cleared rather than set to the same agent — which the vendor refuses
  (409, `phone-numbers/update-phone-number.md:401-405`);
* an outbound-only agent: lent the number to call out on (`callingAgent`), answering nothing;
* an agent in another workspace than the number's: nobody answers. The vendor could not
  find the agent there (`engine_number_other_workspace`).

**NOTHING IS ADOPTED AUTOMATICALLY.** A number the vendor holds that we have no record of is
alarmed, never recorded: which client it belongs to is an operator's decision.

**A RENTED NUMBER IS PRICED FOR THE CLIENT WHEN IT IS RECORDED** from the operator-attested
monthly rate (`number_pricing`, OPERATIONS §2 gate 26), never from the vendor's
`monthlyPrice`, and its first period is collected in the same transaction (D-665); the
renewal job bills it from then on. A purchase (`purchase_engine_number`) is this same
record step run straight after the rent, so it has no charge path of its own.

Ids and counts in every log line and alarm; never a phone number (hard rule 6).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Final, Literal, Protocol, cast, runtime_checkable
from uuid import UUID

from calevate_shared.carrier import ENGINE_NUMBER_PROVIDER, engine_holding
from calevate_shared.config import OWN_KEY_ENGINES, EngineName
from calevate_shared.engine import ProvisionedNumber
from calevate_shared.engine_scope import engine_of_handle, scope_of
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents import service as agents_service
from apps.api.agents.engine_moves import kept_ref
from apps.api.agents.models import number_on_hold_sql, series_for_e164
from apps.api.billing.number_rental import (
    RentalOutcome,
    collect_number_rental,
    ist_date,
    rental_period_start,
    today_ist,
)
from apps.api.campaigns.number_pricing import attested_price_inr
from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.platform_config import committed_value
from apps.api.core.queue import enqueue
from apps.api.core.settings import get_settings
from apps.api.db.session import admin_session, tenant_session
from apps.api.engine import acting_engine_name, get_engine, on_engine, reachable_among
from apps.api.engine.thinnest_numbers import (
    Attachment,
    AvailableCity,
    AvailablePage,
    BusinessDetails,
    digits,
    thinnest_numbers,
)
from apps.api.engine.thinnest_workspace import in_workspace, workspace_not_provisioned
from apps.api.engine.trial_line import TrialLineAgent
from apps.api.engine.vendor_http import EngineRejectedError
from apps.api.reliability.service import enqueue_outbox
from apps.api.tenancy.engine_workspace import (
    WORKSPACE_ENGINES,
    active_workspaces,
    resolve_workspace,
)

log = get_logger(__name__)

#: Business-details states in which the platform will not rent a new Indian number
#: (`phone-numbers/get-business-details.md:425-436`): each needs somebody to act.
LAPSED_BUSINESS_STATUSES: Final = frozenset({"rejected", "suspended", "expired"})

#: Numbers read back and, where needed, re-pointed per sweep. The estate is a handful per
#: client; the bound keeps one bad day from becoming a rate-limit incident.
ATTACHMENT_SWEEP_BUDGET: Final = 100

SyncOutcome = Literal[
    "not_applicable", "unchanged", "applied", "partial", "refused", "other_workspace"
]


def engine_number_provider() -> str | None:
    """The provider a number is recorded under on an engine whose numbers are rented in its own
    console and attached by its own API, which is what this module drives (ThinnestAI); None
    on any other. Bolna's and our own loop's numbers are bought and bound through
    `VoiceEngine` (`service.route_inbound_numbers`)."""
    name = acting_engine_name()
    return ENGINE_NUMBER_PROVIDER.get(name) if name in WORKSPACE_ENGINES else None


def _refuse_off_engine() -> ProblemError:
    return ProblemError(
        kind="validation",
        code="number_provider_not_on_this_engine",
        title="That number provider is not used by this deployment",
        detail=(
            "Numbers rented on the voice platform can be recorded only while that voice "
            "platform is the one placing calls."
        ),
        remediation="Record the number under the carrier this deployment dials on.",
    )


def is_platform_held(engine_number_ref: str | None) -> bool:
    """A number in our developer workspace ("held in the platform account"): testing only."""
    return bool(engine_number_ref) and scope_of(engine_number_ref) is None


def releasable_by(engine_number_ref: str, *, own_workspace: str | None, by_admin: bool) -> bool:
    """May this number be released at the vendor by this caller? A platform-held number is
    an operator's to release; any other only from the client's own workspace, the one its
    handle names. The release route and the client's numbers list both ask this, so the
    list never offers a Release the route refuses."""
    if is_platform_held(engine_number_ref):
        return by_admin
    return own_workspace is not None and scope_of(engine_number_ref) == own_workspace


def answers_calls(
    *,
    engine_number_ref: str | None,
    agent_ref: str | None,
    agent_status: str | None,
    agent_direction: str | None,
    agent_deleted: bool,
    held: bool = False,
) -> bool:
    """Does our record put an answering agent on this number? The vendor's `agent` is made
    to agree with exactly this (`wanted_attachment`, the crossed-workspace rule of
    `sync_number_attachment`), and the daily sweep repairs drift, so it stands in for the
    routing record a voice platform would otherwise need. A held number (D-860) answers
    nothing."""
    if not engine_number_ref:
        return False
    agent, _calling = wanted_attachment(
        released=held,
        direction=agent_direction,
        status=agent_status,
        engine_agent_ref=agent_ref,
        archived=agent_deleted,
    )
    return agent is not None and scope_of(agent) == scope_of(engine_number_ref)


# --- THE ONE SEAM to the vendor's numbers -----------------------------------------------
#
# Every call about a vendor number goes through the functions below. A number we hold
# names its own workspace in its handle; a tenant's workspace for a NEW number comes from
# `tenancy/engine_workspace.resolve_workspace`, which never falls back to the developer
# workspace.


async def vendor_numbers(workspace: str | None) -> list[ProvisionedNumber]:
    """Every number `workspace` holds (None: our developer workspace), as our model with
    handles scoped to it."""
    with in_workspace(workspace):
        return list(await get_engine().list_engine_numbers())


async def _attach(number_ref: str, *, agent: str | None, calling_agent: str | None) -> Attachment:
    return await thinnest_numbers().attach(number_ref, agent=agent, calling_agent=calling_agent)


async def held_number(e164: str, *, own_workspace: str | None) -> ProvisionedNumber:
    """The voice platform's own record of `e164`: in the tenant's own workspace first, then in
    our developer workspace (a platform-held number). Or the refusal that neither holds it.
    Asked of the vendor's list every time: a hand-typed number is exactly the value that
    must not be trusted."""
    wanted = digits(e164)
    places: list[str | None] = [own_workspace] if own_workspace is not None else []
    places.append(None)
    for workspace in places:
        for number in await vendor_numbers(workspace):
            if digits(number.engine_number_ref or number.e164) == wanted:
                return number
    raise ProblemError.business_rule(
        "engine_number_not_held",
        "The voice platform does not hold this number, so no call can be placed from it or "
        "answered on it.",
        remediation=(
            "Buy the number from the client's Numbers page, or check the digits, then record "
            "it again."
        ),
    )


#: An engine agent of this client: an agent's own, or one its routes name (an inbound line's,
#: a campaign's, a test copy's, D-997/D-1003). `engine_agent_routes` carries no tenant policy,
#: so the tenant is named.
_CLIENTS_ENGINE_AGENT_SQL: Final = (
    "SELECT 1 FROM agents WHERE engine_agent_ref = :ref UNION ALL "
    "SELECT 1 FROM engine_agent_routes WHERE engine_agent_ref = :ref AND tenant_id = :tid "
    "LIMIT 1"
)


async def _is_this_clients_agent(
    session: AsyncSession, engine_agent_ref: str, *, tenant_id: UUID
) -> bool:
    """Is `engine_agent_ref` one of THIS client's engine agents? Asked in the caller's
    session, under the tenant's own policy for `agents`."""
    found = (
        await session.execute(
            text(_CLIENTS_ENGINE_AGENT_SQL), {"ref": engine_agent_ref, "tid": tenant_id}
        )
    ).first()
    return found is not None


def _other_workspace_refusal() -> ProblemError:
    return ProblemError.business_rule(
        "engine_number_other_workspace",
        "This number is held in the platform account and can only answer an agent that still "
        "lives there; this agent lives in the client's own workspace.",
        remediation=(
            "Move it into the client's workspace from the client's admin Numbers page (it "
            "keeps its digits), buy a number for this client, or keep this number for testing "
            "with an agent that has not been republished."
        ),
    )


async def _agent_workspace(session: AsyncSession, *, agent_id: UUID) -> tuple[bool, str | None]:
    """`(known, workspace)`: where `agent_id`'s numbers are answered. Its own engine agent's
    workspace while it holds one; otherwise its client's own workspace, where its lines and
    campaigns live (D-1019). Unknown for an agent that holds none and whose client has no
    workspace yet: nothing of it answers anywhere, so no number is refused or moved for it."""
    row = (
        await session.execute(
            text(
                "SELECT engine_agent_ref, tenant_id FROM agents "
                "WHERE id = :aid AND deleted_at IS NULL"
            ),
            {"aid": agent_id},
        )
    ).first()
    if row is None:
        return False, None
    if isinstance(row[0], str) and row[0]:
        return True, scope_of(row[0])
    workspace = await resolve_workspace(session, UUID(str(row[1])))
    return workspace is not None, workspace


async def assert_same_workspace(
    session: AsyncSession, *, number_ref: str, agent_id: UUID | None
) -> None:
    if await _agent_in_other_workspace(session, number_ref=number_ref, agent_id=agent_id):
        raise _other_workspace_refusal()


async def _agent_in_other_workspace(
    session: AsyncSession, *, number_ref: str, agent_id: UUID | None
) -> bool:
    """Does `agent_id` answer in another workspace than the one holding `number_ref`?"""
    if agent_id is None:
        return False
    known, workspace = await _agent_workspace(session, agent_id=agent_id)
    return known and workspace != scope_of(number_ref)


async def platform_line_agent() -> str | None:
    """The never-answering agent Calevate's test lines answer with, read without changing
    anything; None when there is none or it cannot be read."""
    if _TRIAL_LINE_AGENT is not None:
        return _TRIAL_LINE_AGENT
    engine = _trial_line_engine()
    if engine is None:
        return None
    try:
        agent = await engine.read_trial_line_agent()
    except ProblemError:
        return None
    return agent.ref if agent is not None else None


async def assert_number_can_answer(
    session: AsyncSession, *, tenant_id: UUID, number_id: UUID, agent_id: UUID | None
) -> None:
    """Make a client's number answerable by the agent the client picked (D-693).

    A number answers only an agent in its own workspace. One Calevate still holds for this
    client (developer workspace) is moved into the client's workspace here, keeping its
    digits, rather than refused: the client has no way to move it. Called from the client's
    own screen, so a refusal is in the client's words."""
    if engine_number_provider() is None or agent_id is None:
        return
    ref = (
        await session.execute(
            text("SELECT engine_number_ref FROM phone_numbers WHERE id = :nid AND provider = :p"),
            {"nid": number_id, "p": engine_number_provider()},
        )
    ).scalar()
    if (
        not isinstance(ref, str)
        or not ref
        or not await _agent_in_other_workspace(session, number_ref=ref, agent_id=agent_id)
    ):
        return
    if scope_of(ref) is None:
        try:
            await move_into_client_workspace(session, tenant_id=tenant_id, number_id=number_id)
        except ProblemError as exc:
            log.warning(
                "engine_number_move_on_assign_refused",
                extra={"tenant_id": str(tenant_id), "number_id": str(number_id), "code": exc.code},
            )
            raise _not_in_client_account_yet() from exc
        return
    raise _not_in_client_account_yet()


def _not_in_client_account_yet() -> ProblemError:
    return ProblemError.business_rule(
        "engine_number_not_in_client_account",
        "This number isn't ready for your agents yet.",
        remediation=(
            "We're finishing setting it up. Try again in a few minutes, or contact us if it stays."
        ),
    )


@dataclass(frozen=True, slots=True)
class RecordedEngineNumber:
    number_id: UUID
    e164: str
    series: str
    #: What the client pays a month; None for a number the vendor bills nothing for.
    client_inr_per_month: Decimal | None
    attachment: SyncOutcome
    #: Held in our developer workspace: assigned to this client for testing only.
    platform_held: bool = False
    #: What became of the client's first month (`billing/number_rental.RentalOutcome`):
    #: `charged`, `invoiced`, `trial` (free), `closed`, `replayed`, or None when the number
    #: is not priced. A screen words its sentence from this, never from the price alone.
    first_period: RentalOutcome | None = None
    #: Why a number given to an agent in the client's own workspace could not be moved there
    #: yet (recorded, and answering nobody until it is); None when moved or not needed.
    move_refusal: str | None = None
    #: A rented number recorded before any monthly price was attested: the client is not
    #: charged until one is, then from its next renewal.
    awaiting_price: bool = False


async def record_engine_number(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    e164: str,
    direction: str,
    agent_id: UUID | None,
    purpose: str | None,
    series: str | None = None,
    engine_number_ref: str | None = None,
) -> RecordedEngineNumber:
    """Record a number the voice platform holds against `tenant_id`, price it, attach it.

    Validated against the vendor's list, not against what was typed: the number must be
    held, a typed handle must be the vendor's own, and a number another client's agent
    answers is refused — taking it would move that client's line. In the tenant's session;
    the caller writes the audit row.
    """
    provider = engine_number_provider()
    if provider is None:
        raise _refuse_off_engine()
    if await is_platform_line(session, e164, engine_number_ref):
        raise ProblemError.conflict(
            "engine_number_is_platform_line",
            "This number is one Calevate's own test calls ring from (free-trial or forwarding "
            "tests), so it cannot be given to a client.",
            remediation="Pick another number, or set a different test number in the console first.",
        )
    held = await held_number(e164, own_workspace=await resolve_workspace(session, tenant_id))
    vendor_ref = held.engine_number_ref or held.e164
    if engine_number_ref is not None and digits(engine_number_ref) != digits(vendor_ref):
        raise ProblemError.business_rule(
            "engine_number_ref_mismatch",
            "The handle typed for this number is not the one the voice platform holds it under.",
            remediation="Leave the handle blank; it is read from the voice platform.",
        )
    answering = held.answering_agent_ref
    platform_held = is_platform_held(vendor_ref)
    # A number Calevate's test calls rang from is answered by our own never-answering line
    # agent and lent to whichever trial agent called last: both are ours to replace, not
    # another client's, so neither refuses it (founder, 4 Nov 2026).
    ours_to_replace = (
        platform_held and answering is not None and answering == await platform_line_agent()
    )
    if (
        not ours_to_replace
        and answering is not None
        and not await _is_this_clients_agent(session, answering, tenant_id=tenant_id)
    ):
        raise ProblemError.conflict(
            "engine_number_answered_by_other_client",
            "An agent that is not one of this client's answers this number on the voice platform.",
            remediation=(
                "Record it against the client whose agent answers it, or clear its Inbound "
                "agent in the voice platform's console first."
            ),
        )
    # The agent it is LENT to for calling out counts too: recording it would hand that
    # agent's caller ID to this client. `callingAgent` is documented on the single read only
    # (`get-phone-number.md:405-418`; the list carries `agent` alone), so it is read here.
    calling = (
        None
        if ours_to_replace
        else held.calling_agent_ref
        or (await thinnest_numbers().get_number(vendor_ref)).calling_agent
    )
    if calling is not None and not await _is_this_clients_agent(
        session, calling, tenant_id=tenant_id
    ):
        raise ProblemError.conflict(
            "engine_number_lent_to_other_client",
            "An agent that is not one of this client's calls out on this number on the voice "
            "platform.",
            remediation=(
                "Record it against the client whose agent calls out on it, or clear its "
                "Outbound agent in the voice platform's console first."
            ),
        )
    # A Calevate-held number given to an agent in the client's own workspace is moved there
    # right after recording (keeping its digits), instead of refused: that move is the only
    # way such an agent can answer it.
    move_after = platform_held and await _agent_in_other_workspace(
        session, number_ref=vendor_ref, agent_id=agent_id
    )
    if not move_after:
        await assert_same_workspace(session, number_ref=vendor_ref, agent_id=agent_id)
    # A rented number with no attested monthly price yet is recorded unpriced rather than
    # refused: the operator is giving a number Calevate already pays for, and the daily
    # number sweep prices it from its next renewal once a price is attested
    # (`price_recorded_number`), so the client is never back-charged.
    price = await attested_price_inr(session) if held.engine_owned else None
    awaiting_price = bool(held.engine_owned) and price is None
    declared = series or series_for_e164(held.e164) or "standard"
    number_id = await agents_service.provision_number(
        session,
        tenant_id=tenant_id,
        e164=held.e164,
        series=declared,
        agent_id=agent_id,
        provider=provider,
        direction=direction,
        purpose=purpose,
        engine_number_ref=vendor_ref,
        engine_owned=bool(held.engine_owned),
    )
    first_period: RentalOutcome | None = None
    if price is not None:
        recorded_at = (
            await session.execute(
                text(
                    "UPDATE phone_numbers SET client_inr_per_month = :inr, updated_at = now() "
                    "WHERE id = :id RETURNING created_at"
                ),
                {"inr": price.inr_per_month, "id": number_id},
            )
        ).scalar_one()
        # THE FIRST PERIOD, in this transaction (D-665), anchored on the recording: the
        # renewal job computes its periods from the same `created_at`.
        first_period = await collect_number_rental(
            session,
            tenant_id=tenant_id,
            number_id=number_id,
            recorded_at=recorded_at,
            charged_from=None,
            period_start=ist_date(recorded_at),
            inr_per_month=price.inr_per_month,
        )
    attachment = await sync_number_attachment(session, number_id=number_id)
    move_refusal: str | None = None
    if move_after:
        try:
            vendor_ref = await move_into_client_workspace(
                session, tenant_id=tenant_id, number_id=number_id
            )
            attachment = await sync_number_attachment(session, number_id=number_id)
        except ProblemError as exc:
            # Recorded either way: the number answers nobody until it is moved, and the
            # screen offers the move with this reason.
            move_refusal = exc.detail
    platform_held = is_platform_held(vendor_ref)
    log.info(
        "engine_number_recorded",
        extra={
            "tenant_id": str(tenant_id),
            "number_id": str(number_id),
            "priced": price is not None,
            "attachment": attachment,
            "platform_held": platform_held,
        },
    )
    return RecordedEngineNumber(
        number_id=number_id,
        e164=held.e164,
        series=declared,
        client_inr_per_month=price.inr_per_month if price is not None else None,
        attachment=attachment,
        platform_held=platform_held,
        first_period=first_period,
        move_refusal=move_refusal,
        awaiting_price=awaiting_price,
    )


_UNPRICED_SQL: Final = (
    "SELECT created_at FROM phone_numbers WHERE id = :id AND client_inr_per_month IS NULL "
    "AND released_at IS NULL FOR UPDATE"
)


def _next_renewal(anchor: date, today: date) -> date:
    """The first renewal date of a number anchored on `anchor` that is after `today`."""
    current = rental_period_start(anchor, today)
    day = today
    while rental_period_start(anchor, day) == current:
        day += timedelta(days=1)
    return day


async def price_recorded_number(session: AsyncSession, *, number_id: UUID) -> bool:
    """Price a RENTED number that was recorded before recording priced it. True if priced.

    The period already under way is not charged: `rental_charged_from` is set to the next
    renewal date, the rule D-665 applied to numbers recorded before client rental existed,
    so a client is never back-charged for a month nobody quoted them. Unpriced while no
    rate is attested — the attestation is the only source a client price may come from.
    """
    recorded_at = (await session.execute(text(_UNPRICED_SQL), {"id": number_id})).scalar()
    if recorded_at is None:
        return False
    price = await attested_price_inr(session)
    if price is None:
        return False
    starts = _next_renewal(ist_date(recorded_at), today_ist())
    await session.execute(
        text(
            "UPDATE phone_numbers SET client_inr_per_month = :inr, engine_owned = true, "
            "rental_charged_from = :starts, updated_at = now() WHERE id = :id"
        ),
        {"inr": price.inr_per_month, "starts": starts, "id": number_id},
    )
    log.info(
        "engine_number_priced",
        extra={"number_id": str(number_id), "charged_from": starts.isoformat()},
    )
    return True


#: A number on a published inbound line is answered by the line's own engine agent (D-997),
#: whatever its voice agent's own direction; the voice agent's status and deletion still
#: decide whether anything answers, so a switched-off or deleted voice silences its lines.
_ATTACHMENT_SQL: Final = (
    "SELECT n.engine_number_ref, n.provider, n.released_at, "
    "CASE WHEN l.engine_agent_ref IS NOT NULL THEN 'inbound' ELSE a.direction END, a.status, "
    "COALESCE(l.engine_agent_ref, a.engine_agent_ref), a.deleted_at, n.tenant_id, "
    f"{number_on_hold_sql('n')} "
    "FROM phone_numbers n LEFT JOIN agents a ON a.id = n.agent_id "
    "LEFT JOIN inbound_lines l ON l.id = n.inbound_line_id AND l.archived_at IS NULL "
    "AND l.published_at IS NOT NULL WHERE n.id = :nid"
)


def wanted_attachment(
    *,
    released: bool,
    direction: str | None,
    status: str | None,
    engine_agent_ref: str | None,
    archived: bool,
) -> tuple[str | None, str | None]:
    """`(agent, callingAgent)` as our rows say they should be. See the module docstring.
    `released` is also passed for a held number (D-860): it is still ours, and nobody
    answers it or calls out on it until the hold ends."""
    if released or archived or not engine_agent_ref or status != "live" or direction is None:
        return None, None
    if direction in ("inbound", "both"):
        return engine_agent_ref, None
    return None, engine_agent_ref


async def sync_number_attachment(session: AsyncSession, *, number_id: UUID) -> SyncOutcome:
    """Make the vendor's attachment of one of our numbers agree with our row.

    A refusal or a partial apply ALARMS and does not raise: the record is ours and correct,
    the operator's request succeeded, and the daily sweep tries again. `not_applicable` for
    a number that is not on this deployment's engine or has no vendor handle;
    `other_workspace` for a platform-held number bound to an agent that now lives in the
    client's own workspace — nobody answers it, and the admin screen names why.
    """
    row = (await session.execute(text(_ATTACHMENT_SQL), {"nid": number_id})).first()
    holder = engine_holding(row[1]) if row is not None else None
    if row is None or not row[0] or row[1] is None:
        return "not_applicable"
    if row[1] == engine_number_provider():
        return await _sync_attachment(session, number_id=number_id, row=row)
    # A number of an engine we have left stays there, attached to what its holder left behind
    # to answer it (D-1097), for as long as that engine can be reached at all.
    if holder not in WORKSPACE_ENGINES or reachable_among({holder}) is None:
        return "not_applicable"
    with on_engine(cast(EngineName, holder)):
        return await _sync_attachment(session, number_id=number_id, row=row)


async def _sync_attachment(session: AsyncSession, *, number_id: UUID, row: Any) -> SyncOutcome:
    number_ref = str(row[0])
    ref = row[5]
    if ref and engine_of_handle(str(ref), selected=get_settings().engine) != acting_engine_name():
        ref = await kept_ref(session, engine=acting_engine_name(), like=str(ref))
    agent, calling = wanted_attachment(
        released=row[2] is not None or bool(row[8]),
        direction=row[3],
        status=row[4],
        engine_agent_ref=ref,
        archived=row[6] is not None,
    )
    crossed = any(
        handle is not None and scope_of(handle) != scope_of(number_ref)
        for handle in (agent, calling)
    )
    if crossed:
        agent = calling = None
    # A number lent to another of the client's agents for a call still under way keeps that
    # lend: re-pointing it mid-call is undocumented. The next sync after the call puts back
    # what our row says.
    calling = await _lent_for_a_live_call(session, number_id) or calling
    try:
        result = await _attach(number_ref, agent=agent, calling_agent=calling)
    except ProblemError as exc:
        _attachment_failed(number_id, outcome="refused", refusal=exc.code)
        return "refused"
    if result.outcome in ("partial", "refused"):
        _attachment_failed(number_id, outcome=result.outcome, refusal=result.refusal)
    if result.outcome == "applied" and row[7] is not None:
        # Which agent answers on a number decides whether it answers on the phone at all
        # (F1: `voice.surfaces` carries "phone" only with a number attached), so the
        # client's live agents are brought up to date, the one that lost it included.
        from apps.api.agents.live_apply import queue_live_apply

        await queue_live_apply(
            session, scope="tenant", tenant_id=UUID(str(row[7])), reason="phone_number"
        )
    log.info(
        "engine_number_attachment_synced",
        extra={"number_id": str(number_id), "outcome": result.outcome, "crossed": crossed},
    )
    if crossed and result.outcome in ("unchanged", "applied"):
        return "other_workspace"
    return result.outcome


#: The engine agent a live outbound call from this number rang through, when that is not the
#: number's own answering agent: another agent's, or a campaign's own (D-1003), which always
#: borrows. Read from `calls.engine_agent_ref`, else (a dial from before it) the agent's own.
_LENT_FOR_A_LIVE_CALL_SQL: Final = (
    "SELECT COALESCE(c.engine_agent_ref, a.engine_agent_ref) FROM calls c "
    "JOIN phone_numbers n ON n.e164 = c.from_e164 AND n.tenant_id = c.tenant_id "
    "JOIN agents a ON a.id = c.agent_id "
    "WHERE n.id = :nid AND c.direction = 'outbound' "
    "AND (n.agent_id IS NULL OR c.agent_id <> n.agent_id OR (c.engine_agent_ref IS NOT NULL "
    "AND c.engine_agent_ref IS DISTINCT FROM a.engine_agent_ref)) "
    "AND c.status IN ('queued', 'ringing', 'in_progress') "
    "AND c.created_at > now() - make_interval(secs => :horizon) "
    "ORDER BY c.created_at DESC LIMIT 1"
)


async def _lent_for_a_live_call(session: AsyncSession, number_id: UUID) -> str | None:
    from apps.api.engine.dial_lines import ENGINE_LINE_HORIZON

    ref = (
        await session.execute(
            text(_LENT_FOR_A_LIVE_CALL_SQL),
            {"nid": number_id, "horizon": ENGINE_LINE_HORIZON.total_seconds()},
        )
    ).scalar()
    return ref if isinstance(ref, str) and ref else None


def _attachment_failed(number_id: UUID, *, outcome: str, refusal: str | None) -> None:
    alert(
        "CORE_LOGIC",
        "engine_number_attachment_failed",
        detail=(
            "the voice platform did not take which agent answers this number and which calls "
            f"out on it ({outcome}, {refusal or 'no code'}). Until it does, an incoming call "
            "reaches whatever the platform last held, and an outbound call from it may be "
            "refused. The daily number sweep retries; check the agent is published with voice "
            "switched on."
        ),
        number_id=str(number_id),
    )


_DIRECTORY: Final = "SELECT id FROM organizations WHERE deleted_at IS NULL ORDER BY id"
_ENGINE_ROWS: Final = (
    f"SELECT n.id, n.e164, n.engine_number_ref, {number_on_hold_sql('n')} FROM phone_numbers n "
    "WHERE n.provider = :provider AND n.released_at IS NULL ORDER BY n.created_at, n.id"
)


async def live_tenants() -> list[UUID]:
    """The directory: the one read under the admin role."""
    async with admin_session() as directory:
        return [UUID(str(t)) for t in (await directory.execute(text(_DIRECTORY))).scalars()]


@dataclass(frozen=True, slots=True)
class NumberReconciliation:
    vendor: int
    ours: int
    unrecorded: int
    missing_at_vendor: int
    repaired: int
    failed: int
    unchecked: int
    #: Rented numbers recorded before they were priced, priced now from the next renewal.
    priced: int = 0
    #: Workspaces listed: the developer workspace and every active customer workspace.
    workspaces: int = 0


def _key(workspace: str | None, number: str) -> tuple[str | None, str]:
    return workspace, digits(number)


async def reconcile_engine_number_attachments() -> NumberReconciliation:
    """Compare every workspace's numbers with ours, both ways, and put every attachment back
    to our binding. Alarms; adopts nothing; deletes nothing.

    PER WORKSPACE: the developer workspace (platform-held numbers) and each active customer
    workspace are listed once; each of our numbers is matched in the workspace its handle
    names. The directory is read under the admin role and nothing else is; each tenant's
    numbers are read, and re-pointed, in its own session.
    """
    provider = engine_number_provider()
    if provider is None:
        return NumberReconciliation(0, 0, 0, 0, 0, 0, 0)
    workspaces: list[str | None] = [None]
    workspaces.extend(row.workspace_id for row in await active_workspaces())
    listed: dict[tuple[str | None, str], ProvisionedNumber] = {}
    for workspace in workspaces:
        for number in await vendor_numbers(workspace):
            listed[_key(workspace, number.engine_number_ref or number.e164)] = number
    ours: dict[tuple[str | None, str], tuple[UUID, UUID]] = {}
    missing: set[tuple[str | None, str]] = set()
    for tenant_id in await live_tenants():
        async with tenant_session(tenant_id) as scoped:
            rows = (await scoped.execute(text(_ENGINE_ROWS), {"provider": provider})).all()
            lines = await platform_lines(scoped) if rows else frozenset()
        for number_id, e164, ref, held in rows:
            handle = str(ref or e164)
            key = _key(scope_of(handle), handle)
            if scope_of(handle) is None and digits(handle) in lines:
                # A platform line is ours, lent per test call (D-697, D-746).
                # Recorded against a client, the sweep would re-point it under a live call.
                _alarm_trial_number_recorded(tenant_id)
                continue
            if key in listed:
                ours[key] = (tenant_id, UUID(str(number_id)))
            elif not held:
                # A held number of a closed account lives in a workspace that is no longer
                # listed (it is being offboarded); the hold job owns it until its release.
                missing.add(key)
    unrecorded = set(listed) - set(ours)
    trial = trial_number_ref()
    if trial is not None:
        unrecorded.discard(_key(None, trial))
    repaired = failed = priced = 0
    both = sorted(ours, key=lambda k: (k[0] or "", k[1]))
    for key in both[:ATTACHMENT_SWEEP_BUDGET]:
        tenant_id, number_id = ours[key]
        async with tenant_session(tenant_id) as scoped:
            if listed[key].engine_owned:
                priced += await price_recorded_number(scoped, number_id=number_id)
            outcome = await sync_number_attachment(scoped, number_id=number_id)
        repaired += outcome == "applied"
        failed += outcome in ("partial", "refused")
    unchecked = max(len(both) - ATTACHMENT_SWEEP_BUDGET, 0)
    _alarm_reconciliation(unrecorded=len(unrecorded), missing=len(missing), repaired=repaired)
    summary = NumberReconciliation(
        vendor=len(listed),
        ours=len(ours) + len(missing),
        unrecorded=len(unrecorded),
        missing_at_vendor=len(missing),
        repaired=repaired,
        failed=failed,
        unchecked=unchecked,
        priced=priced,
        workspaces=len(workspaces),
    )
    log.info("engine_number_reconciliation", extra=asdict(summary))
    if trial is not None:
        # The shared number's own line, repaired daily like every other attachment.
        try:
            await converge_trial_line()
        except ProblemError as exc:
            _trial_line_failed("line", outcome="refused", refusal=exc.code)
    return summary


def _alarm_trial_number_recorded(tenant_id: UUID) -> None:
    alert(
        "CORE_LOGIC",
        "trial_number_recorded_to_client",
        detail=(
            "the number set as the shared trial number is also recorded against a client. "
            "The number sweep leaves it alone, because free-trial test calls lend it to a "
            "different agent for every call. Release that client's record of it, or set "
            "another number as the shared trial number."
        ),
        tenant_id=str(tenant_id),
    )


def _alarm_reconciliation(*, unrecorded: int, missing: int, repaired: int) -> None:
    if unrecorded:
        alert(
            "CORE_LOGIC",
            "engine_number_unrecorded",
            detail=(
                f"{unrecorded} number(s) are held on the voice platform with no record here. "
                "A rented one is charged to us every month and billed to nobody; none of them "
                "is attached to an agent by us. Record each against its client from that "
                "client's Numbers page (Record this number), or release it. Nothing is "
                "recorded automatically."
            ),
            count=str(unrecorded),
        )
    if missing:
        alert(
            "CORE_LOGIC",
            "engine_number_missing_at_vendor",
            detail=(
                f"{missing} number(s) recorded here are not held on the voice platform, so the "
                "agents bound to them answer nothing on them and cannot call from them. Check "
                "whether the rental lapsed or the number was released, then release our record "
                "or rent the number again."
            ),
            count=str(missing),
        )
    if repaired:
        alert(
            "CORE_LOGIC",
            "engine_number_attachment_repaired",
            detail=(
                f"{repaired} number(s) were answered by, or lent to, a different agent on the "
                "voice platform than our records say, and have been put back. Somebody may be "
                "changing attachments in the platform's console; make changes on the client's "
                "Numbers page instead, or they will be undone."
            ),
            count=str(repaired),
        )


# --- the shared trial number (D-697) -----------------------------------------------------


#: The console settings that name a number Calevate's own test calls ring from.
PLATFORM_LINE_KEYS: Final = ("trial_caller_number", "forwarding_test_second_number")


def trial_number_ref() -> str | None:
    """The shared trial number as our handle (its digits, unscoped: it is held in the
    developer workspace), or None while the console names none."""
    number = get_settings().trial_caller_number
    return digits(number) if number else None


async def platform_lines(session: AsyncSession) -> frozenset[str]:
    """The digits of every number Calevate's own test calls ring from: the shared free-trial
    number (D-697) and the forwarding test's second number (D-746). Each is lent per test
    call, so none may ever be a client's number.

    Read as committed rather than from this process's settings, which lag a save made on
    another process: a number set as a test line a moment ago must already be refused to a
    client, and one just taken off test use must already be given."""
    numbers = [await committed_value(session, key) for key in PLATFORM_LINE_KEYS]
    return frozenset(digits(str(number)) for number in numbers if number)


async def is_platform_line(session: AsyncSession, *e164_or_refs: str | None) -> bool:
    """Whether any of the given numbers or handles is a platform line."""
    lines = await platform_lines(session)
    return any(value and digits(str(value)) in lines for value in e164_or_refs)


#: What anybody who rings the shared trial number back hears (founder, 11 Oct 2026). English:
#: the message is read by the phone provider's own Indian-English voice, which speaks English
#: or English in Roman letters and plays the generic sentence for Telugu script
#: (docs.thinnest.ai channels/voice "When Answer calls is off", read 11 Oct 2026). Neutral, no
#: greeting (D-708). The platform refuses one over 300 characters.
TRIAL_LINE_MESSAGE: Final = (
    "Thanks for calling back. This number only places test calls for businesses trying "
    "Calevate, so no one can take your call here. Goodbye."
)


@runtime_checkable
class HoldsTrialLine(Protocol):
    """An engine that can keep one never-answering agent on the shared trial number."""

    async def read_trial_line_agent(self) -> TrialLineAgent | None: ...

    async def converge_trial_line_agent(self, message: str) -> TrialLineAgent: ...

    async def set_line_answering(self, ref: str, *, on: bool) -> None: ...

    async def call_out_on_phone(self, ref: str) -> None: ...


@dataclass(frozen=True, slots=True)
class TrialLineState:
    """The shared trial number's line, as the ops panel shows it."""

    #: `ready`: the number answers the paused agent, which speaks our message; `no_number`;
    #: `no_agent`; `not_attached`: the agent exists but the number answers something else;
    #: `drifted`: the agent answers calls or says another message; `unavailable`: the
    #: platform could not be read.
    state: Literal["ready", "no_number", "no_agent", "not_attached", "drifted", "unavailable"]
    agent_ref: str | None = None
    message: str | None = None
    #: The platform's note when the message will not be spoken as written.
    message_note: str | None = None


#: The trial line's agent, once this process has found or made it.
_TRIAL_LINE_AGENT: str | None = None


def _trial_line_engine() -> HoldsTrialLine | None:
    engine = get_engine()
    return engine if isinstance(engine, HoldsTrialLine) else None


async def read_trial_line() -> TrialLineState:
    """Where the shared trial number's line stands; reads only."""
    number = trial_number_ref()
    engine = _trial_line_engine()
    if number is None or engine is None:
        return TrialLineState(state="no_number")
    try:
        agent = await engine.read_trial_line_agent()
        if agent is None:
            return TrialLineState(state="no_agent")
        held = await thinnest_numbers().get_number(number)
    except ProblemError:
        return TrialLineState(state="unavailable")
    state: Literal["ready", "not_attached", "drifted"] = "ready"
    if held.answering_agent != agent.ref:
        state = "not_attached"
    elif agent.answers_calls or agent.message != TRIAL_LINE_MESSAGE:
        state = "drifted"
    return TrialLineState(
        state=state, agent_ref=agent.ref, message=agent.message, message_note=agent.message_note
    )


async def converge_trial_line() -> TrialLineState:
    """Give the shared trial number its never-answering agent and our message (D-742).

    The agent lives in the developer workspace with the number and is no client's: it is
    found by its fixed name, never recorded in `agents`, and only ever answers nothing. The
    number is made its line; who it is lent to for calling out is kept. ThinnestAI requires
    an answering agent to have voice switched on (`update-phone-number`), so when the attach
    is refused the agent is switched on for the attach and off again straight after.
    """
    global _TRIAL_LINE_AGENT
    number = trial_number_ref()
    engine = _trial_line_engine()
    if number is None or engine is None:
        return TrialLineState(state="no_number")
    agent = await engine.converge_trial_line_agent(TRIAL_LINE_MESSAGE)
    held = await thinnest_numbers().get_number(number)
    if held.answering_agent != agent.ref:
        result = await _attach(number, agent=agent.ref, calling_agent=held.calling_agent)
        if result.outcome == "refused":
            await engine.set_line_answering(agent.ref, on=True)
            try:
                result = await _attach(number, agent=agent.ref, calling_agent=held.calling_agent)
            finally:
                await engine.set_line_answering(agent.ref, on=False)
        if result.outcome != "applied":
            _trial_line_failed("line", outcome=result.outcome, refusal=result.refusal)
            return TrialLineState(state="not_attached", agent_ref=agent.ref)
    _TRIAL_LINE_AGENT = agent.ref
    log.info("trial_line_converged")
    return TrialLineState(
        state="ready", agent_ref=agent.ref, message=agent.message, message_note=agent.message_note
    )


async def _trial_line_answerer() -> str | None:
    """The agent the shared number answers with, made on first use; None when it cannot be
    (the number then answers nothing, as it did before D-742)."""
    if _TRIAL_LINE_AGENT is not None:
        return _TRIAL_LINE_AGENT
    try:
        state = await converge_trial_line()
    except ProblemError as exc:
        log.warning("trial_line_agent_unavailable", extra={"reason": exc.code})
        return None
    return state.agent_ref if state.state == "ready" else None


async def lend_trial_line(agent_ref: str) -> bool:
    """Lend the shared trial number to `agent_ref` for one test call, while the number's
    own line stays the trial line's never-answering agent (D-742; nothing, if that agent
    cannot be had). True once the platform holds exactly that.

    `callingAgent` "calls out on the number without answering it" (`thinnest-findings/
    mirror/snapshots/2026-10-08/pages/api-reference/phone-numbers/update-phone-number.md:
    451-470`), so an inbound call to the shared number can never reach a trial client's
    agent: whoever rings back hears `TRIAL_LINE_MESSAGE`. A call's `from` must be one of the agent's
    numbers, "its own, or one lent to it" (`calls/place-call.md:430-433,971-977`), which is
    why the number is lent before each call. The caller holds the trial line
    (`agents.service._hold_trial_line`) from before this until the call ends: what
    re-pointing `callingAgent` does to a call already in progress is not documented.
    """
    number = trial_number_ref()
    if number is None:
        return False
    return await lend_platform_line(number, agent_ref)


async def lend_platform_line(number: str, agent_ref: str) -> bool:
    """Lend a platform number held in the developer workspace to `agent_ref` for calling
    out, with the trial line's never-answering agent as its line, so whoever rings it back
    hears `TRIAL_LINE_MESSAGE`. The shared trial number uses it, and so does the forwarding
    test's second number (D-746). True once the platform holds exactly that.

    The borrowing agent is then given the `phone` surface: the platform places a call only
    from an agent that "answers the phone", and an agent without a number of its own is
    published with none (F1), so without this every test call is refused with
    `calling_not_set_up` (incident 15 Oct 2026)."""
    if acting_engine_name() in OWN_KEY_ENGINES:
        # Our one account there: any of its agents presents any number it holds.
        return True
    engine = _trial_line_engine()
    stage: _LendStage = "lend"
    try:
        answerer = await _trial_line_answerer()
        result = await _attach(number, agent=answerer, calling_agent=agent_ref)
        if result.outcome in ("partial", "refused"):
            _trial_line_failed(stage, outcome=result.outcome, refusal=result.refusal)
            return False
        if engine is not None:
            stage = "phone_surface"
            await engine.call_out_on_phone(agent_ref)
    except EngineRejectedError as exc:
        _trial_line_failed(stage, outcome="refused", refusal=exc.vendor_code or exc.code)
        return False
    except ProblemError as exc:
        _trial_line_failed(stage, outcome="refused", refusal=exc.code)
        return False
    return True


async def lend_client_number(number: str, agent_ref: str) -> bool:
    """Lend one of a client's numbers to `agent_ref` for calling out, keeping whoever answers
    it (founder, 4 Nov 2026: a client's number serves all its agents). The calling agent is
    given the `phone` surface, which an agent with no number of its own is published
    without (`lend_platform_line`). True once the platform holds exactly that. The caller
    holds the number for the call (`agents.service._hold_client_number`)."""
    engine = _trial_line_engine()
    try:
        current = await thinnest_numbers().get_number(number)
        result = await _attach(number, agent=current.answering_agent, calling_agent=agent_ref)
        if result.outcome in ("partial", "refused"):
            log.warning("client_number_lend_refused", extra={"refusal": result.refusal})
            return False
        if engine is not None:
            await engine.call_out_on_phone(agent_ref)
    except EngineRejectedError as exc:
        log.warning("client_number_lend_refused", extra={"refusal": exc.vendor_code or exc.code})
        return False
    except ProblemError as exc:
        log.warning("client_number_lend_refused", extra={"refusal": exc.code})
        return False
    return True


#: Which step of the shared trial line failed: setting its never-answering line agent (the
#: daily convergence), lending it to a calling agent, or giving that agent the phone surface.
_LendStage = Literal["line", "lend", "phone_surface"]


def _trial_line_failed(stage: _LendStage, *, outcome: str, refusal: str | None) -> None:
    # The steps fail for different reasons and are fixed in different places, so the page
    # names the one that failed rather than calling every failure a refused lend.
    code = refusal or "no code"
    if stage == "line":
        detail = (
            "the shared trial number could not be given its never-answering line agent "
            f"({outcome}, {code}); until it is, test calls cannot borrow it. Check that the "
            "number is held in our developer workspace."
        )
    elif stage == "lend":
        detail = (
            "a test call could not be placed: the voice platform did not lend the platform "
            f"number to the calling agent ({outcome}, {code}). Check that the number is held "
            "in our developer workspace."
        )
    else:
        detail = (
            "a test call could not be placed: the platform number was lent, but the calling "
            f"agent could not be given the phone surface calls are placed from ({outcome}, "
            f"{code}). Check that the agent is published with voice switched on."
        )
    alert("CORE_LOGIC", "trial_line_lend_failed", detail=detail)


# --- business details --------------------------------------------------------------------


async def read_business_details(workspace: str | None = None) -> BusinessDetails | None:
    """`workspace`'s business-details application (the developer workspace by default), or
    None where numbers are not the engine's."""
    if engine_number_provider() is None:
        return None
    return await thinnest_numbers().business_details(workspace)


def alarm_lapsed_business_details(
    details: BusinessDetails, *, tenant_id: UUID | None = None
) -> bool:
    """Alarm when the application is rejected, suspended or expired. True when it did."""
    if details.status not in LAPSED_BUSINESS_STATUSES:
        return False
    alert(
        "CORE_LOGIC",
        "engine_business_details_lapsed",
        detail=(
            f"the voice platform's business-details application is {details.status}, so it "
            "will not rent a new Indian number for this workspace. A rejected one says what to "
            "correct on the client's admin page: the client fixes it under Verify your "
            "business and sends it again. An expired one is sent again automatically."
        ),
        status=details.status,
        tenant_id=str(tenant_id) if tenant_id is not None else "platform",
    )
    return True


# --- buying a number ----------------------------------------------------------------------


async def _own(session: AsyncSession, tenant_id: UUID) -> str:
    workspace = await resolve_workspace(session, tenant_id)
    if workspace is None:
        raise workspace_not_provisioned()
    return workspace


async def available_cities(session: AsyncSession, tenant_id: UUID) -> list[AvailableCity]:
    from apps.api.campaigns import bolna_own_numbers

    if bolna_own_numbers.on_bolna():
        return await bolna_own_numbers.available_cities()
    workspace = await _own(session, tenant_id)
    return await thinnest_numbers().cities(workspace)


async def search_available(
    session: AsyncSession,
    tenant_id: UUID,
    *,
    city: str | None,
    pattern: str | None,
    cursor: str | None,
) -> AvailablePage:
    from apps.api.campaigns import bolna_own_numbers

    if bolna_own_numbers.on_bolna():
        return await bolna_own_numbers.search_available(city=city, pattern=pattern)
    workspace = await _own(session, tenant_id)
    return await thinnest_numbers().search(workspace, city=city, pattern=pattern, cursor=cursor)


# --- the auto-healer's forward (D-743) ----------------------------------------------------

_AGENT_NUMBERS_SQL: Final = (
    "SELECT id, engine_number_ref FROM phone_numbers WHERE agent_id = :aid "
    "AND released_at IS NULL AND provider = :p AND engine_number_ref IS NOT NULL "
    "ORDER BY created_at, id"
)


async def _agent_numbers(session: AsyncSession, agent_id: UUID) -> list[tuple[UUID, str]]:
    provider = engine_number_provider()
    if provider is None:
        return []
    rows = await session.execute(text(_AGENT_NUMBERS_SQL), {"aid": agent_id, "p": provider})
    return [(UUID(str(r[0])), str(r[1])) for r in rows]


async def forward_agent_numbers(
    session: AsyncSession, *, tenant_id: UUID, agent_id: UUID, phone_e164: str
) -> int:
    """Forward every call to this agent's numbers to the client's own phone: the healer's
    hold of a broken line (OPERATIONS gate T-26). How many numbers forward now.

    Each number lives in the workspace its handle names (D-693), so the request is made
    there. A refusal (a destination the platform will not ring, a carrier that cannot
    forward) alarms `healer_forward_refused` with its code and the number is left to the
    pause the caller applies anyway. Idempotent: a number already forwarding there is left.
    """
    forwarded = 0
    lines = await platform_lines(session)
    for number_id, ref in await _agent_numbers(session, agent_id):
        if digits(ref) in lines:
            continue
        try:
            await thinnest_numbers().set_forward(ref, phone_e164)
        except EngineRejectedError as exc:
            alert(
                "CORE_LOGIC",
                "healer_forward_refused",
                detail=(
                    "the voice platform refused to forward a broken agent's number to the "
                    f"client's fallback phone ({exc.vendor_code or 'no code'}), so its callers "
                    "hear the polite unavailable sentence instead. "
                    "`forward_destination_not_allowed`: the fallback phone is a premium, "
                    "toll-free or special number; ask the client for an ordinary mobile. "
                    "`number_cannot_forward`: this carrier cannot forward."
                ),
                tenant_id=str(tenant_id),
                number_id=str(number_id),
            )
            continue
        forwarded += 1
    log.info(
        "healer_numbers_forwarded",
        extra={"tenant_id": str(tenant_id), "agent_id": str(agent_id), "count": forwarded},
    )
    return forwarded


async def clear_agent_forwards(session: AsyncSession, *, tenant_id: UUID, agent_id: UUID) -> int:
    """Stop forwarding this agent's numbers, so its callers reach it again. How many were
    cleared. A failure alarms `healer_forward_not_cleared` and raises: a forward left in
    place would keep every caller away from the restored agent."""
    cleared = 0
    for number_id, ref in await _agent_numbers(session, agent_id):
        try:
            before = await thinnest_numbers().get_number(ref)
            if before.forward_to is None:
                continue
            await thinnest_numbers().set_forward(ref, None)
        except ProblemError:
            alert(
                "CORE_LOGIC",
                "healer_forward_not_cleared",
                detail=(
                    "a restored agent's number is still forwarded to the client's fallback "
                    "phone, so callers do not reach the agent. Clear Forward calls on the "
                    "number in the voice platform's console, or let the healer retry."
                ),
                tenant_id=str(tenant_id),
                number_id=str(number_id),
            )
            raise
        cleared += 1
    return cleared


def numbers_can_forward() -> bool:
    """Whether this deployment's numbers can be forwarded by the healer."""
    return engine_number_provider() is not None


# --- moving a number into the client's own workspace --------------------------------------

#: Move refusals that clear by themselves (a call ending, a move finishing, the phone
#: network), so the move is tried again rather than refused for good.
MOVE_RETRYABLE: Final = frozenset(
    {"number_on_live_call", "number_move_in_progress", "number_move_unavailable"}
)
#: The ARQ job that tries a move again (`apps/workers/number_moves.py`).
MOVE_NUMBER_JOB: Final = "move_engine_number"
#: Tried every two minutes for longer than the longest call on this engine (20 minutes).
MOVE_ATTEMPTS: Final = 12
MOVE_RETRY_EVERY: Final = timedelta(minutes=2)


async def queue_number_move(tenant_id: UUID, number_id: UUID, *, attempt: int) -> None:
    """Try the move again in `MOVE_RETRY_EVERY`. Re-enqueued with a deferral rather than
    arq's `Retry`, because the worker's retry budget is shorter than one call."""
    await enqueue(
        MOVE_NUMBER_JOB,
        {"tenant_id": str(tenant_id), "number_id": str(number_id), "attempt": attempt},
        job_id=f"{MOVE_NUMBER_JOB}:{number_id}:{attempt}",
        _defer_by=MOVE_RETRY_EVERY,
    )


async def owe_number_move(session: AsyncSession, *, tenant_id: UUID, number_id: UUID) -> None:
    """Owe this number its move, in the caller's transaction: sent once the caller commits."""
    await enqueue_outbox(
        session,
        job=MOVE_NUMBER_JOB,
        payload={"tenant_id": str(tenant_id), "number_id": str(number_id), "attempt": 1},
    )


def refusal_for_move(exc: EngineRejectedError) -> ProblemError:
    """A vendor refusal of a move in our words. Admin realm, so the vendor's code rides in
    the remediation an operator reads."""
    code = exc.vendor_code or "unknown"
    if code in MOVE_RETRYABLE:
        return ProblemError(
            kind="conflict",
            code="engine_number_move_later",
            title="The number cannot be moved this minute",
            detail=(
                "Nothing was moved: the number is on a call, already being moved, or the "
                "phone network did not take the move. It will be tried again shortly."
            ),
            remediation=f"Nothing to do; the move is retried. Platform code: {code}.",
            status=409,
        )
    if code == "number_move_needs_business_details":
        return ProblemError.business_rule(
            "engine_number_move_needs_business_details",
            "Nothing was moved: an Indian number is held in the name of the business using "
            "it, and this client's business details are not approved yet.",
            remediation=(
                "Send the client's business details from its Numbers page, wait for approval, "
                "then move the number."
            ),
        )
    return ProblemError.business_rule(
        "engine_number_move_refused",
        "Nothing was moved: the voice platform refused to move this number.",
        remediation=(
            f"Platform code: {code}. `number_move_legacy_number` and "
            "`number_move_carrier_account` need the voice platform's support; a deleted or "
            "unknown workspace needs the client's workspace provisioned again first."
        ),
    )


_MOVABLE_SQL: Final = (
    "SELECT engine_number_ref, released_at, e164 FROM phone_numbers "
    "WHERE id = :nid AND provider = :p FOR UPDATE"
)


async def move_into_client_workspace(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    number_id: UUID,
) -> str:
    """Move one of this client's numbers into its own workspace, keeping the digits, and
    answer its new handle.

    For a number held in another workspace than the client's own: one rented in our
    developer workspace before D-693 ("held in the platform account") or one in a workspace
    the client no longer uses. This replaces releasing it and renting new digits, which
    would make every caller who saved the number dial a stranger. The number arrives
    answered by nobody, so it is re-attached from our row at once. A rented number becomes
    the client's to pay for from its next renewal (`price_recorded_number`), never for the
    month already under way. In the tenant's session; the caller writes the audit row.
    """
    provider = engine_number_provider()
    if provider is None:
        raise _refuse_off_engine()
    row = (await session.execute(text(_MOVABLE_SQL), {"nid": number_id, "p": provider})).first()
    if row is None or not row[0]:
        raise ProblemError.not_found("Number", str(number_id))
    if row[1] is not None:
        raise ProblemError.conflict(
            "engine_number_released",
            "This number has been released, so there is nothing to move.",
            remediation="Buy a number for this client from its Numbers page.",
        )
    current = str(row[0])
    if await is_platform_line(session, current, str(row[2])):
        raise ProblemError.conflict(
            "engine_number_is_platform_line",
            "This number is one Calevate's own test calls ring from (free-trial or forwarding "
            "tests), so it stays in the platform account.",
            remediation="Move another number, or set a different test number in the console first.",
        )
    target = await resolve_workspace(session, tenant_id)
    if target is None:
        raise workspace_not_provisioned()
    if scope_of(current) == target:
        return current
    try:
        moved, rented = await thinnest_numbers().move(current, target)
    except EngineRejectedError as exc:
        raise refusal_for_move(exc) from exc
    await session.execute(
        text(
            "UPDATE phone_numbers SET engine_number_ref = :ref, updated_at = now() WHERE id = :nid"
        ),
        {"ref": moved, "nid": number_id},
    )
    priced = await price_recorded_number(session, number_id=number_id) if rented else False
    attachment = await sync_number_attachment(session, number_id=number_id)
    log.info(
        "engine_number_moved",
        extra={
            "tenant_id": str(tenant_id),
            "number_id": str(number_id),
            "priced": priced,
            "attachment": attachment,
        },
    )
    return moved


__all__ = [
    "ATTACHMENT_SWEEP_BUDGET",
    "LAPSED_BUSINESS_STATUSES",
    "MOVE_ATTEMPTS",
    "MOVE_NUMBER_JOB",
    "MOVE_RETRYABLE",
    "MOVE_RETRY_EVERY",
    "TRIAL_LINE_MESSAGE",
    "HoldsTrialLine",
    "NumberReconciliation",
    "RecordedEngineNumber",
    "SyncOutcome",
    "TrialLineState",
    "alarm_lapsed_business_details",
    "answers_calls",
    "assert_number_can_answer",
    "assert_same_workspace",
    "available_cities",
    "clear_agent_forwards",
    "converge_trial_line",
    "engine_number_provider",
    "forward_agent_numbers",
    "held_number",
    "is_platform_held",
    "is_platform_line",
    "lend_trial_line",
    "live_tenants",
    "move_into_client_workspace",
    "numbers_can_forward",
    "owe_number_move",
    "platform_lines",
    "price_recorded_number",
    "queue_number_move",
    "read_business_details",
    "read_trial_line",
    "reconcile_engine_number_attachments",
    "record_engine_number",
    "refusal_for_move",
    "releasable_by",
    "search_available",
    "sync_number_attachment",
    "trial_number_ref",
    "vendor_numbers",
    "wanted_attachment",
]

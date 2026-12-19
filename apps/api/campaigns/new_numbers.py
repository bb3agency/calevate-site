"""A client's way to its new phone number, from its papers to its callers (D-1117).

A number cannot follow a client from one platform to another, so each needs another one, rented
in its own name on the account calls will run on. `read_journey` says where one client stands and
whose turn it is; the client's screen, the operator's list and the messages all read it, so none
of them can say something else.

Nothing about the journey is stored that another row already says: whether the business is
verified, whether its documents were accepted, whether a number answers and whether its callers'
forwarding works are each read from the row that decides it. `new_number_tasks` keeps only what
was asked of the client and when.

THE OLD NUMBER STAYS UNTIL THE NEW ONE WORKS. Giving a client a number takes nothing away. Its
callers are sent to the new number only once that answers (`callers` comes after `switch` and
`line`), and the old one is given up here only after its callers have been (`release`).

WHAT LEAVES US, AND WHEN. Documents go to the one account the client's number is rented from
(`campaigns/new_number_papers.send_papers`): by themselves once a client of our own loop has paid
and is verified (`campaigns/papers_by_itself`, D-1134), and otherwise on an operator's press.

WHO GETS THE NUMBER. Where numbers are sold on the client's own screen, an approved client
chooses and buys its own, so `number` is its turn; anywhere else it is the operator's.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.carrier import ENGINE_NUMBER_PROVIDER, engine_holding
from whyb_shared.config import EngineName

from apps.api.agents.models import number_on_hold_sql
from apps.api.campaigns import engine_numbers
from apps.api.campaigns.number_accounts import clients_buy_on, number_accounts
from apps.api.campaigns.number_pricing import attested_price_inr
from apps.api.compliance.autodialer import a2p_declaration_blocker, outbound_in_use
from apps.api.compliance.kyc import KycRecord, read_kyc
from apps.api.compliance.kyc_documents import (
    CERTIFICATE_SLOTS,
    KycDocumentRow,
    current_documents,
)
from apps.api.compliance.trial_access import trial_blocker
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.engine.number_papers import (
    CERTIFICATES,
    CertificateKind,
    PapersAccount,
    PapersStatus,
    papers_account,
)
from apps.api.forwarding import service as forwarding
from apps.api.forwarding.testing import forwarding_calls_ready
from apps.api.reliability.service import enqueue_outbox

Step = Literal[
    "business",
    "review",
    "certificate",
    "send",
    "approval",
    "fix",
    "number",
    "confirm",
    "switch",
    "line",
    "callers",
    "release",
    "done",
]
Turn = Literal["client", "operator", "carrier", "nobody"]
#: How an application was filed: on an operator's press, with nobody pressing, or by a person at
#: the account who recorded it here.
FiledBy = Literal["request", "itself", "hand"]
WHOSE_TURN: Final[dict[Step, Turn]] = {
    "business": "client",
    "review": "operator",
    "certificate": "client",
    "send": "operator",
    "approval": "carrier",
    "fix": "operator",
    "number": "operator",
    "confirm": "client",
    "switch": "operator",
    "line": "client",
    "callers": "client",
    "release": "operator",
    "done": "nobody",
}


@dataclass(frozen=True, slots=True)
class Task:
    engine: EngineName | None
    certificate_wanted: CertificateKind | None
    certificate_asked_at: datetime | None
    ask_note: str | None
    told_step: str | None
    told_at: datetime | None
    callers_told_at: datetime | None


@dataclass(frozen=True, slots=True)
class Application:
    account: PapersAccount
    status: PapersStatus
    ref: str | None
    filed_by: FiledBy
    attempt: int
    note: str | None
    sent_at: datetime
    checked_at: datetime | None
    #: The client's own sub-account the application was filed for (D-1126); None: the account.
    account_ref: str | None = None

    @property
    def by_hand(self) -> bool:
        return self.filed_by == "hand"


@dataclass(frozen=True, slots=True)
class HeldNumber:
    id: UUID
    e164: str
    #: The platform whose account holds it; None: the client's own connection.
    engine: str | None
    answers: bool
    direction: str
    #: A live line or a live answering agent is on it, whichever platform that runs on now.
    in_use: bool
    #: The client said its callers have their new number after this one came. An earlier word is
    #: about an earlier number.
    callers_have_it: bool


@dataclass(frozen=True, slots=True)
class ForwardedHere:
    """A number the business's callers already ring, and where it forwards."""

    id: UUID
    e164: str
    to_number_id: UUID | None
    working: bool


@dataclass(frozen=True, slots=True)
class Journey:
    tenant_id: UUID
    client: str
    slug: str
    step: Step
    #: The platform the number is got on; None while no account is set up.
    engine: EngineName | None
    account: PapersAccount | None
    kyc: KycRecord
    #: None until an operator wrote to the client, or the client asked for a number.
    task: Task | None
    application: Application | None
    new_numbers: tuple[HeldNumber, ...]
    old_numbers: tuple[HeldNumber, ...]
    forwarded: tuple[ForwardedHere, ...]
    #: Its documents were sent to a phone company, whichever and whatever came of it.
    filed: bool
    #: It is approved and may buy its own number on its own screen now.
    buys_for_itself: bool = False

    @property
    def turn(self) -> Turn:
        return "client" if self.buys_for_itself else WHOSE_TURN[self.step]

    def reaches_new(self, line: ForwardedHere) -> bool:
        """An existing number sends its callers to the new one, shown by a test where one can be
        made."""
        return any(line.to_number_id == n.id for n in self.new_numbers) and (
            line.working or not forwarding_calls_ready()
        )

    @property
    def can_change_engine(self) -> bool:
        """A platform was chosen for it, and no phone company holds anything of it yet."""
        chosen = self.task is not None and self.task.engine is not None
        return chosen and not self.filed and not self.new_numbers

    @property
    def certificate_came(self) -> bool:
        """The certificate asked for is on file, and the documents were not sent since."""
        if self.step not in ("send", "fix") or self.task is None:
            return False
        asked = self.task.certificate_asked_at
        return asked is not None and (self.application is None or self.application.sent_at < asked)

    @property
    def in_own_name(self) -> bool:
        """The number is, or will be, rented under this business's own accepted application."""
        return self.application is not None and self.application.status == "accepted"


_TASK_SQL: Final = (
    "SELECT engine, certificate_wanted, certificate_asked_at, ask_note, told_step, told_at, "
    "callers_told_at FROM new_number_tasks WHERE tenant_id = :tid"
)
_APPLICATION_SQL: Final = (
    "SELECT account, status, vendor_ref, filed_by, attempt, note, sent_at, checked_at, "
    "carrier_account_ref FROM number_applications WHERE tenant_id = :tid AND account = :account"
)
#: A client rents one or two.
MAX_NUMBERS: Final = 100
#: What answers each number, as `campaigns/routes.list_numbers` reads it.
_NUMBERS_SQL: Final = (
    "SELECT n.id, n.e164, n.provider, n.engine_number_ref, n.direction, "
    "COALESCE(CASE WHEN l.published_at IS NOT NULL THEN l.engine_agent_ref END, "
    "a.engine_agent_ref), a.status, "
    "CASE WHEN l.published_at IS NOT NULL AND l.engine_agent_ref IS NOT NULL THEN 'inbound' "
    "ELSE a.direction END, a.deleted_at IS NOT NULL, "
    f"{number_on_hold_sql('n')}, (l.published_at IS NOT NULL AND "
    "l.engine_agent_ref IS NOT NULL) OR (a.engine_agent_ref IS NOT NULL AND a.status = 'live' "
    "AND a.direction <> 'outbound' AND a.deleted_at IS NULL), "
    "COALESCE(t.callers_told_at >= n.created_at, false) "
    "FROM phone_numbers n LEFT JOIN agents a ON a.id = n.agent_id "
    "LEFT JOIN new_number_tasks t ON t.tenant_id = n.tenant_id "
    "LEFT JOIN inbound_lines l ON l.id = n.inbound_line_id AND l.archived_at IS NULL "
    "WHERE n.released_at IS NULL ORDER BY n.created_at, n.id LIMIT :most"
)


async def read_task(session: AsyncSession, *, tenant_id: UUID) -> Task | None:
    row = (await session.execute(text(_TASK_SQL), {"tid": tenant_id})).first()
    return None if row is None else Task(*row)


async def read_application(
    session: AsyncSession, *, tenant_id: UUID, account: PapersAccount
) -> Application | None:
    row = (
        await session.execute(text(_APPLICATION_SQL), {"tid": tenant_id, "account": account})
    ).first()
    if row is None:
        return None
    return Application(
        account=row[0],
        status=row[1],
        ref=row[2],
        filed_by=row[3],
        attempt=int(row[4]),
        note=row[5],
        sent_at=row[6],
        checked_at=row[7],
        account_ref=row[8],
    )


def next_engine(*wanted: EngineName | None) -> EngineName | None:
    """The platform a client's new number is got on: the first of `wanted` that has an account
    here, else the one in use, else the first set up. None while there is no account."""
    reachable = [account.engine for account in number_accounts()]
    return next((e for e in wanted if e in reachable), reachable[0] if reachable else None)


async def held_numbers(session: AsyncSession) -> list[HeldNumber]:
    """The numbers this client has, and which of them answer now."""
    rows = (await session.execute(text(_NUMBERS_SQL), {"most": MAX_NUMBERS})).all()
    selected = ENGINE_NUMBER_PROVIDER.get(get_settings().engine)
    return [
        HeldNumber(
            id=row[0],
            e164=str(row[1]),
            engine=engine_holding(row[2]),
            direction=str(row[4]),
            answers=row[2] is not None
            and row[2] == selected
            and engine_numbers.answers_calls(
                engine_number_ref=row[3],
                agent_ref=row[5],
                agent_status=row[6],
                agent_direction=row[7],
                agent_deleted=bool(row[8]),
                held=bool(row[9]),
            ),
            in_use=bool(row[10]) and not row[9] and row[4] != "outbound",
            callers_have_it=bool(row[11]),
        )
        for row in rows
    ]


async def certificates(session: AsyncSession, *, tenant_id: UUID) -> list[KycDocumentRow]:
    """The business's certificates on file, the newest first."""
    held = await current_documents(session, tenant_id=tenant_id)
    rows = [held[slot] for slot in CERTIFICATE_SLOTS if slot in held and held[slot].held]
    return sorted(rows, key=lambda row: row.created_at, reverse=True)


async def certificate_owed(session: AsyncSession, *, tenant_id: UUID, task: Task | None) -> bool:
    """One was asked for and has not come since."""
    if task is None or task.certificate_wanted is None or task.certificate_asked_at is None:
        return False
    kinds = CERTIFICATES[task.certificate_wanted]
    return not any(
        row.kind in kinds and row.created_at > task.certificate_asked_at
        for row in await certificates(session, tenant_id=tenant_id)
    )


async def _buys_for_itself(
    session: AsyncSession, *, tenant_id: UUID, engine: EngineName | None
) -> bool:
    """Would the client's own screen sell this approved client a number now
    (`engine_number_purchase.purchase_readiness`, whose other gates `number` has passed)?"""
    return (
        engine is not None
        and clients_buy_on() == engine
        and await trial_blocker(session, tenant_id=tenant_id, locked="numbers") is None
        and await attested_price_inr(session) is not None
    )


def _before_a_number(kyc: KycRecord, owed: bool, application: Application | None) -> Step:
    if not kyc.is_verified:
        return "review" if kyc.status in ("submitted", "in_review") else "business"
    status: PapersStatus = "none" if application is None else application.status
    if status == "accepted":
        return "number"
    if status in ("submitted", "sending", "unknown"):
        return "approval"
    if owed:
        return "certificate"
    return "send" if status == "none" else "fix"


async def _with_a_number(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    selected: bool,
    new: Sequence[HeldNumber],
    old: Sequence[HeldNumber],
) -> Step:
    calling = [n.e164 for n in new if n.direction != "inbound"]
    # Asked before the switch, because from the switch on an unconfirmed number is refused every
    # outgoing call.
    if (
        calling
        and await outbound_in_use(session)
        and await a2p_declaration_blocker(session, tenant_id=tenant_id, caller_ids=calling)
        is not None
    ):
        return "confirm"
    if not selected:
        return "switch"
    answering = [n for n in new if n.direction != "outbound"]
    if answering and not any(n.answers for n in answering):
        return "line"
    if not old:
        return "done"
    return "release" if any(n.callers_have_it for n in new) else "callers"


async def read_journey(
    session: AsyncSession, *, tenant_id: UUID, prefer: EngineName | None = None
) -> Journey:
    """Where this client stands, in its own tenant session. `prefer` is the platform to plan for
    while none was chosen for it."""
    client, slug = (
        await session.execute(
            text("SELECT name, slug FROM organizations WHERE id = :tid"), {"tid": tenant_id}
        )
    ).one()
    task = await read_task(session, tenant_id=tenant_id)
    engine = next_engine(task.engine if task else None, prefer)
    account = papers_account(engine) if engine is not None else None
    application = (
        await read_application(session, tenant_id=tenant_id, account=account)
        if account is not None
        else None
    )
    filed = await session.scalar(
        text("SELECT EXISTS (SELECT 1 FROM number_applications WHERE tenant_id = :tid)"),
        {"tid": tenant_id},
    )
    kyc = await read_kyc(session, tenant_id=tenant_id)
    held = await held_numbers(session)
    new = tuple(n for n in held if engine is not None and n.engine == engine)
    old = tuple(n for n in held if n.engine is not None and n.engine != engine)
    if new:
        step = await _with_a_number(
            session,
            tenant_id=tenant_id,
            selected=get_settings().engine == engine,
            new=new,
            old=old,
        )
    else:
        owed = await certificate_owed(session, tenant_id=tenant_id, task=task)
        step = _before_a_number(kyc, owed, application)
    buys_for_itself = step == "number" and await _buys_for_itself(
        session, tenant_id=tenant_id, engine=engine
    )
    return Journey(
        tenant_id=tenant_id,
        client=str(client),
        slug=str(slug),
        step=step,
        engine=engine,
        account=account,
        kyc=kyc,
        task=task,
        application=application,
        new_numbers=new,
        old_numbers=old,
        forwarded=tuple(
            ForwardedHere(
                id=line.id,
                e164=line.e164,
                to_number_id=line.whyb_number_id,
                working=line.status == "working",
            )
            for line in await forwarding.list_lines(session)
        ),
        filed=bool(filed),
        buys_for_itself=buys_for_itself,
    )


# --- what an operator and a client do ------------------------------------------------------


async def start(
    session: AsyncSession, *, tenant_id: UUID, engine: EngineName | None = None
) -> None:
    """Put this client in line, on `engine` when one is chosen. A client that has its number on
    one platform is not moved to another from here."""
    if engine is not None:
        before = await read_journey(session, tenant_id=tenant_id, prefer=engine)
        if before.engine != engine and before.new_numbers:
            raise ProblemError.conflict(
                "new_number_already_given",
                "This client already has its number on another platform.",
                remediation="Give that number up on the client's Numbers page first.",
            )
    await session.execute(
        text(
            "INSERT INTO new_number_tasks (id, tenant_id, engine) VALUES (:id, :tid, :engine) "
            "ON CONFLICT (tenant_id) DO UPDATE SET "
            "engine = COALESCE(EXCLUDED.engine, new_number_tasks.engine), updated_at = now()"
        ),
        {"id": uuid7(), "tid": tenant_id, "engine": engine},
    )


async def change_engine(session: AsyncSession, *, tenant_id: UUID, engine: EngineName) -> Journey:
    """Plan this client's number on another platform, while no phone company has its documents or
    a number for it. What it was told stands: no message to a client names a platform."""
    await session.execute(
        text("SELECT 1 FROM new_number_tasks WHERE tenant_id = :tid FOR UPDATE"),
        {"tid": tenant_id},
    )
    if not (await read_journey(session, tenant_id=tenant_id)).can_change_engine:
        raise ProblemError.conflict(
            "new_number_already_under_way",
            "This client's documents were sent already, or it has its number.",
            remediation="Finish it there, or give that number up on its Numbers page first.",
        )
    await start(session, tenant_id=tenant_id, engine=engine)
    return await read_journey(session, tenant_id=tenant_id)


async def tell_client(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    engine: EngineName | None = None,
    certificate: CertificateKind | None = None,
    note: str | None = None,
) -> Journey:
    """Write to the client about the one thing that is its turn, starting its journey if it has
    none. `certificate` asks for a further certificate, which makes that its turn. `engine` is the
    platform to plan for where none was chosen: a client that has its own stays on it."""
    planned = (await read_journey(session, tenant_id=tenant_id, prefer=engine)).engine
    await start(session, tenant_id=tenant_id, engine=planned)
    if certificate is not None:
        if (await read_journey(session, tenant_id=tenant_id)).step not in (
            "send",
            "fix",
            "certificate",
        ):
            raise ProblemError.conflict(
                "new_number_certificate_not_needed",
                "A certificate is asked for only before the documents are sent.",
                remediation="Read where this client stands again.",
            )
        await session.execute(
            text(
                "UPDATE new_number_tasks SET certificate_wanted = :kind, "
                "certificate_asked_at = now(), updated_at = now() WHERE tenant_id = :tid"
            ),
            {"kind": certificate, "tid": tenant_id},
        )
    journey = await read_journey(session, tenant_id=tenant_id)
    if journey.turn != "client":
        raise ProblemError.conflict(
            "new_number_not_the_clients_turn",
            "There is nothing for this client to do right now.",
            remediation="Read where it stands again.",
        )
    await session.execute(
        text(
            "UPDATE new_number_tasks SET told_step = :step, told_at = now(), ask_note = :note, "
            "updated_at = now() WHERE tenant_id = :tid"
        ),
        {"step": journey.step, "note": (note or "").strip() or None, "tid": tenant_id},
    )
    # The literal, so `scripts/check_job_wiring` reads the job name at its enqueue site.
    await enqueue_outbox(
        session,
        job="notify_new_number",
        payload={"tenant_id": str(tenant_id), "step": journey.step},
    )
    return await read_journey(session, tenant_id=tenant_id)


async def assert_certificate_asked(session: AsyncSession, *, tenant_id: UUID, kind: str) -> None:
    """A further certificate is taken only while one is asked for, and only that one."""
    task = await read_task(session, tenant_id=tenant_id)
    if not await certificate_owed(session, tenant_id=tenant_id, task=task):
        raise ProblemError.business_rule(
            "new_number_certificate_not_asked",
            "No further certificate is needed right now.",
            remediation="Your phone numbers page says what is next.",
        )
    assert task is not None and task.certificate_wanted is not None
    if kind not in CERTIFICATES[task.certificate_wanted]:
        raise ProblemError.business_rule(
            "new_number_other_certificate",
            "This is not the certificate we asked for.",
            remediation="Check which one your new number needs, and send that.",
        )


async def callers_told(session: AsyncSession, *, tenant_id: UUID) -> Journey:
    """The client's word that its callers have the new number. Refused while one of its own lines
    still sends them to the old one, or has not been shown to reach the new one where a test can
    show it."""
    journey = await read_journey(session, tenant_id=tenant_id)
    if journey.step != "callers":
        raise ProblemError.conflict(
            "new_number_not_there_yet",
            "Your new number is not ready for your callers yet.",
            remediation="Keep using your old number. We will write to you when it is.",
        )
    if not all(journey.reaches_new(line) for line in journey.forwarded):
        raise ProblemError.business_rule(
            "new_number_still_forwards",
            "Your existing number does not reach the new one yet.",
            remediation="Change where it forwards and test it, then press this again.",
        )
    await session.execute(
        text(
            "UPDATE new_number_tasks SET callers_told_at = now(), updated_at = now() "
            "WHERE tenant_id = :tid"
        ),
        {"tid": tenant_id},
    )
    return await read_journey(session, tenant_id=tenant_id)


async def assert_replaced(session: AsyncSession, *, tenant_id: UUID, number_id: UUID) -> None:
    """The New numbers list gives up only a number another one replaces. Whether it may go yet is
    `last_number.refuse_last_number`'s, as for every release."""
    journey = await read_journey(session, tenant_id=tenant_id)
    if number_id not in {number.id for number in journey.old_numbers}:
        raise ProblemError.not_found("Number")


async def planned_on(session: AsyncSession, *, tenant_id: UUID, engine: str) -> None:
    """The client's journey goes on from `engine`, where it now has a number."""
    await start(session, tenant_id=tenant_id)
    await session.execute(
        text(
            "UPDATE new_number_tasks SET engine = :engine, updated_at = now() "
            "WHERE tenant_id = :tid"
        ),
        {"engine": engine, "tid": tenant_id},
    )


async def given(session: AsyncSession, *, tenant_id: UUID, number_id: UUID, engine: str) -> None:
    """A client was given a number on an account of ours: its journey goes on from there, and the
    number it stands in for is remembered so the client pays one rent
    (`billing/number_rental.covered_by_old_number`). That is the same number, when it was taken
    back less than a month ago and is recorded again; else the one on the platform it leaves."""
    if engine not in ENGINE_NUMBER_PROVIDER:
        return
    await planned_on(session, tenant_id=tenant_id, engine=engine)
    await session.execute(
        text(
            "UPDATE phone_numbers me SET replaces_number_id = (SELECT o.id FROM phone_numbers o "
            "WHERE o.id <> me.id AND o.engine_owned AND ((o.e164 = me.e164 "
            "AND o.released_at > now() - interval '1 month') OR (o.released_at IS NULL "
            "AND o.provider = ANY(:elsewhere) AND NOT EXISTS (SELECT 1 FROM phone_numbers r "
            "WHERE r.replaces_number_id = o.id AND r.released_at IS NULL))) "
            "ORDER BY (o.e164 = me.e164) DESC, o.released_at DESC NULLS LAST, o.created_at, o.id "
            "LIMIT 1), updated_at = now() "
            "WHERE me.id = :nid AND me.replaces_number_id IS NULL"
        ),
        {
            "nid": number_id,
            "elsewhere": [p for e, p in ENGINE_NUMBER_PROVIDER.items() if e != engine],
        },
    )


_CLIENTS_SQL: Final = (
    "SELECT id FROM organizations WHERE deleted_at IS NULL AND closed_at IS NULL "
    "ORDER BY created_at, id"
)
_TURN_ORDER: Final[dict[Turn, int]] = {"operator": 0, "client": 1, "carrier": 2, "nobody": 3}


async def journeys(directory: AsyncSession, *, prefer: EngineName | None) -> list[Journey]:
    """Every open client that has a number or is on its way to one, each read in its own session:
    the ones we can move first."""
    tenants = [UUID(str(t)) for t in (await directory.scalars(text(_CLIENTS_SQL))).all()]
    found: list[Journey] = []
    for tenant_id in tenants:
        async with tenant_session(tenant_id) as session:
            journey = await read_journey(session, tenant_id=tenant_id, prefer=prefer)
        if journey.task is not None or journey.new_numbers or journey.old_numbers:
            found.append(journey)
    return sorted(found, key=lambda j: (_TURN_ORDER[j.turn], j.client.casefold()))


def left_on_another(held: Sequence[HeldNumber], *, on: EngineName) -> bool:
    """One of this client's numbers is held by a platform other than `on`, which can neither answer
    it nor call from it."""
    return any(n.engine not in (None, on) for n in held)


@dataclass(frozen=True, slots=True)
class ToMove:
    """Open clients with a number on another platform, and those of them with none on this one."""

    clients: int
    without: int


async def clients_to_move(directory: AsyncSession, *, on: EngineName) -> ToMove:
    """How many the New numbers list still has to bring to `on`. Who they are and where each stands
    is that list's alone (`journeys`)."""
    clients = without = 0
    tenants = [UUID(str(t)) for t in (await directory.scalars(text(_CLIENTS_SQL))).all()]
    for tenant_id in tenants:
        async with tenant_session(tenant_id) as session:
            held = await held_numbers(session)
        if left_on_another(held, on=on):
            clients += 1
            without += not any(n.engine == on for n in held)
    return ToMove(clients=clients, without=without)


def engine_choice(name: EngineName | None) -> EngineName | None:
    """A platform a client's number can be got on, or a refusal."""
    if name is None or name in {account.engine for account in number_accounts()}:
        return name
    raise ProblemError(
        kind="validation",
        code="number_account_not_reachable",
        title="That phone-number account is not set up",
        detail="This deployment has no key for the platform that holds these numbers.",
        remediation="Add that platform's key in Platform configuration, then try again.",
    )


__all__ = [
    "MAX_NUMBERS",
    "WHOSE_TURN",
    "Application",
    "FiledBy",
    "ForwardedHere",
    "HeldNumber",
    "Journey",
    "Step",
    "Task",
    "ToMove",
    "Turn",
    "assert_certificate_asked",
    "assert_replaced",
    "callers_told",
    "certificate_owed",
    "certificates",
    "change_engine",
    "clients_to_move",
    "engine_choice",
    "given",
    "held_numbers",
    "journeys",
    "left_on_another",
    "next_engine",
    "planned_on",
    "read_application",
    "read_journey",
    "read_task",
    "start",
    "tell_client",
]

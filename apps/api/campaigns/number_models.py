"""Who a bought number is registered to, and what a month of it costs a client.

Two tables, both written once and never changed.

**`number_holders` — WHOSE CONNECTION IS THIS.** RETIRED: clients buy numbers in their own
business name with their own papers (D-1097), so nothing writes or reads it and a later
release drops it. The registered owner of the connection is
the CLIENT, not WHYB Voice, and that is the whole difference between connecting a number for
a business and reselling numbers to strangers. The identity is collected ONCE per tenant
and reused for every subsequent number, because a holder that could be edited after a
number was registered would mean the connection is registered to somebody who no longer
matches our record — the operator's copy and ours would disagree and only theirs counts.
The immutability is a database trigger rather than a UI convention for that reason.

**`number_price_attestations` — WHAT A MONTH COSTS THE CLIENT, IN RUPEES.** Hard rule 7,
and the same standard `billing/rates` already applies to every other vendor figure: no
price reaches a client's bill because it was in a constant somebody chose. The vendor's
own quote is in USD and is OUR cost (`phone_numbers.monthly_rental_usd`); what a client
is charged is an operator's attestation of a rupee figure they can point at an invoice
for. Until one is recorded, a purchase refuses rather than inventing a margin.

PLATFORM-SCOPED, NOT TENANT-SCOPED, and deliberately: one attested rate applies to every
client. A per-tenant rate is a pricing decision nobody has taken (OPERATIONS §2 gate 26),
and a table shaped for one would invite it to be taken by accident.
"""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from apps.api.db.base import Base, PKMixin, TimestampMixin

#: Is the connection registered to a person or to a registered business? The operator asks
#: for different documents for each, so it is recorded rather than inferred from whether a
#: company name was typed.
HOLDER_TYPES = ("individual", "business")


class NumberHolder(PKMixin, Base):
    """The one identity every number of this tenant is registered to. INSERT-only.

    `tenant_id` is UNIQUE rather than indexed: "collected once, then reused" is the rule,
    and a second row would be a second answer to a question that must have one. The
    conflict is the refusal, so two browser tabs cannot produce two holders.
    """

    __tablename__ = "number_holders"
    __table_args__ = (CheckConstraint(f"holder_type IN {HOLDER_TYPES!r}", name="holder_type_enum"),)

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, unique=True
    )
    holder_type: Mapped[str] = mapped_column(String, nullable=False)
    holder_name: Mapped[str] = mapped_column(Text, nullable=False)
    holder_email: Mapped[str] = mapped_column(Text, nullable=False)
    #: The person at the client who gave it. NOT NULL: an identity nobody is named on
    #: evidences nothing.
    recorded_by: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class NumberPriceAttestation(PKMixin, Base):
    """One operator's statement of what a number-month costs a client, in INR. INSERT-only.

    A rate change is a NEW row; the latest wins and the history survives, because a number
    bought last month was sold at last month's attested figure and
    `phone_numbers.client_inr_per_month` froze it. Editing the rate in place would leave
    the frozen figures unexplainable.
    """

    __tablename__ = "number_price_attestations"
    __table_args__ = (
        CheckConstraint("inr_per_month > 0", name="inr_per_month_positive"),
        CheckConstraint("length(btrim(source)) > 0", name="source_present"),
    )

    #: NUMERIC, INR, never float (hard rule 7).
    inr_per_month: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    #: WHAT THE OPERATOR READ — the invoice, the order form, the carrier's quote. Hard
    #: rule 11 requires the evidence to travel with the claim, and a bare number on a
    #: pricing screen is exactly the figure that gets repeated later as if it were a fact.
    source: Mapped[str] = mapped_column(Text, nullable=False)
    attested_by: Mapped[UUID] = mapped_column(
        ForeignKey("admin_users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class EngineNumberPurchase(PKMixin, Base):
    """One client request to buy a number on the engine in use (D-1097, D-1134).

    Keyed by the caller's idempotency key, per tenant, so a double-click or a retried request
    buys one number. The row is committed in `renting` BEFORE the vendor is asked, and moved
    to `recorded` (with the `phone_numbers` row) or `refused` after; a row left in `renting`
    by a lost response is finished by reading the number back from the vendor, never by
    renting again.
    """

    __tablename__ = "engine_number_purchases"
    __table_args__ = (
        CheckConstraint(
            "status IN ('renting', 'recorded', 'refused', 'failed')", name="status_enum"
        ),
        CheckConstraint("direction IN ('inbound', 'outbound', 'both')", name="direction_enum"),
        CheckConstraint("requested_by IN ('client', 'admin')", name="requested_by_enum"),
        CheckConstraint("idempotency_key ~ '^[A-Za-z0-9_-]{8,100}$'", name="idempotency_key_shape"),
        CheckConstraint("vendor_number ~ '^[0-9]{8,15}$'", name="vendor_number_digits"),
        CheckConstraint(
            "status <> 'recorded' OR number_id IS NOT NULL", name="recorded_has_number"
        ),
        # 'thinnest' and `workspace_id` stay while rows a retired engine left hold them
        # (D-1124); nothing writes either now.
        CheckConstraint("engine IN ('thinnest', 'bolna', 'pipecat')", name="engine_enum"),
        CheckConstraint(
            "engine <> 'thinnest' OR workspace_id IS NOT NULL", name="workspace_on_thinnest"
        ),
        UniqueConstraint("tenant_id", "idempotency_key"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)
    vendor_number: Mapped[str] = mapped_column(Text, nullable=False)
    #: The engine the number is bought on; an unfinished purchase is resumed there.
    engine: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'thinnest'"))
    workspace_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    agent_id: Mapped[UUID | None] = mapped_column(nullable=True)
    direction: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'renting'"))
    number_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("phone_numbers.id", ondelete="RESTRICT"), nullable=True
    )
    refusal_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_by: Mapped[str] = mapped_column(Text, nullable=False)
    #: When a buy was asked for, committed before the request: an unfinished purchase
    #: without it never asked, so a number our shared account holds is not its own.
    buy_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class NumberApplication(PKMixin, TimestampMixin, Base):
    """A business's documents at one account its number is rented from (D-1117, migration
    e7b2c9d4f1a6). One row per account, moved on by its answer. `sending` is committed before the
    account is asked, so a lost answer is looked up and never sent twice. `note` is the account's
    own reason, for operators: it names vendors (D-679)."""

    __tablename__ = "number_applications"
    __table_args__ = (
        CheckConstraint("account IN ('plivo', 'bolna', 'exotel', 'other')", name="account_enum"),
        CheckConstraint(
            "status IN ('sending', 'submitted', 'accepted', 'rejected', 'suspended', 'expired', "
            "'unknown')",
            name="status_enum",
        ),
        CheckConstraint("filed_by IN ('request', 'itself', 'hand')", name="filed_by_enum"),
        CheckConstraint(
            "vendor_ref IS NULL OR vendor_ref ~ '^[A-Za-z0-9._:/-]{1,128}$'",
            name="vendor_ref_shape",
        ),
        CheckConstraint("note IS NULL OR char_length(note) <= 1000", name="note_bounded"),
        CheckConstraint(
            "carrier_account_ref IS NULL OR carrier_account_ref ~ '^[A-Z0-9]{10,40}$'",
            name="carrier_account_ref_shape",
        ),
        UniqueConstraint("tenant_id", "account"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    account: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    vendor_ref: Mapped[str | None] = mapped_column(Text)
    #: Sent through the account's own request on an operator's press (`request`) or with nobody
    #: pressing (`itself`, `campaigns/papers_by_itself`), or filed by a person at the account and
    #: recorded here (`hand`).
    filed_by: Mapped[str] = mapped_column(Text, nullable=False)
    #: Part of the name we file under: a lapsed application is replaced by another.
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    note: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: The business's own sub-account at the account the application was filed for (D-1126,
    #: migration f3a8c1d6b742), and so the one its numbers are bought into. None: filed for the
    #: account itself, as every Plivo application before D-1126 was.
    carrier_account_ref: Mapped[str | None] = mapped_column(Text)


class CarrierAccount(PKMixin, TimestampMixin, Base):
    """A client business's own sub-account at the phone company (D-1126, migration
    f3a8c1d6b742): its papers are filed for it and its numbers bought into it, with OUR main
    credentials. Only the sub-account's id is kept; its own token is never stored.

    `active`: in use. `missing`: the phone company no longer has it (deleted in its console);
    the next filing or check finds it by name or makes another. `closed`: deleted by us after
    the account closed and every number left it."""

    __tablename__ = "carrier_accounts"
    __table_args__ = (
        CheckConstraint("carrier IN ('plivo')", name="carrier_enum"),
        CheckConstraint("status IN ('active', 'missing', 'closed')", name="status_enum"),
        CheckConstraint("vendor_ref ~ '^[A-Z0-9]{10,40}$'", name="vendor_ref_shape"),
        CheckConstraint("char_length(name) BETWEEN 1 AND 100", name="name_bounded"),
        CheckConstraint("(status = 'closed') = (closed_at IS NOT NULL)", name="closed_at_set"),
        UniqueConstraint("tenant_id", "carrier"),
        UniqueConstraint("carrier", "vendor_ref"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    carrier: Mapped[str] = mapped_column(Text, nullable=False)
    #: What it is named at the phone company: our id for the business, nothing about it.
    name: Mapped[str] = mapped_column(Text, nullable=False)
    #: The phone company's id for it (Plivo's sub-account Auth ID).
    vendor_ref: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class NewNumberTask(PKMixin, TimestampMixin, Base):
    """One client on its way to its new number (D-1117). Holds only what no other row does; where
    the client stands is `campaigns/new_numbers.read_journey`."""

    __tablename__ = "new_number_tasks"
    __table_args__ = (
        CheckConstraint("engine IS NULL OR engine IN ('bolna', 'pipecat')", name="engine_enum"),
        CheckConstraint(
            "certificate_wanted IS NULL OR certificate_wanted IN ('registration', 'gst')",
            name="certificate_enum",
        ),
        CheckConstraint(
            "(certificate_wanted IS NULL) = (certificate_asked_at IS NULL)",
            name="certificate_asked",
        ),
        CheckConstraint(
            "ask_note IS NULL OR char_length(ask_note) <= 500", name="ask_note_bounded"
        ),
        UniqueConstraint("tenant_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    #: The platform whose account it is got on; None: the one offered first.
    engine: Mapped[str | None] = mapped_column(Text)
    #: A certificate the account needs and we do not hold, and since when we ask for it.
    certificate_wanted: Mapped[str | None] = mapped_column(Text)
    certificate_asked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: The operator's own words to the client. Never the account's: those name vendors.
    ask_note: Mapped[str | None] = mapped_column(Text)
    #: The step the client was last written to about, and when.
    told_step: Mapped[str | None] = mapped_column(Text)
    told_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: The client said its callers have the new number.
    callers_told_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


__all__ = [
    "HOLDER_TYPES",
    "CarrierAccount",
    "EngineNumberPurchase",
    "NewNumberTask",
    "NumberApplication",
    "NumberHolder",
    "NumberPriceAttestation",
]

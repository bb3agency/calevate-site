"""Who a bought number is registered to, and what a month of it costs a client.

Two tables, both written once and never changed, for two facts a purchase cannot proceed
without.

**`number_holders` — WHOSE CONNECTION IS THIS.** The registered owner of the connection is
the CLIENT, not Calevate, and that is the whole difference between connecting a number for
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
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from apps.api.db.base import Base, PKMixin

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


__all__ = ["HOLDER_TYPES", "NumberHolder", "NumberPriceAttestation"]


class EngineNumberPurchase(PKMixin, Base):
    """One client request to buy a number: in its own ThinnestAI workspace (D-693) or on Bolna.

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
        CheckConstraint("engine IN ('thinnest', 'bolna')", name="engine_enum"),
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
    #: The client's own workspace a ThinnestAI number is rented in; None on Bolna, whose
    #: numbers are bought into our one account.
    workspace_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    agent_id: Mapped[UUID | None] = mapped_column(nullable=True)
    direction: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'renting'"))
    number_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("phone_numbers.id", ondelete="RESTRICT"), nullable=True
    )
    refusal_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_by: Mapped[str] = mapped_column(Text, nullable=False)
    #: When a Bolna buy was asked for, committed before the request: an unfinished purchase
    #: without it never asked, so a number our shared account holds is not its own.
    buy_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

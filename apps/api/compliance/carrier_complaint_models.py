"""Complaints a phone company forwards about calls from a client's number (migration d49804666cb1).

One row per complaint (TRAI's UCC process, `engine/carrier_complaints`). FORCE-RLS'd with the
strict `tenant_isolation` policy and one `FOR SELECT` policy for an UNTENANTED session: the
operator's queue, the carrier sweep and the deadline check read every client's complaints.
"""

from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column

from apps.api.db.base import Base, PKMixin, TimestampMixin
from apps.api.engine.carrier_complaints import COMPLAINT_STATUSES

CARRIERS = ("plivo",)
_CARRIERS_SQL = ", ".join(repr(c) for c in CARRIERS)


class CarrierComplaint(PKMixin, TimestampMixin, Base):
    __tablename__ = "carrier_complaints"
    __table_args__ = (
        CheckConstraint(f"status IN {COMPLAINT_STATUSES!r}", name="status_enum"),
        CheckConstraint(f"carrier IN ({_CARRIERS_SQL})", name="carrier_enum"),
        UniqueConstraint("carrier", "reference_id", name="uq_carrier_complaints_reference"),
        Index("ix_carrier_complaints_tenant_registered", "tenant_id", "registered_at"),
        Index(
            "ix_carrier_complaints_awaiting_proof",
            "proof_due_at",
            postgresql_where=text("status IN ('open', 'rejected')"),
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    carrier: Mapped[str] = mapped_column(Text, nullable=False)
    #: The carrier's id of the complaint (`PUCC-YYYY-NNNNNNNNN` on Plivo).
    reference_id: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    #: The client's number that made the call, and the complainant's.
    from_e164: Mapped[str] = mapped_column(Text, nullable=False)
    to_e164: Mapped[str] = mapped_column(Text, nullable=False)
    #: Our call, when the carrier's call id matched one of our loop's.
    call_id: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    carrier_call_id: Mapped[str | None] = mapped_column(Text)
    call_date: Mapped[date | None] = mapped_column(Date)
    category: Mapped[str | None] = mapped_column(Text)
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: The carrier's time of the state held: deliveries are unordered and a later one wins.
    changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    proof_due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    proof_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    proof_sent_by: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    owner_told_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


__all__ = ["CARRIERS", "CarrierComplaint"]

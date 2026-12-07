"""A case groups one borrower scenario's documents and results."""

from __future__ import annotations

import uuid
from datetime import date, datetime

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.enums import CaseSource, CaseStatus, EmploymentType, Market, Pillar, Product
from app.db.models._common import created_at_column, enum_type, tenant_id_column, uuid_pk


class Case(Base):
    __tablename__ = "cases"
    __table_args__ = (
        # LP = the underwriting pillar (the schema doc calls it loan_processing); LM = loss
        # mitigation.
        sa.CheckConstraint("case_ref ~ '^(LP|LM|PL)-[0-9]{4,}$'", name="case_ref_format"),
        sa.CheckConstraint(
            "borrower_names IS NULL OR jsonb_typeof(borrower_names) = 'array'",
            name="borrower_names_is_array",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    # The tenant (lender) the case belongs to. Every table with a case_id carries the same value,
    # filled from here by a trigger, so Row-Level Security can be switched on without a join.
    tenant_id: Mapped[uuid.UUID | None] = tenant_id_column()
    # Human reference such as LP-0001. Assigned by app.services.cases from a sequence per prefix.
    case_ref: Mapped[str] = mapped_column(sa.String(32), unique=True)
    pillar: Mapped[Pillar] = mapped_column(enum_type(Pillar, "pillar"))
    title: Mapped[str] = mapped_column(sa.String(200))
    # The profile is entered later (PUT /cases/{id}/profile), so these start empty.
    # A JSON array of strings.
    borrower_names: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    employment_type: Mapped[EmploymentType | None] = mapped_column(
        enum_type(EmploymentType, "employment_type"), nullable=True
    )
    reference_date: Mapped[date | None] = mapped_column(sa.Date, nullable=True)
    # What is being asked for. Lookups return mortgage cases unless a caller asks otherwise.
    product: Mapped[Product] = mapped_column(
        enum_type(Product, "product"),
        default=Product.MORTGAGE,
        server_default=Product.MORTGAGE.value,
    )
    market: Mapped[Market] = mapped_column(
        enum_type(Market, "market"), default=Market.US, server_default=Market.US.value
    )
    source: Mapped[CaseSource] = mapped_column(
        enum_type(CaseSource, "source"),
        default=CaseSource.STAFF,
        server_default=CaseSource.STAFF.value,
    )
    status: Mapped[CaseStatus] = mapped_column(
        enum_type(CaseStatus, "status"),
        default=CaseStatus.OPEN,
        server_default=CaseStatus.OPEN.value,
    )
    last_activity_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now()
    )
    created_by: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id"))
    created_at: Mapped[datetime] = created_at_column()

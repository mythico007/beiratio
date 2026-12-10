"""SQLAlchemy models shared by the API; re-exported from app.main."""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import JSON, Boolean, Column, Date, DateTime, ForeignKey, Integer, Numeric, String, Table, Text, Time, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from .work_item_links import HasWorkItems


class Base(DeclarativeBase):
    pass


work_item_documents = Table(
    "work_item_documents", Base.metadata,
    Column("record_id", ForeignKey("work_items.id"), primary_key=True),
    Column("document_id", ForeignKey("documents.id"), primary_key=True),
)
resolution_documents = Table(
    "resolution_documents", Base.metadata,
    Column("record_id", ForeignKey("resolutions.id"), primary_key=True),
    Column("document_id", ForeignKey("documents.id"), primary_key=True),
)
offer_documents = Table(
    "offer_documents", Base.metadata,
    Column("record_id", ForeignKey("offers.id"), primary_key=True),
    Column("document_id", ForeignKey("documents.id"), primary_key=True),
)
inspection_documents = Table(
    "inspection_documents", Base.metadata,
    Column("record_id", ForeignKey("inspections.id"), primary_key=True),
    Column("document_id", ForeignKey("documents.id"), primary_key=True),
)
project_documents = Table(
    "project_documents", Base.metadata,
    Column("record_id", ForeignKey("projects.id"), primary_key=True),
    Column("document_id", ForeignKey("documents.id"), primary_key=True),
)


class HasDocuments:
    @property
    def document_ids(self) -> list[int]:
        return [document.id for document in self.documents]


class CommunityRecord(Base):
    __tablename__ = "communities"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(180))
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class CommunityDeleteExportReceipt(Base):
    __tablename__ = "community_delete_export_receipts"
    id: Mapped[int] = mapped_column(primary_key=True)
    community_id: Mapped[int] = mapped_column(ForeignKey("communities.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    exported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CommunityMember(Base):
    __tablename__ = "community_members"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    community_id: Mapped[int] = mapped_column(ForeignKey("communities.id"), primary_key=True)


class ContractorCommunity(Base):
    __tablename__ = "contractor_communities"
    contractor_id: Mapped[int] = mapped_column(ForeignKey("contractors.id"), primary_key=True)
    community_id: Mapped[int] = mapped_column(ForeignKey("communities.id"), primary_key=True)


class ContractorContact(Base):
    __tablename__ = "contractor_contacts"
    id: Mapped[int] = mapped_column(primary_key=True)
    contractor_id: Mapped[int] = mapped_column(ForeignKey("contractors.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(80), default="")
    email: Mapped[str] = mapped_column(String(255), default="")


class CommunityOwned:
    community_id: Mapped[int] = mapped_column(ForeignKey("communities.id"), index=True)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default="viewer")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    token_version: Mapped[int] = mapped_column(Integer, default=0)
    memberships: Mapped[list[CommunityMember]] = relationship(cascade="all, delete-orphan", lazy="selectin")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class DashboardPreference(Base):
    __tablename__ = "dashboard_preferences"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    community_id: Mapped[int] = mapped_column(ForeignKey("communities.id"), primary_key=True)
    layout: Mapped[dict] = mapped_column(JSON, default=dict)


class NavigationPreference(Base):
    __tablename__ = "navigation_preferences"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    community_id: Mapped[int] = mapped_column(ForeignKey("communities.id"), primary_key=True)
    order: Mapped[list[str]] = mapped_column(JSON, default=list)


class ColumnPreference(Base):
    __tablename__ = "column_preferences"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    table_key: Mapped[str] = mapped_column(String(80), primary_key=True)
    order: Mapped[list[str]] = mapped_column(JSON, default=list)


class WorkItem(HasDocuments, CommunityOwned, Base):
    __tablename__ = "work_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(240))
    category: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(40), default="Offen")
    priority: Mapped[str] = mapped_column(String(20), default="Mittel")
    assignee: Mapped[str] = mapped_column(String(120), default="")
    due_date: Mapped[str] = mapped_column(String(10), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    number: Mapped[str | None] = mapped_column(String(80), nullable=True)
    creation_date: Mapped[date] = mapped_column(Date, default=date.today)
    contractor_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    contractor_contact_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    contractor_contact_name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    contractor_contact_phone: Mapped[str] = mapped_column(String(60), default="", server_default="")
    documents: Mapped[list[Document]] = relationship(secondary=work_item_documents, lazy="selectin")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class Project(HasWorkItems, HasDocuments, CommunityOwned, Base):
    __tablename__ = "projects"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(240))
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(40), default="Geplant")
    assignee: Mapped[str] = mapped_column(String(120), default="")
    implementing_contractor_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    implementing_contact_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    contractor_contact_name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    contractor_contact_phone: Mapped[str] = mapped_column(String(60), default="", server_default="")
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    tasks: Mapped[list[dict]] = mapped_column(JSON, default=list)
    milestones: Mapped[list[dict]] = mapped_column(JSON, default=list)
    documents: Mapped[list[Document]] = relationship(secondary=project_documents, lazy="selectin")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class Document(HasWorkItems, CommunityOwned, Base):
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    category: Mapped[str] = mapped_column(String(100), default="Allgemein")
    version: Mapped[str] = mapped_column(String(30), default="1.0")
    filename: Mapped[str] = mapped_column(String(80), unique=True)
    original_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    content_type: Mapped[str] = mapped_column(String(120), default="application/octet-stream")
    storage_type: Mapped[str] = mapped_column(String(20), default="local")
    onedrive_drive_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    onedrive_item_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    onedrive_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    cached_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    uploaded_by: Mapped[str] = mapped_column(String(255))
    document_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class Resolution(HasWorkItems, HasDocuments, CommunityOwned, Base):
    __tablename__ = "resolutions"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(80))
    title: Mapped[str] = mapped_column(String(240))
    meeting_date: Mapped[str] = mapped_column(String(10), default="")
    status: Mapped[str] = mapped_column(String(40), default="Beschlossen")
    text: Mapped[str] = mapped_column(Text, default="")
    work_item_numbers: Mapped[list[str]] = mapped_column(JSON, default=list)
    documents: Mapped[list[Document]] = relationship(secondary=resolution_documents, lazy="selectin")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class Offer(HasWorkItems, HasDocuments, CommunityOwned, Base):
    __tablename__ = "offers"
    id: Mapped[int] = mapped_column(primary_key=True)
    supplier: Mapped[str] = mapped_column(String(180))
    contractor_id: Mapped[int | None] = mapped_column(ForeignKey("contractors.id"), nullable=True)
    contractor_contact_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    subject: Mapped[str] = mapped_column(String(240))
    amount: Mapped[int] = mapped_column(Integer, default=0)
    offer_date: Mapped[str] = mapped_column(String(10), default="")
    binding_until: Mapped[str] = mapped_column(String(10), default="")
    status: Mapped[str] = mapped_column(String(40), default="Prüfung")
    details: Mapped[str] = mapped_column(Text, default="")
    documents: Mapped[list[Document]] = relationship(secondary=offer_documents, lazy="selectin")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class Inspection(HasWorkItems, HasDocuments, CommunityOwned, Base):
    __tablename__ = "inspections"
    id: Mapped[int] = mapped_column(primary_key=True)
    object_name: Mapped[str] = mapped_column(String(180))
    inspection_type: Mapped[str] = mapped_column(String(140))
    due_date: Mapped[str] = mapped_column(String(10))
    provider: Mapped[str] = mapped_column(String(180), default="")
    contractor_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    contractor_contact_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(40), default="Geplant")
    notes: Mapped[str] = mapped_column(Text, default="")
    documents: Mapped[list[Document]] = relationship(secondary=inspection_documents, lazy="selectin")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class Meter(CommunityOwned, Base):
    __tablename__ = "meters"
    __table_args__ = (
        UniqueConstraint("community_id", "meter_number", name="uq_meter_community_number"),
        UniqueConstraint("replaces_meter_id", name="uq_meter_replacement_previous"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(180))
    meter_number: Mapped[str | None] = mapped_column(String(120), nullable=True)
    meter_type: Mapped[str] = mapped_column(String(80))
    building: Mapped[str] = mapped_column(String(120), default="")
    installation_location: Mapped[str] = mapped_column("location", String(240), default="")
    unit: Mapped[str] = mapped_column(String(20), default="kWh")
    temperature_stale_hours: Mapped[int] = mapped_column(Integer, default=24)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    replaces_meter_id: Mapped[int | None] = mapped_column(ForeignKey("meters.id", ondelete="RESTRICT"), nullable=True)
    replacement_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    replaced_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    readings: Mapped[list[MeterReading]] = relationship(cascade="all, delete-orphan", lazy="selectin")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class MeterReading(CommunityOwned, Base):
    __tablename__ = "meter_readings"
    __table_args__ = (UniqueConstraint("meter_id", "reading_date", "reading_time", "reading_fold", name="uq_meter_reading_timestamp_fold"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    meter_id: Mapped[int] = mapped_column(ForeignKey("meters.id", ondelete="CASCADE"), index=True)
    reading_date: Mapped[date] = mapped_column(Date)
    reading_time: Mapped[time] = mapped_column(Time, default=time.min)
    reading_fold: Mapped[int] = mapped_column(Integer, default=0)
    value: Mapped[Decimal] = mapped_column(Numeric(16, 3))
    rollover_modulus: Mapped[Decimal | None] = mapped_column(Numeric(16, 3), nullable=True)
    created_by: Mapped[str] = mapped_column(String(255))
    is_replacement_reading: Mapped[bool] = mapped_column(Boolean, default=False)
    photos: Mapped[list[MeterReadingPhoto]] = relationship(cascade="all, delete-orphan", lazy="selectin")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class MeterReadingPhoto(Base):
    __tablename__ = "meter_reading_photos"
    id: Mapped[int] = mapped_column(primary_key=True)
    reading_id: Mapped[int] = mapped_column(ForeignKey("meter_readings.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(64))
    original_filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(80))


class MeterAlertRule(CommunityOwned, Base):
    __tablename__ = "meter_alert_rules"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), default="")
    scope: Mapped[str] = mapped_column(String(10), default="meter")
    meter_id: Mapped[int | None] = mapped_column(ForeignKey("meters.id", ondelete="CASCADE"), nullable=True, index=True)
    meter_type: Mapped[str] = mapped_column(String(80), default="")
    check_type: Mapped[str] = mapped_column(String(20), default="consumption")
    period_days: Mapped[int] = mapped_column(Integer, default=30)
    warn_threshold: Mapped[Decimal | None] = mapped_column(Numeric(16, 3), nullable=True)
    critical_threshold: Mapped[Decimal | None] = mapped_column(Numeric(16, 3), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    notify_email: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))


class Contractor(HasWorkItems, Base):
    __tablename__ = "contractors"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(180))
    trade: Mapped[str] = mapped_column(String(100))
    trades: Mapped[list[str]] = mapped_column(JSON, default=list)
    services: Mapped[str] = mapped_column(String(240), default="")
    contact_person: Mapped[str] = mapped_column(String(120), default="")
    phone: Mapped[str] = mapped_column(String(80), default="")
    mobile: Mapped[str] = mapped_column(String(80), default="")
    website: Mapped[str] = mapped_column(String(2048), default="")
    email: Mapped[str] = mapped_column(String(255), default="")
    contact_email: Mapped[str] = mapped_column(String(255), default="", server_default="")
    street: Mapped[str] = mapped_column(String(180), default="")
    postal_code: Mapped[str] = mapped_column(String(20), default="")
    city: Mapped[str] = mapped_column(String(120), default="")
    important: Mapped[bool] = mapped_column(Boolean, default=False)
    inactive: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
    memberships: Mapped[list[ContractorCommunity]] = relationship(cascade="all, delete-orphan", lazy="selectin")
    contacts: Mapped[list[ContractorContact]] = relationship(cascade="all, delete-orphan", lazy="selectin")

    @property
    def community_ids(self) -> list[int]:
        return [membership.community_id for membership in self.memberships]


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(String(255))
    action: Mapped[str] = mapped_column(String(40))
    entity: Mapped[str] = mapped_column(String(80))
    entity_id: Mapped[int] = mapped_column(Integer)
    details: Mapped[str] = mapped_column(Text, default="")
    community_id: Mapped[int | None] = mapped_column(ForeignKey("communities.id"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[str] = mapped_column(Text)

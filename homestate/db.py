"""Database models (SQLAlchemy 2). Runs on SQLite for the MVP and Postgres/Supabase in production.

Design rules enforced by the schema:
- Every fact about a property is an Evidence row with a source, collection date and a verified flag.
- Ownership data (public record) lives on Property; contact data lives on Contact; permission to
  contact lives on Consent. Holding a phone number never implies permission to use it.
- Pipeline changes are appended to StageHistory so conversion analytics can be rebuilt.
"""
from __future__ import annotations

import builtins
import enum
from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON, Boolean, Date, DateTime, Enum, Float, ForeignKey, Integer, String, Text,
    UniqueConstraint, create_engine, Index,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from .config import settings


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class Stage(str, enum.Enum):
    discovered = "New opportunity discovered"
    researched = "Research completed"
    validated = "Opportunity validated"
    permission_verified = "Contact permission verified"
    contacted = "Contacted"
    interested = "Interested"
    inspection_scheduled = "Inspection scheduled"
    inspection_completed = "Inspection completed"
    estimate_delivered = "Estimate delivered"
    follow_up = "Follow-up required"
    won = "Job won"
    lost = "Job lost"
    not_qualified = "Not qualified"
    do_not_contact = "Do not contact"


class EvidenceKind(str, enum.Enum):
    construction_year = "construction_year"
    roof_permit = "roof_permit"
    gutter_permit = "gutter_permit"
    renovation_permit = "renovation_permit"
    new_construction_permit = "new_construction_permit"
    storm_verified = "storm_verified"        # ground-truth storm report (SPC/NCEI) near the property
    storm_unverified = "storm_unverified"    # warning polygon / radar only
    inbound_inquiry = "inbound_inquiry"      # homeowner asked us directly (form, call, agent)
    public_request = "public_request"        # public post asking for roofing/gutter help
    referral = "referral"
    sale = "sale"
    owner_occupancy = "owner_occupancy"
    inspection_finding = "inspection_finding"  # entered by qualified staff after an inspection


class Territory(Base):
    __tablename__ = "territories"
    fips: Mapped[str] = mapped_column(String(5), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    state: Mapped[str] = mapped_column(String(2))
    tier: Mapped[int] = mapped_column(Integer, default=2)
    priority_weight: Mapped[float] = mapped_column(Float, default=1.0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    zip_include: Mapped[list | None] = mapped_column(JSON, nullable=True)
    zip_exclude: Mapped[list | None] = mapped_column(JSON, nullable=True)


class Property(Base):
    __tablename__ = "properties"
    __table_args__ = (
        UniqueConstraint("county_fips", "parcel_id", name="uq_property_parcel"),
        Index("ix_property_address_key", "address_key"),
        Index("ix_property_zip", "zip"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    parcel_id: Mapped[str | None] = mapped_column(String(64))
    address_line: Mapped[str] = mapped_column(String(200))
    address_key: Mapped[str] = mapped_column(String(200))  # normalized dedup key
    city: Mapped[str | None] = mapped_column(String(80))
    state: Mapped[str | None] = mapped_column(String(2))
    zip: Mapped[str | None] = mapped_column(String(5))
    county_fips: Mapped[str | None] = mapped_column(String(5), ForeignKey("territories.fips"))
    tract_geoid: Mapped[str | None] = mapped_column(String(11))
    lat: Mapped[float | None] = mapped_column(Float)
    lon: Mapped[float | None] = mapped_column(Float)
    property_class: Mapped[str] = mapped_column(String(30), default="unknown")  # single_family|townhouse|condo|multi_family|other|unknown
    year_built: Mapped[int | None] = mapped_column(Integer)
    sqft: Mapped[int | None] = mapped_column(Integer)
    occupancy: Mapped[str] = mapped_column(String(20), default="unknown")  # owner_occupied|rental|vacant|unknown
    occupancy_basis: Mapped[str | None] = mapped_column(String(120))     # e.g. "SDAT homestead flag"
    owner_name_public: Mapped[str | None] = mapped_column(String(200))   # public record; NOT contact permission
    last_sale_date: Mapped[date | None] = mapped_column(Date)
    last_roof_permit: Mapped[date | None] = mapped_column(Date)
    last_gutter_permit: Mapped[date | None] = mapped_column(Date)
    permits_checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    evidence: Mapped[list["Evidence"]] = relationship(back_populates="property", cascade="all, delete-orphan")
    lead: Mapped["Lead | None"] = relationship(back_populates="property", uselist=False)


class Evidence(Base):
    __tablename__ = "evidence"
    __table_args__ = (UniqueConstraint("property_id", "kind", "source_ref", name="uq_evidence_source"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("properties.id"))
    kind: Mapped[EvidenceKind] = mapped_column(Enum(EvidenceKind, native_enum=False, length=40))
    summary: Mapped[str] = mapped_column(String(300))
    detail: Mapped[dict | None] = mapped_column(JSON)
    source_name: Mapped[str] = mapped_column(String(120))
    source_url: Mapped[str | None] = mapped_column(String(500))
    source_ref: Mapped[str] = mapped_column(String(200))   # stable id within the source (permit no, report id...)
    observed_on: Mapped[date | None] = mapped_column(Date)  # when the fact happened
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.5)

    property: Mapped[Property] = relationship(back_populates="evidence")


class Lead(Base):
    __tablename__ = "leads"
    id: Mapped[int] = mapped_column(primary_key=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("properties.id"), unique=True)
    roof_score: Mapped[int] = mapped_column(Integer, default=0)
    gutter_score: Mapped[int] = mapped_column(Integer, default=0)
    score: Mapped[int] = mapped_column(Integer, default=0, index=True)
    classification: Mapped[str] = mapped_column(String(40), default="Low priority")
    categories: Mapped[list] = mapped_column(JSON, default=list)
    confidence: Mapped[str] = mapped_column(String(10), default="low")  # low|medium|high
    explanation: Mapped[dict] = mapped_column(JSON, default=dict)
    scoring_version: Mapped[int] = mapped_column(Integer, default=1)
    stage: Mapped[Stage] = mapped_column(Enum(Stage, native_enum=False, length=40), default=Stage.discovered, index=True)
    source: Mapped[str] = mapped_column(String(60), default="discovery")  # discovery|inbound_form|ai_agent|referral|import
    campaign: Mapped[str | None] = mapped_column(String(120))
    assigned_to: Mapped[str | None] = mapped_column(String(120))
    follow_up_date: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    estimated_value: Mapped[float | None] = mapped_column(Float)
    actual_value: Mapped[float | None] = mapped_column(Float)
    service_won: Mapped[str | None] = mapped_column(String(20))  # roof|gutter|both
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    last_scored_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime)

    property: Mapped[Property] = relationship(back_populates="lead")
    contacts: Mapped[list["Contact"]] = relationship(back_populates="lead", cascade="all, delete-orphan")
    history: Mapped[list["StageHistory"]] = relationship(back_populates="lead", cascade="all, delete-orphan",
                                                          order_by="StageHistory.at")

    @builtins.property
    def code(self) -> str:
        return f"HS-{self.id:06d}"


class StageHistory(Base):
    __tablename__ = "stage_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id"))
    from_stage: Mapped[str | None] = mapped_column(String(40))
    to_stage: Mapped[str] = mapped_column(String(40))
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    by: Mapped[str] = mapped_column(String(120), default="system")
    note: Mapped[str | None] = mapped_column(String(500))
    lead: Mapped[Lead] = relationship(back_populates="history")


class Contact(Base):
    __tablename__ = "contacts"
    id: Mapped[int] = mapped_column(primary_key=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id"))
    name: Mapped[str | None] = mapped_column(String(160))
    phone: Mapped[str | None] = mapped_column(String(20))   # E.164
    email: Mapped[str | None] = mapped_column(String(200))
    source: Mapped[str] = mapped_column(String(60))         # inbound_form|ai_agent|referral|licensed_provider:<name>
    source_detail: Mapped[str | None] = mapped_column(String(300))
    obtained_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    phone_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    lead: Mapped[Lead] = relationship(back_populates="contacts")
    consents: Mapped[list["Consent"]] = relationship(back_populates="contact", cascade="all, delete-orphan")


class Consent(Base):
    """Immutable consent record. Revocation sets revoked_at; rows are never deleted."""
    __tablename__ = "consents"
    id: Mapped[int] = mapped_column(primary_key=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id"))
    channel: Mapped[str] = mapped_column(String(10))      # phone|sms|email|mail
    purpose: Mapped[str] = mapped_column(String(20))      # marketing|transactional
    consent_type: Mapped[str] = mapped_column(String(30)) # express_written|express|existing_relationship
    disclosure_text: Mapped[str] = mapped_column(Text)    # exact language shown to the person
    captured_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    capture_source: Mapped[str] = mapped_column(String(200))  # URL / form id / call recording id
    ip_address: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(300))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)
    revoked_via: Mapped[str | None] = mapped_column(String(120))
    contact: Mapped[Contact] = relationship(back_populates="consents")


class Suppression(Base):
    __tablename__ = "suppressions"
    __table_args__ = (UniqueConstraint("channel", "value", name="uq_suppression"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    channel: Mapped[str] = mapped_column(String(10))   # phone|sms|email|mail|all
    value: Mapped[str] = mapped_column(String(200))    # normalized phone/email/address_key
    reason: Mapped[str] = mapped_column(String(40))    # opt_out|internal_dnc|national_dnc|state_dnc|legal_hold|bounce
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    note: Mapped[str | None] = mapped_column(String(300))


class ContactAttempt(Base):
    __tablename__ = "contact_attempts"
    id: Mapped[int] = mapped_column(primary_key=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id"))
    channel: Mapped[str] = mapped_column(String(10))
    purpose: Mapped[str] = mapped_column(String(20))
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    allowed: Mapped[bool] = mapped_column(Boolean)
    decision_reasons: Mapped[list] = mapped_column(JSON, default=list)
    outcome: Mapped[str | None] = mapped_column(String(60))
    by: Mapped[str] = mapped_column(String(120), default="system")


class StormEvent(Base):
    __tablename__ = "storm_events"
    __table_args__ = (UniqueConstraint("source", "source_ref", name="uq_storm_source"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    event_date: Mapped[date] = mapped_column(Date, index=True)
    event_type: Mapped[str] = mapped_column(String(20))   # hail|wind|tornado|warning
    magnitude: Mapped[float | None] = mapped_column(Float)  # inches (hail) / mph (wind)
    lat: Mapped[float | None] = mapped_column(Float)
    lon: Mapped[float | None] = mapped_column(Float)
    location: Mapped[str | None] = mapped_column(String(120))
    county: Mapped[str | None] = mapped_column(String(80))
    state: Mapped[str | None] = mapped_column(String(2))
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    severe: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str] = mapped_column(String(40))
    source_ref: Mapped[str] = mapped_column(String(200))
    source_url: Mapped[str | None] = mapped_column(String(500))
    comments: Mapped[str | None] = mapped_column(Text)
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class TractStat(Base):
    __tablename__ = "tract_stats"
    geoid: Mapped[str] = mapped_column(String(11), primary_key=True)
    county_fips: Mapped[str] = mapped_column(String(5), index=True)
    name: Mapped[str] = mapped_column(String(160))
    acs_year: Mapped[int] = mapped_column(Integer)
    housing_units: Mapped[int | None] = mapped_column(Integer)
    median_year_built: Mapped[int | None] = mapped_column(Integer)
    owner_occupied_rate: Mapped[float | None] = mapped_column(Float)
    single_family_detached_share: Mapped[float | None] = mapped_column(Float)
    median_home_value: Mapped[int | None] = mapped_column(Integer)
    area_score: Mapped[int | None] = mapped_column(Integer)
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Campaign(Base):
    __tablename__ = "campaigns"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160), unique=True)
    channel: Mapped[str] = mapped_column(String(20))   # google_search|lsa|meta|direct_mail|email|sms|canvass|seo
    service: Mapped[str] = mapped_column(String(20))   # roof|gutter|both|storm
    county_fips: Mapped[str | None] = mapped_column(String(5))
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft|approved|active|paused|ended
    content: Mapped[dict] = mapped_column(JSON, default=dict)
    budget_monthly: Mapped[float | None] = mapped_column(Float)
    spend_to_date: Mapped[float] = mapped_column(Float, default=0)
    approved_by: Mapped[str | None] = mapped_column(String(120))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class JobRun(Base):
    __tablename__ = "job_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    job: Mapped[str] = mapped_column(String(60))
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    ok: Mapped[bool | None] = mapped_column(Boolean)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)


_engine = None
_Session = None


def engine(url: str | None = None):
    global _engine, _Session
    if _engine is None or url:
        u = url or settings().database_url
        kw = {"connect_args": {"check_same_thread": False}} if u.startswith("sqlite") else {"pool_pre_ping": True}
        _engine = create_engine(u, **kw)
        _Session = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def SessionLocal():
    engine()
    return _Session()


def init_db(url: str | None = None) -> None:
    Base.metadata.create_all(engine(url))

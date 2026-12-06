from datetime import date, datetime, timezone
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON, CheckConstraint, Column, Computed, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, Table,
    UniqueConstraint, text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def now() -> datetime:
    return datetime.now(timezone.utc)


class Role(StrEnum):
    ADMIN = "admin"
    LAB = "lab"


class ProjectStatus(StrEnum):
    ACTIVE = "进行中"
    ANALYSIS = "分析中"
    COMPLETE = "已完成"
    ARCHIVED = "已归档"


class Base(DeclarativeBase):
    pass


user_indicators = Table(
    "user_indicators", Base.metadata,
    Column("user_id", ForeignKey("app_users.id"), primary_key=True),
    Column("indicator_id", ForeignKey("indicators.id"), primary_key=True),
)


class User(Base):
    __tablename__ = "app_users"
    __table_args__ = (CheckConstraint("role IN ('admin', 'lab')", name="ck_users_role"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    username: Mapped[str] = mapped_column(String(80), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16))
    full_name: Mapped[str] = mapped_column(String(100), server_default="")
    personnel_no: Mapped[str] = mapped_column(String(60), server_default="")
    position: Mapped[str] = mapped_column(String(100), server_default="")
    department_id: Mapped[UUID | None] = mapped_column(ForeignKey("departments.id"))
    favorite_indicators: Mapped[list["Indicator"]] = relationship(secondary=user_indicators, order_by="Indicator.id")


class LoginSession(Base):
    __tablename__ = "login_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("app_users.id", ondelete="CASCADE"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (
        CheckConstraint("name ~ '[^[:space:]]'", name="ck_project_name"),
        CheckConstraint("status IN ('进行中', '分析中', '已完成', '已归档')", name="ck_project_status"),
        CheckConstraint("business_year BETWEEN 1900 AND 9999", name="ck_project_business_year"),
        CheckConstraint("business_type IN ('', '例行监测', '委托监测', '采测分离', '其他')", name="ck_project_business_type"),
        CheckConstraint("(period_type = '月度' AND period_month IS NOT NULL AND period_month BETWEEN 1 AND 12 AND period_quarter IS NULL) OR "
                        "(period_type = '季度' AND period_quarter IS NOT NULL AND period_quarter BETWEEN 1 AND 4 AND period_month IS NULL) OR "
                        "(period_type IN ('', '其他') AND period_month IS NULL AND period_quarter IS NULL)", name="ck_project_period"),
        CheckConstraint("expected_bottles >= 0", name="ck_project_expected_bottles"),
        CheckConstraint("(revoked_at IS NOT NULL) = (revoked_by IS NOT NULL) AND "
                        "(revoked_at IS NOT NULL) = (revoke_reason <> '')", name="ck_project_revoke_facts"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(String(500), default="", server_default=text("''"))
    status: Mapped[str] = mapped_column(String(8), default=ProjectStatus.ACTIVE, server_default="进行中")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("app_users.id"))
    updated_by: Mapped[UUID] = mapped_column(ForeignKey("app_users.id"))
    series_id: Mapped[UUID | None] = mapped_column(ForeignKey("monitoring_series.id"), index=True)
    business_year: Mapped[int | None]
    period_type: Mapped[str] = mapped_column(String(12), server_default="")
    period_month: Mapped[int | None]
    period_quarter: Mapped[int | None]
    period_notes: Mapped[str] = mapped_column(String(160), server_default="")
    business_type: Mapped[str] = mapped_column(String(16), server_default="")
    client_name: Mapped[str] = mapped_column(String(160), server_default="")
    sampling_organization: Mapped[str] = mapped_column(String(160), server_default="")
    notified_on: Mapped[date | None]
    expected_bottles: Mapped[int | None]
    due_on: Mapped[date | None]
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[UUID | None] = mapped_column(ForeignKey("app_users.id"))
    revoke_reason: Mapped[str] = mapped_column(String(500), server_default="")

    series: Mapped["MonitoringSeries | None"] = relationship()


class ProjectChange(Base):
    __tablename__ = "project_changes"
    __table_args__ = (
        CheckConstraint("action IN ('create', 'edit', 'status', 'revoke')", name="ck_project_change_action"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("app_users.id"))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    action: Mapped[str] = mapped_column(String(12))
    changes: Mapped[dict] = mapped_column(JSON)


class WaterCategory(StrEnum):
    SURFACE = "地表水"
    GROUND = "地下水"
    WASTEWATER = "污水"


WATER_CODES = {WaterCategory.SURFACE: "DB", WaterCategory.GROUND: "DX", WaterCategory.WASTEWATER: "FS"}
SURFACE_TARGETS = ("Ⅰ类", "Ⅱ类", "Ⅲ类", "Ⅳ类", "Ⅴ类", "待确认")
WATER_VALUES_SQL = ", ".join(f"'{category}'" for category in WaterCategory)
SURFACE_TARGETS_SQL = ", ".join(f"'{target}'" for target in ("", *SURFACE_TARGETS))


class CatalogRecord:
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(160))
    active: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    notes: Mapped[str] = mapped_column(String(500), server_default="")


class Department(CatalogRecord, Base):
    __tablename__ = "departments"
    __table_args__ = (UniqueConstraint("name", name="uq_department_name"),)


class MonitoringSeries(CatalogRecord, Base):
    __tablename__ = "monitoring_series"
    __table_args__ = (UniqueConstraint("name", name="uq_monitoring_series_name"),)


class MonitoringSite(CatalogRecord, Base):
    __tablename__ = "monitoring_sites"
    __table_args__ = (
        UniqueConstraint("category", "code", name="uq_site_category_code"),
        CheckConstraint(f"category IN ({WATER_VALUES_SQL})", name="ck_site_category"),
        CheckConstraint(f"category <> '地表水' OR quality_target IN ({SURFACE_TARGETS_SQL})",
                        name="ck_site_surface_target"),
    )

    category: Mapped[str] = mapped_column(String(16))
    code: Mapped[str] = mapped_column(String(64))
    region: Mapped[str] = mapped_column(String(100), server_default="")
    water_body: Mapped[str] = mapped_column(String(100), server_default="")
    location: Mapped[str] = mapped_column(String(500), server_default="")
    evaluation_basis: Mapped[str] = mapped_column(String(160), server_default="")
    quality_target: Mapped[str] = mapped_column(String(100), server_default="")


class Indicator(CatalogRecord, Base):
    __tablename__ = "indicators"
    __table_args__ = (UniqueConstraint("name", name="uq_indicator_name"),)


class MethodVersion(CatalogRecord, Base):
    __tablename__ = "method_versions"
    __table_args__ = (
        UniqueConstraint("indicator_id", "standard_no", "version", name="uq_method_version"),
        UniqueConstraint("id", "indicator_id", name="uq_method_id_indicator"),
        CheckConstraint(f"sample_categories <@ ARRAY[{WATER_VALUES_SQL}]::varchar[] "
                        "AND array_position(sample_categories, NULL) IS NULL", name="ck_method_sample_categories"),
    )

    indicator_id: Mapped[UUID] = mapped_column(ForeignKey("indicators.id"))
    standard_no: Mapped[str] = mapped_column(String(100))
    version: Mapped[str] = mapped_column(String(60))
    sample_categories: Mapped[list[str]] = mapped_column(ARRAY(String(16)), server_default=text("'{}'"))
    scope: Mapped[str] = mapped_column(String(500), server_default="")
    source: Mapped[str] = mapped_column(String(160), server_default="")
    official_url: Mapped[str] = mapped_column(String(1000), server_default="")


bottle_indicators = Table(
    "bottle_indicators", Base.metadata,
    Column("combination_id", ForeignKey("bottle_combinations.id"), primary_key=True),
    Column("indicator_id", ForeignKey("indicators.id"), primary_key=True),
)


class BottleCombination(CatalogRecord, Base):
    __tablename__ = "bottle_combinations"
    __table_args__ = (UniqueConstraint("name", name="uq_bottle_name"),)

    indicators: Mapped[list[Indicator]] = relationship(secondary=bottle_indicators, order_by=Indicator.id)


class Equipment(CatalogRecord, Base):
    __tablename__ = "equipment"
    __table_args__ = (UniqueConstraint("code", name="uq_equipment_code"),)

    code: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(100))
    category: Mapped[str] = mapped_column(String(100))
    manufacturer: Mapped[str] = mapped_column(String(100), server_default="")
    serial_no: Mapped[str] = mapped_column(String(100), server_default="")
    location: Mapped[str] = mapped_column(String(100), server_default="")


class ReferenceChange(Base):
    __tablename__ = "reference_changes"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    resource: Mapped[str] = mapped_column(String(40))
    record_id: Mapped[UUID] = mapped_column(index=True)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("app_users.id"))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    action: Mapped[str] = mapped_column(String(12))
    changes: Mapped[dict] = mapped_column(JSON)


class SampleReceipt(Base):
    __tablename__ = "sample_receipts"
    __table_args__ = (
        UniqueConstraint("id", "project_id", name="uq_receipt_project"),
        CheckConstraint("checklist_status IN ('未收到', '待核对', '已核对')", name="ck_receipt_checklist"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    receiver_id: Mapped[UUID] = mapped_column(ForeignKey("app_users.id"))
    receiver_name: Mapped[str] = mapped_column(String(100))
    recorded_by: Mapped[UUID] = mapped_column(ForeignKey("app_users.id"))
    sender: Mapped[str] = mapped_column(String(160), server_default="")
    notes: Mapped[str] = mapped_column(String(500), server_default="")
    checklist_status: Mapped[str] = mapped_column(String(16))
    request_digest: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


sample_indicators = Table(
    "sample_indicators", Base.metadata,
    Column("sample_id", ForeignKey("samples.id"), primary_key=True),
    Column("indicator_id", ForeignKey("indicators.id"), primary_key=True, index=True),
)


class Sample(Base):
    __tablename__ = "samples"
    __table_args__ = (
        ForeignKeyConstraint(["receipt_id", "project_id"], ["sample_receipts.id", "sample_receipts.project_id"]),
        CheckConstraint(f"category IN ('', {WATER_VALUES_SQL})", name="ck_sample_category"),
        CheckConstraint("status IN ('已接收', '待核对', '已取消')", name="ck_sample_status"),
        CheckConstraint("NOT blind OR site_id IS NULL", name="ck_sample_blind_site"),
        CheckConstraint("original_code ~ '[^[:space:]]'", name="ck_sample_original_code"),
        CheckConstraint("(status = '已取消') = (cancel_reason <> '')", name="ck_sample_cancel_reason"),
        Index("ix_samples_project_code", "project_id", "original_code"),
        UniqueConstraint("project_id", "normalized_code", "bottle_no", name="uq_sample_bottle_no"),
        CheckConstraint("bottle_no > 0", name="ck_sample_bottle_no"),
        CheckConstraint("(reviewed_at IS NULL) = (reviewed_by IS NULL)", name="ck_sample_review_actor"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))
    receipt_id: Mapped[UUID] = mapped_column(index=True)
    original_code: Mapped[str] = mapped_column(String(160), index=True)
    normalized_code: Mapped[str] = mapped_column(String(160), Computed(
        "translate(original_code, 'abcdefghijklmnopqrstuvwxyz', 'ABCDEFGHIJKLMNOPQRSTUVWXYZ')", persisted=True), index=True)
    bottle_no: Mapped[int]
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[UUID | None] = mapped_column(ForeignKey("app_users.id"))
    category: Mapped[str] = mapped_column(String(16))
    site_id: Mapped[UUID | None] = mapped_column(ForeignKey("monitoring_sites.id"), index=True)
    site_snapshot: Mapped[dict | None] = mapped_column(JSON)
    recognition: Mapped[dict] = mapped_column(JSON)
    blind: Mapped[bool]
    sampled_on: Mapped[date | None]
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    bottle_id: Mapped[UUID | None] = mapped_column(ForeignKey("bottle_combinations.id"), index=True)
    bottle_name: Mapped[str] = mapped_column(String(160))
    indicator_snapshot: Mapped[list[dict]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16))
    cancel_reason: Mapped[str] = mapped_column(String(500), server_default="")
    notes: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_by: Mapped[UUID] = mapped_column(ForeignKey("app_users.id"))

    indicators: Mapped[list[Indicator]] = relationship(secondary=sample_indicators, order_by=Indicator.id)


class DetectionTask(Base):
    __tablename__ = "detection_tasks"
    __table_args__ = (
        UniqueConstraint("sample_id", "indicator_id", name="uq_task_sample_indicator"),
        ForeignKeyConstraint(["method_id", "indicator_id"], ["method_versions.id", "method_versions.indicator_id"],
                             name="fk_task_method_indicator"),
        CheckConstraint("source IN ('planned', 'additional')", name="ck_task_source"),
        CheckConstraint("cancelled = (cancel_reason <> '')", name="ck_task_cancel_reason"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    sample_id: Mapped[UUID] = mapped_column(ForeignKey("samples.id"))
    indicator_id: Mapped[UUID] = mapped_column(ForeignKey("indicators.id"), index=True)
    indicator_name: Mapped[str] = mapped_column(String(160))
    method_id: Mapped[UUID | None] = mapped_column(index=True)
    method_snapshot: Mapped[dict | None] = mapped_column(JSON)
    assignee_id: Mapped[UUID | None] = mapped_column(ForeignKey("app_users.id"), index=True)
    source: Mapped[str] = mapped_column(String(12))
    cancelled: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    cancel_reason: Mapped[str] = mapped_column(String(500), server_default="")
    notes: Mapped[str] = mapped_column(String(500), server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("app_users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_by: Mapped[UUID] = mapped_column(ForeignKey("app_users.id"))


class TaskMethodReference(Base):
    __tablename__ = "task_method_references"

    task_id: Mapped[UUID] = mapped_column(ForeignKey("detection_tasks.id"), primary_key=True)
    method_id: Mapped[UUID] = mapped_column(ForeignKey("method_versions.id"), primary_key=True, index=True)


class PersonalTaskScope(Base):
    __tablename__ = "personal_task_scopes"

    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("app_users.id"), primary_key=True)
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    needs_review: Mapped[bool] = mapped_column(default=False, server_default=text("false"))


class TaskPlanSubmission(Base):
    __tablename__ = "task_plan_submissions"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("app_users.id"))
    digest: Mapped[str] = mapped_column(String(64))
    result: Mapped[dict] = mapped_column(JSON)

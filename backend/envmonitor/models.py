from datetime import datetime, timezone
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import JSON, CheckConstraint, Column, DateTime, ForeignKey, String, Table, UniqueConstraint, text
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
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(String(500), default="", server_default=text("''"))
    status: Mapped[str] = mapped_column(String(8), default=ProjectStatus.ACTIVE, server_default="进行中")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("app_users.id"))
    updated_by: Mapped[UUID] = mapped_column(ForeignKey("app_users.id"))


class ProjectChange(Base):
    __tablename__ = "project_changes"
    __table_args__ = (
        CheckConstraint("action IN ('create', 'edit', 'status')", name="ck_project_change_action"),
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

from datetime import datetime, timezone
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, String, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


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


class User(Base):
    __tablename__ = "app_users"
    __table_args__ = (CheckConstraint("role IN ('admin', 'lab')", name="ck_users_role"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    username: Mapped[str] = mapped_column(String(80), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16))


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

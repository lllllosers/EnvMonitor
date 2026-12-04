"""Initial users, sessions, projects and project changes."""

import sqlalchemy as sa
from alembic import op

revision = "20261204_01"
down_revision = None


def upgrade():
    op.create_table(
        "app_users",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("username", sa.String(80), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.CheckConstraint("role IN ('admin', 'lab')", name="ck_users_role"),
    )
    op.create_table(
        "login_sessions",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("app_users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_login_sessions_expires_at", "login_sessions", ["expires_at"])
    op.create_table(
        "projects",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.String(500), server_default="", nullable=False),
        sa.Column("status", sa.String(8), server_default="进行中", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("app_users.id"), nullable=False),
        sa.Column("updated_by", sa.Uuid(), sa.ForeignKey("app_users.id"), nullable=False),
        sa.CheckConstraint("name ~ '[^[:space:]]'", name="ck_project_name"),
        sa.CheckConstraint("status IN ('进行中', '分析中', '已完成', '已归档')", name="ck_project_status"),
    )
    op.create_table(
        "project_changes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("app_users.id"), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("action", sa.String(12), nullable=False),
        sa.Column("changes", sa.JSON(), nullable=False),
        sa.CheckConstraint("action IN ('create', 'edit', 'status')", name="ck_project_change_action"),
    )
    op.create_index("ix_project_changes_project_id", "project_changes", ["project_id"])


def downgrade():
    raise RuntimeError("初始迁移回退会删除项目数据，请使用已验证的备份恢复方案。")

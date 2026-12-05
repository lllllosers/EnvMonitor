"""Add detection tasks, historical method references and personal scope confirmations."""

from alembic import op

revision = "20261205_04"
down_revision = "20261205_03"


def upgrade():
    op.create_unique_constraint("uq_method_id_indicator", "method_versions", ["id", "indicator_id"])
    op.execute("""
        CREATE TABLE detection_tasks (
            id UUID PRIMARY KEY,
            sample_id UUID NOT NULL REFERENCES samples (id),
            indicator_id UUID NOT NULL REFERENCES indicators (id),
            indicator_name VARCHAR(160) NOT NULL,
            method_id UUID,
            method_snapshot JSON,
            assignee_id UUID REFERENCES app_users (id),
            source VARCHAR(12) NOT NULL,
            cancelled BOOLEAN NOT NULL DEFAULT false,
            cancel_reason VARCHAR(500) NOT NULL DEFAULT '',
            notes VARCHAR(500) NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL,
            created_by UUID NOT NULL REFERENCES app_users (id),
            updated_at TIMESTAMPTZ NOT NULL,
            updated_by UUID NOT NULL REFERENCES app_users (id),
            CONSTRAINT uq_task_sample_indicator UNIQUE (sample_id, indicator_id),
            CONSTRAINT fk_task_method_indicator FOREIGN KEY (method_id, indicator_id)
                REFERENCES method_versions (id, indicator_id),
            CONSTRAINT ck_task_source CHECK (source IN ('planned', 'additional')),
            CONSTRAINT ck_task_cancel_reason CHECK (cancelled = (cancel_reason <> ''))
        )
    """)
    for field in ("indicator_id", "method_id", "assignee_id"):
        op.create_index(f"ix_detection_tasks_{field}", "detection_tasks", [field])
    op.execute("""
        CREATE TABLE task_method_references (
            task_id UUID NOT NULL REFERENCES detection_tasks (id),
            method_id UUID NOT NULL REFERENCES method_versions (id),
            PRIMARY KEY (task_id, method_id)
        )
    """)
    op.create_index("ix_task_method_references_method_id", "task_method_references", ["method_id"])
    op.execute("""
        CREATE TABLE personal_task_scopes (
            project_id UUID NOT NULL REFERENCES projects (id),
            user_id UUID NOT NULL REFERENCES app_users (id),
            confirmed_at TIMESTAMPTZ NOT NULL,
            needs_review BOOLEAN NOT NULL DEFAULT false,
            PRIMARY KEY (project_id, user_id)
        )
    """)


def downgrade():
    raise RuntimeError("回退会丢失检测任务和个人范围记录，请使用经验证的迁移前备份。")

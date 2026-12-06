"""Keep bottle identity and independent review facts for the receipt workflow."""

from alembic import op

revision = "20261205_05"
down_revision = "20261205_04"


def upgrade():
    op.execute("""
        ALTER TABLE projects ADD COLUMN revoked_at timestamptz,
            ADD COLUMN revoked_by uuid REFERENCES app_users (id),
            ADD COLUMN revoke_reason varchar(500) NOT NULL DEFAULT '',
            ADD CONSTRAINT ck_project_revoke_facts CHECK (
                (revoked_at IS NOT NULL) = (revoked_by IS NOT NULL) AND
                (revoked_at IS NOT NULL) = (revoke_reason <> '')
            );
        ALTER TABLE project_changes DROP CONSTRAINT ck_project_change_action;
        ALTER TABLE project_changes ADD CONSTRAINT ck_project_change_action
            CHECK (action IN ('create', 'edit', 'status', 'revoke'));
        ALTER TABLE samples ADD COLUMN normalized_code varchar(160) GENERATED ALWAYS AS
            (translate(original_code, 'abcdefghijklmnopqrstuvwxyz', 'ABCDEFGHIJKLMNOPQRSTUVWXYZ')) STORED,
            ADD COLUMN bottle_no integer,
            ADD COLUMN reviewed_at timestamptz,
            ADD COLUMN reviewed_by uuid REFERENCES app_users (id),
            ADD CONSTRAINT ck_sample_review_actor CHECK ((reviewed_at IS NULL) = (reviewed_by IS NULL));
        WITH numbered AS (
            SELECT s.id, row_number() OVER (
                PARTITION BY s.project_id, s.normalized_code
                ORDER BY COALESCE(s.received_at, r.received_at), s.created_at, s.id
            ) AS number
            FROM samples s JOIN sample_receipts r ON r.id = s.receipt_id
        )
        UPDATE samples s SET bottle_no = numbered.number FROM numbered WHERE s.id = numbered.id;
        ALTER TABLE samples ALTER COLUMN bottle_no SET NOT NULL,
            ADD CONSTRAINT ck_sample_bottle_no CHECK (bottle_no > 0),
            ADD CONSTRAINT uq_sample_bottle_no UNIQUE (project_id, normalized_code, bottle_no);
        CREATE INDEX ix_samples_normalized_code ON samples (normalized_code);
        CREATE TABLE task_plan_submissions (
            id UUID PRIMARY KEY,
            project_id UUID NOT NULL REFERENCES projects (id),
            actor_id UUID NOT NULL REFERENCES app_users (id),
            digest varchar(64) NOT NULL,
            result json NOT NULL
        );
    """)


def downgrade():
    raise RuntimeError("回退会丢失项目撤销和样品核对资料，请使用经验证的迁移前备份。")

"""Store project monitoring periods and physical sample receipts."""

from alembic import op

revision = "20261205_03"
down_revision = "20261205_02"


def upgrade():
    op.execute("""
        CREATE TABLE monitoring_series (
            id UUID PRIMARY KEY,
            name VARCHAR(160) NOT NULL,
            active BOOLEAN NOT NULL DEFAULT true,
            notes VARCHAR(500) NOT NULL DEFAULT '',
            CONSTRAINT uq_monitoring_series_name UNIQUE (name)
        )
    """)
    op.execute("""
        ALTER TABLE projects
            ADD COLUMN series_id UUID REFERENCES monitoring_series (id),
            ADD COLUMN business_year INTEGER,
            ADD COLUMN period_type VARCHAR(12) NOT NULL DEFAULT '',
            ADD COLUMN period_month INTEGER,
            ADD COLUMN period_quarter INTEGER,
            ADD COLUMN period_notes VARCHAR(160) NOT NULL DEFAULT '',
            ADD COLUMN business_type VARCHAR(16) NOT NULL DEFAULT '',
            ADD COLUMN client_name VARCHAR(160) NOT NULL DEFAULT '',
            ADD COLUMN sampling_organization VARCHAR(160) NOT NULL DEFAULT '',
            ADD COLUMN notified_on DATE,
            ADD COLUMN expected_bottles INTEGER,
            ADD COLUMN due_on DATE,
            ADD CONSTRAINT ck_project_business_year CHECK (business_year BETWEEN 1900 AND 9999),
            ADD CONSTRAINT ck_project_business_type
                CHECK (business_type IN ('', '例行监测', '委托监测', '采测分离', '其他')),
            ADD CONSTRAINT ck_project_period CHECK (
                (period_type = '月度' AND period_month IS NOT NULL AND period_month BETWEEN 1 AND 12 AND period_quarter IS NULL)
                OR (period_type = '季度' AND period_quarter IS NOT NULL AND period_quarter BETWEEN 1 AND 4 AND period_month IS NULL)
                OR (period_type IN ('', '其他') AND period_month IS NULL AND period_quarter IS NULL)
            ),
            ADD CONSTRAINT ck_project_expected_bottles CHECK (expected_bottles >= 0)
    """)
    op.create_index("ix_projects_series_id", "projects", ["series_id"])
    op.execute("""
        CREATE TABLE sample_receipts (
            id UUID PRIMARY KEY,
            project_id UUID NOT NULL REFERENCES projects (id),
            received_at TIMESTAMPTZ NOT NULL,
            receiver_id UUID NOT NULL REFERENCES app_users (id),
            receiver_name VARCHAR(100) NOT NULL,
            recorded_by UUID NOT NULL REFERENCES app_users (id),
            sender VARCHAR(160) NOT NULL DEFAULT '',
            notes VARCHAR(500) NOT NULL DEFAULT '',
            checklist_status VARCHAR(16) NOT NULL,
            request_digest VARCHAR(64) NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            CONSTRAINT uq_receipt_project UNIQUE (id, project_id),
            CONSTRAINT ck_receipt_checklist CHECK (checklist_status IN ('未收到', '待核对', '已核对'))
        )
    """)
    op.create_index("ix_sample_receipts_project_id", "sample_receipts", ["project_id"])
    op.create_index("ix_sample_receipts_received_at", "sample_receipts", ["received_at"])
    op.execute("""
        CREATE TABLE samples (
            id UUID PRIMARY KEY,
            project_id UUID NOT NULL REFERENCES projects (id),
            receipt_id UUID NOT NULL,
            original_code VARCHAR(160) NOT NULL,
            category VARCHAR(16) NOT NULL,
            site_id UUID REFERENCES monitoring_sites (id),
            site_snapshot JSON,
            recognition JSON NOT NULL,
            blind BOOLEAN NOT NULL,
            sampled_on DATE,
            received_at TIMESTAMPTZ,
            bottle_id UUID REFERENCES bottle_combinations (id),
            bottle_name VARCHAR(160) NOT NULL,
            indicator_snapshot JSON NOT NULL,
            status VARCHAR(16) NOT NULL,
            cancel_reason VARCHAR(500) NOT NULL DEFAULT '',
            notes VARCHAR(500) NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            updated_by UUID NOT NULL REFERENCES app_users (id),
            FOREIGN KEY (receipt_id, project_id) REFERENCES sample_receipts (id, project_id),
            CONSTRAINT ck_sample_category CHECK (category IN ('', '地表水', '地下水', '污水')),
            CONSTRAINT ck_sample_status CHECK (status IN ('已接收', '待核对', '已取消')),
            CONSTRAINT ck_sample_blind_site CHECK (NOT blind OR site_id IS NULL),
            CONSTRAINT ck_sample_original_code CHECK (original_code ~ '[^[:space:]]'),
            CONSTRAINT ck_sample_cancel_reason CHECK ((status = '已取消') = (cancel_reason <> ''))
        )
    """)
    for key in ("receipt_id", "original_code", "site_id", "bottle_id"):
        op.create_index(f"ix_samples_{key}", "samples", [key])
    op.create_index("ix_samples_project_code", "samples", ["project_id", "original_code"])
    op.execute("""
        CREATE TABLE sample_indicators (
            sample_id UUID NOT NULL REFERENCES samples (id),
            indicator_id UUID NOT NULL REFERENCES indicators (id),
            PRIMARY KEY (sample_id, indicator_id)
        )
    """)
    op.create_index("ix_sample_indicators_indicator_id", "sample_indicators", ["indicator_id"])


def downgrade():
    raise RuntimeError("回退会丢失项目周期及接收资料，请使用经验证的迁移前备份。")

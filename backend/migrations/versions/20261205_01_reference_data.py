"""Add M1-B reference data and personal profiles."""
from uuid import NAMESPACE_URL, uuid5

import sqlalchemy as sa
from alembic import op

revision = "20261205_01"
down_revision = "20261204_01"

INDICATORS = (
    "氨氮", "亚硝酸盐氮", "总氮", "化学需氧量", "高锰酸盐指数", "总磷", "六价铬",
    "硫化物", "挥发酚", "氰化物", "微生物", "生化需氧量", "甲醛", "溶解性总固体",
)


def catalog_columns():
    return (
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("notes", sa.String(500), server_default="", nullable=False),
    )


def upgrade():
    op.create_table("departments", *catalog_columns(), sa.UniqueConstraint("name", name="uq_department_name"))
    op.create_table(
        "monitoring_sites", *catalog_columns(),
        sa.Column("category", sa.String(16), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.UniqueConstraint("category", "code", name="uq_site_category_code"),
        sa.CheckConstraint("category IN ('地表水', '地下水')", name="ck_site_category"),
    )
    indicators = op.create_table("indicators", *catalog_columns(), sa.UniqueConstraint("name", name="uq_indicator_name"))
    methods = op.create_table(
        "method_versions", *catalog_columns(),
        sa.Column("indicator_id", sa.Uuid(), sa.ForeignKey("indicators.id"), nullable=False),
        sa.Column("standard_no", sa.String(100), nullable=False),
        sa.Column("version", sa.String(60), nullable=False),
        sa.Column("sample_category", sa.String(16), nullable=False, server_default=""),
        sa.UniqueConstraint("indicator_id", "standard_no", "version", name="uq_method_version"),
        sa.CheckConstraint("sample_category IN ('', '地表水', '地下水')", name="ck_method_sample_category"),
    )
    op.create_table("bottle_combinations", *catalog_columns(), sa.UniqueConstraint("name", name="uq_bottle_name"))
    op.create_table(
        "bottle_indicators",
        sa.Column("combination_id", sa.Uuid(), sa.ForeignKey("bottle_combinations.id"), primary_key=True),
        sa.Column("indicator_id", sa.Uuid(), sa.ForeignKey("indicators.id"), primary_key=True),
    )
    op.create_table(
        "equipment", *catalog_columns(),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("model", sa.String(100), nullable=False),
        sa.Column("category", sa.String(100), nullable=False),
        sa.Column("manufacturer", sa.String(100), nullable=False, server_default=""),
        sa.Column("serial_no", sa.String(100), nullable=False, server_default=""),
        sa.Column("location", sa.String(100), nullable=False, server_default=""),
        sa.UniqueConstraint("code", name="uq_equipment_code"),
    )
    op.add_column("app_users", sa.Column("full_name", sa.String(100), nullable=False, server_default=""))
    op.add_column("app_users", sa.Column("personnel_no", sa.String(60), nullable=False, server_default=""))
    op.add_column("app_users", sa.Column("position", sa.String(100), nullable=False, server_default=""))
    op.add_column("app_users", sa.Column("department_id", sa.Uuid(), sa.ForeignKey("departments.id")))
    op.create_table(
        "user_indicators",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("app_users.id"), primary_key=True),
        sa.Column("indicator_id", sa.Uuid(), sa.ForeignKey("indicators.id"), primary_key=True),
    )
    op.create_table(
        "reference_changes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("resource", sa.String(40), nullable=False),
        sa.Column("record_id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("app_users.id"), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("action", sa.String(12), nullable=False),
        sa.Column("changes", sa.JSON(), nullable=False),
    )
    op.create_index("ix_reference_changes_record_id", "reference_changes", ["record_id"])

    # Frozen migration data. IDs are also used to resolve the optional bottle templates.
    ids = {name: uuid5(NAMESPACE_URL, f"envmonitor:indicator:{name}") for name in INDICATORS}
    op.bulk_insert(indicators, [{"id": key, "name": name} for name, key in ids.items()])
    op.bulk_insert(methods, [{
        "id": uuid5(NAMESPACE_URL, "envmonitor:method:HJ535:2009"),
        "name": "水质 氨氮的测定 纳氏试剂分光光度法",
        "indicator_id": ids["氨氮"], "standard_no": "HJ 535—2009", "version": "2009",
    }])


def downgrade():
    raise RuntimeError("回退会丢失基础资料与人员信息，请使用已验证的迁移前备份恢复。")

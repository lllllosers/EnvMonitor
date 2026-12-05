"""Extend water reference data and preserve earlier category selections."""

from uuid import NAMESPACE_URL, uuid5

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision = "20261205_02"
down_revision = "20261205_01"


def upgrade():
    for name, length in (
        ("region", 100), ("water_body", 100), ("location", 500),
        ("evaluation_basis", 160), ("quality_target", 100),
    ):
        op.add_column("monitoring_sites", sa.Column(name, sa.String(length), server_default="", nullable=False))
    op.drop_constraint("ck_site_category", "monitoring_sites", type_="check")
    op.create_check_constraint("ck_site_category", "monitoring_sites", "category IN ('地表水', '地下水', '污水')")
    op.create_check_constraint("ck_site_surface_target", "monitoring_sites",
                               "category <> '地表水' OR quality_target IN ('', 'Ⅰ类', 'Ⅱ类', 'Ⅲ类', 'Ⅳ类', 'Ⅴ类', '待确认')")

    op.add_column("method_versions", sa.Column("sample_categories", ARRAY(sa.String(16)),
                                               server_default=sa.text("'{}'"), nullable=False))
    for name, length in (("scope", 500), ("source", 160), ("official_url", 1000)):
        op.add_column("method_versions", sa.Column(name, sa.String(length), server_default="", nullable=False))
    op.execute("UPDATE method_versions SET sample_categories = ARRAY[sample_category] WHERE sample_category <> ''")
    op.create_check_constraint("ck_method_sample_categories", "method_versions",
                               "sample_categories <@ ARRAY['地表水', '地下水', '污水']::varchar[] "
                               "AND array_position(sample_categories, NULL) IS NULL")
    op.get_bind().execute(sa.text("""
        UPDATE method_versions
        SET scope = :scope, source = :source, official_url = :url,
            sample_categories = CASE WHEN sample_category = '' AND notes = ''
                THEN ARRAY['地表水', '地下水', '污水']::varchar[] ELSE sample_categories END
        WHERE id = :id AND indicator_id = :indicator_id
          AND standard_no = 'HJ 535—2009' AND version = '2009'
          AND name = '水质 氨氮的测定 纳氏试剂分光光度法'
    """), {
        "id": uuid5(NAMESPACE_URL, "envmonitor:method:HJ535:2009"),
        "indicator_id": uuid5(NAMESPACE_URL, "envmonitor:indicator:氨氮"),
        "scope": "用于测定地表水、地下水、生活污水及工业废水中的氨氮。",
        "source": "中华人民共和国生态环境部",
        "url": "https://www.mee.gov.cn/ywgz/fgbz/bz/bzwb/jcffbz/201001/t20100112_184155.shtml",
    })
    op.drop_constraint("ck_method_sample_category", "method_versions", type_="check")
    op.drop_column("method_versions", "sample_category")


def downgrade():
    raise RuntimeError("回退会丢失新增评价资料及方法适用范围，请使用经验证的迁移前备份。")

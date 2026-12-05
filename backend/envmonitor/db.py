import json
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, HTTPException, Request
from sqlalchemy import URL, Engine, create_engine, event, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]
Profile = Literal["dev", "test"]
MIGRATION_LOCK = 177421002


class DatabaseSetupError(Exception):
    def __init__(self, message: str, code: str = "unconfigured") -> None:
        super().__init__(message)
        self.code = code


def password_path(profile: Profile) -> Path:
    return ROOT / f"database.{profile}.local"


def database_engine(profile: Profile, password: str | None = None) -> Engine:
    if profile not in ("dev", "test"):
        raise DatabaseSetupError("数据库配置无效。", "wrong_target")
    name = f"envmonitor_{profile}"
    if password is None:
        try:
            password = password_path(profile).read_text(encoding="utf-8").rstrip("\r\n")
        except (OSError, UnicodeError):
            raise DatabaseSetupError("尚未配置数据库密码，请运行 ConfigureDb。") from None
    if not password:
        raise DatabaseSetupError("数据库密码为空，请重新运行 ConfigureDb。")
    url = URL.create("postgresql+psycopg", username=name, password=password,
                     host="127.0.0.1", port=5432, database=name)
    return create_engine(url, pool_pre_ping=True, connect_args={"connect_timeout": 3},
                         hide_parameters=True)


def verify_target(connection, profile: Profile) -> None:
    if connection.dialect.name != "postgresql":
        raise DatabaseSetupError("EnvMonitor 只支持专用 PostgreSQL 数据库。", "wrong_target")
    database, role, login_role, owner, version = connection.execute(text(
        "SELECT current_database(), current_user, session_user, pg_get_userbyid(datdba), "
        "current_setting('server_version_num') FROM pg_database WHERE datname = current_database()"
    )).one()
    expected = f"envmonitor_{profile}"
    if profile not in ("dev", "test") or database != expected or {role, login_role, owner} != {expected} or not 170000 <= int(version) < 180000:
        raise DatabaseSetupError("数据库、账户或 PostgreSQL 版本不符合 EnvMonitor 配置。", "wrong_target")


@lru_cache(maxsize=1)
def required_columns() -> str:
    from .models import Base

    return json.dumps([
        {"table_name": table.name, "column_name": column.name}
        for table in Base.metadata.tables.values() for column in table.columns
    ] + [{"table_name": "alembic_version", "column_name": "version_num"}])


def verify_migration(connection) -> None:
    from .migrate import migration_heads

    missing = "数据库尚未初始化，请运行 Migrate。"
    try:
        versions = set(connection.scalars(text("SELECT version_num FROM alembic_version")))
    except SQLAlchemyError as exc:
        state = getattr(getattr(exc, "orig", None), "sqlstate", None)
        if state == "42P01":
            raise DatabaseSetupError(missing, "uninitialized") from None
        if state == "42703":
            raise DatabaseSetupError("数据库结构不完整，请检查迁移记录。", "invalid_structure") from None
        raise
    if not versions:
        raise DatabaseSetupError(missing, "uninitialized")
    if versions != migration_heads():
        raise DatabaseSetupError("数据库迁移版本不匹配，请核对应用版本和迁移记录。", "version_mismatch")
    columns_exist = connection.scalar(text("""
        SELECT NOT EXISTS (
            SELECT 1
            FROM json_to_recordset(CAST(:columns AS json)) AS required(table_name text, column_name text)
            LEFT JOIN pg_class AS relation ON relation.oid = to_regclass(required.table_name)
               AND relation.relkind IN ('r', 'p') AND relation.relnamespace = to_regnamespace(current_schema())
            LEFT JOIN pg_attribute AS column_info ON column_info.attrelid = relation.oid
               AND column_info.attname = required.column_name AND column_info.attnum > 0
               AND NOT column_info.attisdropped
            WHERE column_info.attnum IS NULL
        )
    """), {"columns": required_columns()})
    if not columns_exist:
        raise DatabaseSetupError("数据库结构不完整，请检查迁移记录。", "invalid_structure")


def verify_business_database(connection, profile: Profile) -> None:
    verify_target(connection, profile)
    connection.execute(text("SELECT pg_advisory_xact_lock_shared(:key)"), {"key": MIGRATION_LOCK})
    verify_migration(connection)


def check_database(engine: Engine, profile: Profile, *, require_migration: bool = False) -> None:
    try:
        with engine.connect() as connection:
            if require_migration:
                verify_business_database(connection, profile)
            else:
                verify_target(connection, profile)
    except SQLAlchemyError:
        raise DatabaseSetupError("数据库连接失败，请检查 PostgreSQL、专用账号与密码。", "connection_failed") from None


@contextmanager
def business_session(engine: Engine, profile: Profile):
    with Session(engine, expire_on_commit=False) as session:
        @event.listens_for(session, "after_begin")
        def protect_transaction(_session, transaction, connection):
            if not transaction.nested:
                verify_business_database(connection, profile)

        yield session


def get_db(request: Request):
    engine = request.app.state.engine
    if engine is None:
        raise HTTPException(status_code=503, detail="数据库尚未配置，请运行 ConfigureDb 和 Migrate。")
    with business_session(engine, request.app.state.profile) as session:
        yield session


DbSession = Annotated[Session, Depends(get_db)]

from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, HTTPException, Request
from sqlalchemy import URL, Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]
Profile = Literal["dev", "test"]


class DatabaseSetupError(Exception):
    def __init__(self, message: str, code: str = "unconfigured") -> None:
        super().__init__(message)
        self.code = code


def password_path(profile: Profile) -> Path:
    return ROOT / f"database.{profile}.local"


def database_engine(profile: Profile, password: str | None = None) -> Engine:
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
    database, role, version = connection.execute(text(
        "SELECT current_database(), current_user, current_setting('server_version_num')"
    )).one()
    expected = f"envmonitor_{profile}"
    if database != expected or role != expected or not 170000 <= int(version) < 180000:
        raise DatabaseSetupError("数据库、账户或 PostgreSQL 版本不符合 EnvMonitor 配置。", "wrong_target")


def verify_migration(connection) -> None:
    from .migrate import migration_heads

    missing = "数据库尚未初始化，请运行 Migrate。"
    try:
        versions = set(connection.scalars(text("SELECT version_num FROM alembic_version")))
    except SQLAlchemyError as exc:
        if getattr(getattr(exc, "orig", None), "sqlstate", None) == "42P01":
            raise DatabaseSetupError(missing, "uninitialized") from None
        raise
    if not versions:
        raise DatabaseSetupError(missing, "uninitialized")
    if versions != migration_heads():
        raise DatabaseSetupError("数据库迁移版本不匹配，请核对应用版本和迁移记录。", "version_mismatch")
    tables_exist = connection.scalar(text("""
        SELECT to_regclass('app_users') IS NOT NULL
           AND to_regclass('login_sessions') IS NOT NULL
           AND to_regclass('projects') IS NOT NULL
           AND to_regclass('project_changes') IS NOT NULL
    """))
    if not tables_exist:
        raise DatabaseSetupError("数据库结构不完整，请检查迁移记录。", "uninitialized")


def check_database(engine: Engine, profile: Profile, *, require_migration: bool = False) -> None:
    try:
        with engine.connect() as connection:
            verify_target(connection, profile)
            if require_migration:
                verify_migration(connection)
    except SQLAlchemyError:
        raise DatabaseSetupError("数据库连接失败，请检查 PostgreSQL、专用账号与密码。", "connection_failed") from None


def get_db(request: Request):
    engine = request.app.state.engine
    if engine is None:
        raise HTTPException(status_code=503, detail="数据库尚未配置，请运行 ConfigureDb 和 Migrate。")
    with Session(engine) as session:
        yield session


DbSession = Annotated[Session, Depends(get_db)]

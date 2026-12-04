from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, HTTPException, Request
from sqlalchemy import URL, Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]
Profile = Literal["dev", "test"]


class DatabaseSetupError(Exception):
    pass


def password_path(profile: Profile) -> Path:
    return ROOT / f"database.{profile}.local"


def database_engine(profile: Profile, password: str | None = None) -> Engine:
    name = f"envmonitor_{profile}"
    if password is None:
        try:
            password = password_path(profile).read_text(encoding="utf-8").rstrip("\r\n")
        except OSError:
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
        raise DatabaseSetupError("数据库、账户或 PostgreSQL 版本不符合 EnvMonitor 配置。")


def check_database(engine: Engine, profile: Profile, *, require_migration: bool = False) -> None:
    try:
        with engine.connect() as connection:
            verify_target(connection, profile)
            if require_migration and not connection.execute(
                text("SELECT to_regclass('app_users') IS NOT NULL")
            ).scalar_one():
                raise DatabaseSetupError("数据库尚未迁移，请运行 Migrate。")
    except SQLAlchemyError:
        raise DatabaseSetupError("数据库连接失败，请检查 PostgreSQL、专用账号与密码。") from None


def get_db(request: Request):
    engine = request.app.state.engine
    if engine is None:
        raise HTTPException(status_code=503, detail="数据库尚未配置，请运行 ConfigureDb 和 Migrate。")
    with Session(engine) as session:
        yield session


DbSession = Annotated[Session, Depends(get_db)]

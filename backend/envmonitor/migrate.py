from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text

from .db import ROOT, Profile, verify_target


def migrate(engine: Engine, profile: Profile) -> None:
    config = Config()
    config.set_main_option("script_location", str(ROOT / "backend" / "migrations").replace("%", "%%"))
    with engine.begin() as connection:
        verify_target(connection, profile)
        connection.execute(text("SELECT pg_advisory_xact_lock(177421002)"))
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

import hashlib
import os
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from alembic.script import ScriptDirectory
from sqlalchemy import text

from .db import MIGRATION_LOCK, ROOT, Profile, verify_target
from .migrate import migration_config


@dataclass(frozen=True)
class Backup:
    path: Path
    size: int
    sha256: str
    created: datetime


def backup_directory(profile: Profile) -> Path:
    local = os.environ.get('LOCALAPPDATA')
    if not local:
        raise RuntimeError('无法识别 Windows 本地备份目录。')
    directory = Path(local) / 'EnvMonitor' / 'Backups'
    return directory if profile == 'dev' else directory / 'Test'


def backup_tool(tool: str, flags: list[str], env: dict[str, str]) -> None:
    try:
        command = dict(env=env, creationflags=subprocess.CREATE_NO_WINDOW, check=True, timeout=10)
        version = subprocess.run([tool, '--version'], capture_output=True, **command)
        if not version.stdout.split(b') ', 1)[-1].startswith(b'17.'):
            raise RuntimeError(f'备份需要 PostgreSQL 17 的 {tool}。')
        command['timeout'] = 120
        subprocess.run([tool, *flags], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **command)
    except FileNotFoundError:
        raise RuntimeError(f'找不到 PostgreSQL 17 的 {tool}，请检查 PATH。') from None
    except subprocess.SubprocessError:
        raise RuntimeError(f'{tool} 未能完成，请检查数据库连接、磁盘空间和文件权限。') from None


@contextmanager
def backup_snapshot(engine, profile):
    with engine.connect() as connection:
        verify_target(connection, profile)
        locked = connection.scalar(text('SELECT pg_try_advisory_lock_shared(:key)'), {'key': MIGRATION_LOCK})
        if not locked:
            raise RuntimeError('数据库正在迁移，请在维护结束后重试备份。')
        try:
            connection.commit()
            connection.execution_options(isolation_level='REPEATABLE READ')
            with connection.begin():
                connection.execute(text('SET TRANSACTION READ ONLY'))
                connection.execute(text("SET LOCAL statement_timeout = '10s'"))
                yield connection
        finally:
            try:
                connection.execute(text('SELECT pg_advisory_unlock_shared(:key)'), {'key': MIGRATION_LOCK})
            except Exception:
                connection.invalidate()
                raise


def backup_database(engine, profile: Profile, directory: Path, *, test_schema: str | None = None) -> Backup:
    directory = directory.resolve()
    if directory.is_relative_to(ROOT) or (test_schema and profile != 'test'):
        raise RuntimeError('备份须保存到 Git 工作区外，且使用对应专用数据库。')
    directory.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().astimezone()
    nonce = uuid4().hex[:12]
    temporary = directory / f'.envmonitor_{profile}_{nonce}.partial'
    checksum = None
    published = False
    temporary_created = False
    try:
        with backup_snapshot(engine, profile) as connection:
            if connection.scalar(text("SELECT to_regclass('alembic_version')")) is None:
                raise RuntimeError('数据库尚未初始化，无法确认备份版本。')
            versions = sorted(connection.scalars(text('SELECT version_num FROM alembic_version')))
            scripts = ScriptDirectory.from_config(migration_config())
            known = {step.revision for step in scripts.walk_revisions()}
            if len(versions) != 1 or versions[0] not in known:
                raise RuntimeError('无法确认数据库迁移版本，请核对当前数据库后重试。')
            schema_flags = []
            if test_schema:
                if connection.scalar(text('SELECT current_schema()')) != test_schema:
                    raise RuntimeError('备份验证的隔离 schema 不匹配。')
                schema_flags = ['--schema', test_schema]
            snapshot = connection.scalar(text('SELECT pg_export_snapshot()'))
            name = f'envmonitor_{profile}_{versions[0]}_{timestamp:%Y%m%dT%H%M%S%f%z}_{nonce}.dump'
            archive = directory / name
            target = f'envmonitor_{profile}'
            env = {key: value for key, value in os.environ.items() if not key.upper().startswith('PG')}
            env['PGPASSWORD'] = engine.url.password
            with temporary.open('xb'):
                temporary_created = True
            backup_tool('pg_dump', ['--host', '127.0.0.1', '--port', '5432', '--username', target,
                                    '--no-password', '--format=custom', '--snapshot', snapshot,
                                    '--lock-wait-timeout=5s', *schema_flags, '--file', str(temporary), target], env)

        # pg_restore --list checks the directory, while --file reads all compressed data blocks.
        env.pop('PGPASSWORD')
        backup_tool('pg_restore', ['--list', str(temporary)], env)
        backup_tool('pg_restore', ['--exit-on-error', '--file', os.devnull, str(temporary)], env)
        with temporary.open('rb') as contents:
            digest = hashlib.file_digest(contents, 'sha256').hexdigest()
        size = temporary.stat().st_size
        checksum_path = archive.with_suffix('.dump.sha256')
        with checksum_path.open('x', encoding='ascii', newline='\n') as manifest:
            checksum = checksum_path
            manifest.write(f'{digest}  {name}\n')
        temporary.rename(archive)  # Windows rename refuses an existing target.
        published = True
        return Backup(archive, size, digest, timestamp)
    finally:
        if temporary_created:
            temporary.unlink(missing_ok=True)
        if checksum and not published:
            checksum.unlink(missing_ok=True)

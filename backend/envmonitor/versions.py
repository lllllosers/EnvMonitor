import hashlib
import json
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath

from alembic.script import ScriptDirectory
from alembic.util.exc import CommandError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from .db import MIGRATION_LOCK, ROOT, DatabaseSetupError, verify_migration, verify_target
from .migrate import migration_config, migration_heads

STAGE = 'M1-E'


@dataclass(frozen=True)
class Source:
    commit: str | None = None
    dirty: bool | None = None
    backend: str | None = None
    frontend: str | None = None


def git(*args: str) -> bytes:
    return subprocess.check_output(['git', '-C', str(ROOT), *args], stderr=subprocess.DEVNULL, timeout=5,
                                   creationflags=subprocess.CREATE_NO_WINDOW)


def source_digest(scope: str) -> str:
    # Keep this byte format in sync with frontend/vite.config.ts.
    paths = set(git('ls-files', '-z', '--cached', '--others', '--exclude-standard', '--', scope).split(b'\0'))
    h = hashlib.sha256()
    for name in sorted(paths - {b''}):
        file = ROOT / name.decode('utf-8')
        content = hashlib.sha256(file.read_bytes()).digest() if file.is_file() else b'missing'
        h.update(name + b'\0' + content + b'\0')
    return h.hexdigest()


def source_version() -> Source:
    try:
        commit = git('rev-parse', 'HEAD').decode('ascii').strip()
        dirty = bool(git('status', '--porcelain', '--untracked-files=normal'))
        backend = source_digest('backend')
        frontend = source_digest('frontend')
        return Source(commit, dirty, backend, frontend)
    except (OSError, ValueError, subprocess.SubprocessError):
        return Source()


def load_build(build: Path) -> tuple[dict | None, dict[str, bytes]]:
    try:
        data = json.loads((build / 'envmonitor-build.json').read_text(encoding='utf-8'))
        if not data['frontend'] or 'index.html' not in data['files']:
            return None, {}
        actual = {path.relative_to(build).as_posix() for path in build.rglob('*') if path.is_file()}
        if actual != {'envmonitor-build.json', *data['files']}:
            return None, {}
        files = {}
        for name, digest in data['files'].items():
            path = PurePosixPath(name)
            if path.is_absolute() or '..' in path.parts or '\\' in name:
                return None, {}
            content = (build / name).read_bytes()
            if hashlib.sha256(content).hexdigest() != digest:
                return None, {}
            files[name] = content
        return {key: data[key] for key in ('commit', 'dirty', 'frontend', 'built_at')}, files
    except (KeyError, OSError, ValueError, TypeError, AttributeError):
        return None, {}


def database_version(engine, profile, required: list[str]) -> dict:
    report = {'current': [], 'required': required, 'state': 'unconfigured'}
    if engine is None:
        return report
    try:
        with engine.connect() as connection:
            connection.execute(text("SET LOCAL lock_timeout = '3s'"))
            connection.execute(text("SET LOCAL statement_timeout = '5s'"))
            verify_target(connection, profile)
            connection.execute(text('SELECT pg_advisory_xact_lock_shared(:key)'), {'key': MIGRATION_LOCK})
            if connection.scalar(text("SELECT to_regclass('alembic_version')")) is not None:
                report['current'] = sorted(connection.scalars(text('SELECT version_num FROM alembic_version')))
            if report['current'] != required:
                report['state'] = 'uninitialized' if not report['current'] else 'version_mismatch'
            else:
                verify_migration(connection)
                report['state'] = 'ok'
    except DatabaseSetupError as exc:
        report['state'] = exc.code
    except SQLAlchemyError:
        report['state'] = 'connection_failed'
    return report


class Versions:
    def __init__(self, loaded: Source, build: Path):
        self.loaded = loaded
        self.build = build
        self.served, self.files = load_build(build)
        self.required = sorted(migration_heads())

    def report(self, engine, profile) -> dict:
        local = source_version()
        database = database_version(engine, profile, self.required)
        # Alembic revisions are checked by ancestry, since a different unknown revision may be newer.
        try:
            scripts = ScriptDirectory.from_config(migration_config())
            targets = scripts.get_heads()
            ancestors = {step.revision for step in scripts.walk_revisions()} - set(targets)
        except (OSError, RuntimeError, CommandError):
            targets, ancestors = [], set()
        current = database['current']
        database['local_required'] = sorted(targets)
        states = []
        front = self.served
        if not self.loaded.backend or not local.backend or not front or not targets:
            states.append('unknown')
        if self.loaded.backend and local.backend and self.loaded.backend != local.backend:
            states.append('source_update')
        if local.frontend and (not front or front['frontend'] != local.frontend):
            staged, _ = load_build(self.build)
            states.append('restart_web' if staged and staged['frontend'] == local.frontend else 'rebuild_frontend')
        if (current and all(item in ancestors for item in current)) or database['state'] == 'uninitialized':
            states.append('migrate_database')
        if database['state'] in ('version_mismatch', 'invalid_structure'):
            states.append('database_incompatible')
        elif database['state'] not in ('ok', 'uninitialized'):
            states.append('database_unavailable')
        return {'stage': STAGE, 'backend': asdict(self.loaded), 'frontend': front,
                'workspace': asdict(local), 'database': database, 'states': states or ['consistent']}

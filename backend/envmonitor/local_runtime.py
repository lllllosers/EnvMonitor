from contextlib import contextmanager
from datetime import datetime

import msvcrt

from .db import ROOT

RUN_DIR = ROOT / "runtime"
LOG_FILE = RUN_DIR / "envmonitor.log"
PREVIOUS_LOG = RUN_DIR / "envmonitor.log.1"
MAX_LOG_BYTES = 256 * 1024


class InstanceBusy(RuntimeError):
    pass


@contextmanager
def instance_lock(name: str, *, wait: bool = False):
    RUN_DIR.mkdir(exist_ok=True)
    with (RUN_DIR / f"{name}.lock").open("a+b", buffering=0) as handle:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
        except OSError:
            raise InstanceBusy(f"{name} 正在使用。") from None
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def record_event(message: str) -> None:
    # Callers supply controlled event messages, never request bodies or tracebacks.
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {message}\n".encode("utf-8")
    try:
        with instance_lock("log", wait=True):
            if LOG_FILE.exists() and LOG_FILE.stat().st_size + len(line) > MAX_LOG_BYTES:
                LOG_FILE.replace(PREVIOUS_LOG)
            with LOG_FILE.open("ab") as handle:
                handle.write(line)
    except (OSError, InstanceBusy):
        # An unavailable log must not prevent shutdown or mask an application error.
        pass


def recent_log(limit: int = 150) -> str:
    with instance_lock("log", wait=True):
        lines = []
        for path in (PREVIOUS_LOG, LOG_FILE):
            if path.exists():
                lines.extend(path.read_text(encoding="utf-8", errors="replace").splitlines())
    return "\n".join(lines[-limit:])

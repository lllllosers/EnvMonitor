import logging
import re
import socket
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import uvicorn
from sqlalchemy import create_engine

from .db import Profile, database_engine
from .local_runtime import RUN_DIR, InstanceBusy, instance_lock, record_event
from .main import WEB_BUILD, create_app
from .network import LOOPBACK, LanInterface, discover_interfaces
from .versions import Source


class RuntimeFailure(RuntimeError):
    pass


@dataclass(frozen=True)
class Validation:
    build: Path
    schema: str

    @classmethod
    def from_options(cls, profile, port, build, schema):
        if build is None and schema is None:
            return None
        if (profile != 'test' or port == 8088 or build is None
                or not re.fullmatch(r'm1e_[0-9a-f]{32}', schema or '')):
            raise RuntimeFailure('隔离验证使用 Test、专用 schema 和临时端口。')
        directory = Path(build).resolve()
        if not directory.is_relative_to(RUN_DIR.resolve()) or directory == RUN_DIR.resolve():
            raise RuntimeFailure('隔离前端构建目录必须位于 runtime 的子目录。')
        return cls(directory, schema)

    def engine(self):
        base = database_engine('test')
        try:
            return create_engine(base.url, pool_pre_ping=True, hide_parameters=True,
                                 connect_args={'options': f'-csearch_path={self.schema}', 'connect_timeout': 3})
        finally:
            base.dispose()


def address(port: int, host: str = LOOPBACK) -> str:
    return f"http://{host}:{port}"


@contextmanager
def listen_socket(port: int, host: str = LOOPBACK):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            listener.bind((host, port))
        except OSError:
            raise RuntimeFailure(f"无法监听 {host}:{port}，请检查端口占用和接口连接。") from None
        yield listener


def make_server(profile: Profile, *, loaded: Source | None = None, lan: LanInterface | None = None,
                validation: Validation | None = None) -> uvicorn.Server:
    # Lifecycle events and classified application errors use the local log.
    # Suppress raw server tracebacks and HTTP access logs.
    server_logger = logging.getLogger("uvicorn")
    server_logger.propagate = False
    if not server_logger.handlers:
        server_logger.addHandler(logging.NullHandler())
    app = create_app(validation.build if validation else WEB_BUILD, profile=profile, loaded=loaded, lan=lan,
                     engine=validation.engine() if validation else None, dispose_engine=bool(validation))
    return uvicorn.Server(uvicorn.Config(app, access_log=False, log_config=None, timeout_graceful_shutdown=5,
                                         proxy_headers=False))


def run_server(server: uvicorn.Server, profile: Profile, port: int, *, lan: LanInterface | None = None,
               validation: Validation | None = None) -> None:
    try:
        with instance_lock('web-validation' if validation else 'web'), listen_socket(port) as listener:
            try:
                if lan:
                    if lan not in discover_interfaces():
                        raise RuntimeFailure('所选局域网地址已失效，请检查网络或重新选择接口。')
                    with listen_socket(port, lan.host) as lan_listener:
                        record_event(f'Web 服务启动 [{profile}] {address(port)} 与 {address(port, lan.host)}')
                        server.run(sockets=[listener, lan_listener])
                else:
                    record_event(f'Web 服务启动 [{profile}] {address(port)}')
                    server.run(sockets=[listener])
                if not server.started and not server.should_exit:
                    raise RuntimeFailure("Web 服务启动失败，请检查运行环境。")
            finally:
                record_event(f"Web 服务已退出 [{profile}] 端口 {port}")
    except InstanceBusy:
        message = "此工作区已有 EnvMonitor Web 服务，请先在原启动入口停止服务。"
        record_event(message)
        raise RuntimeFailure(message) from None
    except RuntimeFailure as exc:
        record_event(str(exc))
        raise


def check_build(validation: Validation | None = None) -> None:
    if not ((validation.build if validation else WEB_BUILD) / "index.html").is_file():
        message = "缺少前端构建，请先运行 Build。"
        record_event(message)
        raise RuntimeFailure(message)

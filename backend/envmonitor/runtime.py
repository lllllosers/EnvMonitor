import logging
import socket
from contextlib import contextmanager

import uvicorn

from .db import Profile
from .local_runtime import InstanceBusy, instance_lock, record_event
from .main import WEB_BUILD, create_app

HOST = "127.0.0.1"


class RuntimeFailure(RuntimeError):
    pass


def address(port: int) -> str:
    return f"http://{HOST}:{port}"


@contextmanager
def listen_socket(port: int):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            listener.bind((HOST, port))
        except OSError:
            raise RuntimeFailure(f"本机端口 {port} 已被占用，请关闭占用者或另选端口。") from None
        yield listener


def make_server(profile: Profile) -> uvicorn.Server:
    # Lifecycle events and classified application errors use the local log.
    # Suppress raw server tracebacks and HTTP access logs.
    server_logger = logging.getLogger("uvicorn")
    server_logger.propagate = False
    if not server_logger.handlers:
        server_logger.addHandler(logging.NullHandler())
    app = create_app(profile=profile)
    return uvicorn.Server(uvicorn.Config(app, access_log=False, log_config=None, timeout_graceful_shutdown=5))


def run_server(server: uvicorn.Server, profile: Profile, port: int) -> None:
    try:
        with listen_socket(port) as listener, instance_lock("web"):
            record_event(f"Web 服务启动 [{profile}] {address(port)}")
            try:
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


def check_build() -> None:
    if not (WEB_BUILD / "index.html").is_file():
        message = "缺少前端构建，请先运行 Build。"
        record_event(message)
        raise RuntimeFailure(message)

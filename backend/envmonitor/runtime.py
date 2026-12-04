import socket
from contextlib import contextmanager

import uvicorn

from .db import Profile
from .main import WEB_BUILD, create_app

HOST = "127.0.0.1"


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
            raise RuntimeError(f"本机端口 {port} 不可用，请检查端口占用。") from None
        yield listener


def make_server(profile: Profile) -> uvicorn.Server:
    app = create_app(profile=profile)
    return uvicorn.Server(uvicorn.Config(app, access_log=False, timeout_graceful_shutdown=5))


def check_build() -> None:
    if not (WEB_BUILD / "index.html").is_file():
        raise RuntimeError("缺少前端构建，请先运行 Build。")

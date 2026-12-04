import argparse
import sys
from getpass import GetPassWarning, getpass
from pathlib import Path
from tempfile import NamedTemporaryFile
from warnings import catch_warnings, simplefilter

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session


def hidden_input(prompt: str) -> str:
    # Never fall back to visible input when no interactive terminal is available.
    with catch_warnings():
        simplefilter("error", GetPassWarning)
        return getpass(prompt)


def configure(profile):
    from .db import check_database, database_engine, password_path

    password = hidden_input(f"PostgreSQL 账户 envmonitor_{profile} 的密码：")
    engine = database_engine(profile, password)
    try:
        check_database(engine, profile)
    finally:
        engine.dispose()
    target = password_path(profile)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent,
                                suffix=".local", delete=False) as local:
            temporary = Path(local.name)
            local.write(password)
        temporary.replace(target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    print(f"专用数据库连接已验证，密码已保存到本机忽略文件 {target.name}。")


def add_admin(engine, profile):
    from .auth import initialize_admin
    from .db import check_database

    check_database(engine, profile, require_migration=True)
    username = input("管理员用户名：").strip()
    if not 1 <= len(username) <= 80:
        raise ValueError("用户名长度须为 1 到 80 个字符。")
    password = hidden_input("管理员密码（至少 12 个字符）：")
    if not 12 <= len(password) <= 256:
        raise ValueError("密码长度须为 12 到 256 个字符。")
    if password != hidden_input("再次输入密码："):
        raise ValueError("两次输入的密码不一致。")
    with Session(engine) as db:
        initialize_admin(db, username, password)
    print(f"envmonitor_{profile} 的管理员已创建。")


def main() -> int:
    from .db import DatabaseSetupError, database_engine

    parser = argparse.ArgumentParser(description="EnvMonitor 本机运行管理")
    parser.add_argument("action", choices=["configure", "migrate", "init-admin", "serve", "console"])
    parser.add_argument("--profile", choices=["dev", "test"], default="dev")
    parser.add_argument("--port", type=int, default=8088)
    parser.add_argument("--require-build", action="store_true")
    args = parser.parse_args()
    try:
        if args.action == "configure":
            configure(args.profile)
        elif args.action == "serve":
            from .runtime import address, check_build, listen_socket, make_server

            if args.require_build:
                check_build()
            with listen_socket(args.port) as listener:
                print(f"EnvMonitor API 已绑定 {address(args.port)}，按 Ctrl+C 停止。", flush=True)
                make_server(args.profile).run(sockets=[listener])
        elif args.action == "console":
            from .console import launch

            launch(args.profile, args.port)
        else:
            engine = database_engine(args.profile)
            try:
                if args.action == "migrate":
                    from .migrate import migrate

                    migrate(engine, args.profile)
                    print(f"envmonitor_{args.profile} 已迁移到最新版本。")
                else:
                    add_admin(engine, args.profile)
            finally:
                engine.dispose()
    except (DatabaseSetupError, RuntimeError, ValueError, GetPassWarning) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except SQLAlchemyError:
        print("数据库操作失败，请核查连接及迁移状态。", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        if args.action in ("serve", "console"):
            return 0
        print("已取消操作。", file=sys.stderr)
        return 1
    except EOFError:
        print("已取消操作。", file=sys.stderr)
        return 1
    except OSError:
        print("无法访问本机配置或运行资源，请检查文件权限。", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

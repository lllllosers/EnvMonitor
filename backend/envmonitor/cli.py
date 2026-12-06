import argparse
import sys
from getpass import GetPassWarning, getpass
from pathlib import Path
from tempfile import NamedTemporaryFile
from warnings import catch_warnings, simplefilter

from sqlalchemy.exc import SQLAlchemyError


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


def update_admin(engine, profile, *, reset: bool):
    from .auth import MIN_PASSWORD_LENGTH, initialize_admin, reset_admin_password, validate_new_password
    from .db import business_session, check_database

    check_database(engine, profile, require_migration=True)
    username = input("管理员用户名：").strip()
    if not 1 <= len(username) <= 80:
        raise ValueError("用户名长度须为 1 到 80 个字符。")
    password = hidden_input(f"新密码（至少 {MIN_PASSWORD_LENGTH} 个字符）：")
    validate_new_password(password)
    if password != hidden_input("再次输入新密码："):
        raise ValueError("两次输入的密码不一致。")
    with business_session(engine, profile) as db:
        operation = reset_admin_password if reset else initialize_admin
        operation(db, username, password)
    if reset:
        print(f"envmonitor_{profile} 的管理员密码已重置，原有会话已失效。")
    else:
        print(f"envmonitor_{profile} 的管理员已创建。")


def main() -> int:
    from .db import DatabaseSetupError, database_engine

    parser = argparse.ArgumentParser(description="EnvMonitor 本机运行管理")
    parser.add_argument("action", choices=["configure", "migrate", "init-admin", "reset-password", "serve", "console"])
    parser.add_argument("--profile", choices=["dev", "test"], default="dev")
    parser.add_argument("--port", type=int, default=8088)
    parser.add_argument("--require-build", action="store_true")
    parser.add_argument('--validation-build', type=Path)
    parser.add_argument('--validation-schema')
    args = parser.parse_args()
    try:
        validation = None
        if args.validation_build is not None or args.validation_schema is not None:
            from .runtime import Validation

            if args.action not in ('serve', 'console'):
                raise ValueError('隔离验证选项仅适用于 Console 和 Serve。')
            validation = Validation.from_options(args.profile, args.port, args.validation_build, args.validation_schema)
        if args.action == "configure":
            configure(args.profile)
        elif args.action == "serve":
            from .runtime import address, check_build, make_server, run_server

            if args.require_build or validation:
                check_build(validation)
            print(f"EnvMonitor 请求启动 {address(args.port)}，按 Ctrl+C 停止。", flush=True)
            run_server(make_server(args.profile, validation=validation), args.profile, args.port, validation=validation)
        elif args.action == "console":
            from .console import launch

            launch(args.profile, args.port, validation=validation)
        else:
            engine = database_engine(args.profile)
            try:
                if args.action == "migrate":
                    from .migrate import migrate

                    migrate(engine, args.profile)
                    print(f"envmonitor_{args.profile} 已迁移到最新版本。")
                else:
                    update_admin(engine, args.profile, reset=args.action == "reset-password")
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

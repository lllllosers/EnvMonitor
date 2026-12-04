import secrets
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from envmonitor.auth import hasher, initialize_admin, token_hash
from envmonitor.cli import update_admin
from envmonitor.db import DatabaseSetupError, check_database, database_engine
from envmonitor.main import create_app
from envmonitor.migrate import migrate
from envmonitor.models import LoginSession, ProjectChange, Role, User, now

BASE_URL = "http://127.0.0.1"
ORIGIN = {"Origin": BASE_URL}
COOKIE = "envmonitor_test_session"


@pytest.fixture
def isolated_engine(request):
    if not request.config.getoption("--integration"):
        pytest.skip("需要显式启用 --integration")
    try:
        base = database_engine("test")
        check_database(base, "test")
    except DatabaseSetupError as exc:
        pytest.fail(str(exc), pytrace=False)

    schema = f"pytest_{uuid4().hex}"
    with base.begin() as connection:
        connection.execute(CreateSchema(schema))
    engine = create_engine(
        base.url, hide_parameters=True,
        connect_args={"options": f"-csearch_path={schema}", "connect_timeout": 3},
    )
    try:
        yield engine
    finally:
        engine.dispose()
        with base.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        base.dispose()


def test_migration_rolls_back_and_can_be_retried(isolated_engine):
    with isolated_engine.begin() as connection:
        connection.execute(text("CREATE TABLE projects (placeholder integer)"))

    with pytest.raises(ProgrammingError):
        migrate(isolated_engine, "test")
    with isolated_engine.begin() as connection:
        assert connection.scalar(text("SELECT to_regclass('app_users')")) is None
        assert connection.scalar(text("SELECT to_regclass('alembic_version')")) is None
        connection.execute(text("DROP TABLE projects"))

    migrate(isolated_engine, "test")
    migrate(isolated_engine, "test")
    with isolated_engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "20261204_01"
        assert connection.scalar(text("SELECT count(*) FROM projects")) == 0
    with pytest.raises(DatabaseSetupError):
        migrate(isolated_engine, "dev")


def test_authentication_and_project_transactions(isolated_engine, tmp_path):
    migrate(isolated_engine, "test")
    password = secrets.token_urlsafe(20)
    with Session(isolated_engine) as db:
        initialize_admin(db, "test_admin", password)
        with pytest.raises(ValueError, match="已存在"):
            initialize_admin(db, "another_admin", secrets.token_urlsafe(20))
        db.rollback()
        user = db.scalar(select(User).where(User.username == "test_admin"))
        assert user.password_hash.startswith("$argon2id$")
        assert hasher.verify(user.password_hash, password)
        user_id = user.id
        db.add(User(username="test_lab", password_hash=hasher.hash(password), role=Role.LAB))
        db.commit()

    def browser():
        return TestClient(
            create_app(tmp_path, profile="test", engine=isolated_engine), base_url=BASE_URL
        )

    def login(client, username="test_admin", secret=password):
        return client.post("/api/v1/auth/login", headers=ORIGIN,
                           json={"username": username, "password": secret})

    client = browser()
    assert client.get("/api/v1/projects").status_code == 401
    assert login(client, secret=secrets.token_urlsafe(20)).status_code == 401
    logged_in = login(client)
    assert logged_in.json() == {"username": "test_admin", "role": "admin"}
    assert "HttpOnly" in logged_in.headers["set-cookie"]
    assert "SameSite=strict" in logged_in.headers["set-cookie"]
    session_id = client.cookies[COOKIE]
    with Session(isolated_engine) as db:
        assert db.get(LoginSession, token_hash(session_id)).user_id == user_id
        assert db.get(LoginSession, session_id) is None
    assert client.get("/api/v1/auth/me").status_code == 200
    assert client.get("/api/v1/projects/overview").json() == {"active_count": 0, "recent": []}
    assert client.get("/api/v1/health/database").status_code == 200

    base = "/api/v1/projects"
    assert client.post(base, headers={"Origin": "https://other.example"}, json={"name": "虚拟"}).status_code == 403
    assert client.post(base, headers=ORIGIN, json={"name": " \t "}).status_code == 422
    response = client.post(base, headers=ORIGIN, json={"name": " 虚拟%河道 "})
    assert response.status_code == 201
    project = response.json()
    assert project["name"] == "虚拟%河道"
    assert project["created_by"] == str(user_id)
    assert project["status"] == "进行中"
    assert client.post(base, headers=ORIGIN, json={"name": project["name"]}).status_code == 201
    assert client.post(base, headers=ORIGIN, json={"name": "虚拟湖区"}).status_code == 201
    assert len(client.get(base, params={"search": "%"}).json()) == 2
    assert len(client.get(base, params={"status": "进行中"}).json()) == 3
    assert client.get(base + "/overview").json()["active_count"] == 3

    detail = f"{base}/{project['id']}"
    payload = {"name": "虚拟河道复核", "description": "项目说明"}
    # A failed audit insert must also roll back the associated project edit.
    with isolated_engine.begin() as connection:
        connection.execute(text(
            "ALTER TABLE project_changes ADD CONSTRAINT ck_pytest_block_edit CHECK (action <> 'edit')"
        ))
    assert client.put(detail, headers=ORIGIN, json=payload).status_code == 503
    assert client.get(detail).json()["name"] == project["name"]
    with isolated_engine.begin() as connection:
        connection.execute(text("ALTER TABLE project_changes DROP CONSTRAINT ck_pytest_block_edit"))

    edited = client.put(detail, headers=ORIGIN, json=payload)
    assert edited.json()["description"] == "项目说明"
    for status in ("分析中", "已完成", "进行中", "已归档"):
        changed = client.patch(detail + "/status", headers=ORIGIN, json={"status": status})
        assert changed.json()["status"] == status
    assert client.patch(detail + "/status", headers=ORIGIN, json={"status": "虚构状态"}).status_code == 422
    with pytest.raises(IntegrityError), isolated_engine.begin() as connection:
        connection.execute(text("UPDATE projects SET status = 'invalid'"))
    with pytest.raises(IntegrityError), isolated_engine.begin() as connection:
        connection.execute(text("UPDATE projects SET name = chr(9)"))
    with Session(isolated_engine) as db:
        changes = db.scalars(select(ProjectChange).where(ProjectChange.project_id == UUID(project["id"]))
                             .order_by(ProjectChange.changed_at)).all()
        assert [entry.action for entry in changes] == ["create", "edit"] + ["status"] * 4
        assert all(entry.actor_id == user_id for entry in changes)
        assert changes[-1].changes["status"] == {"from": "进行中", "to": "已归档"}

    # A new app restores both the persisted project and the cookie-backed session.
    restarted = browser()
    restarted.cookies.set(COOKIE, session_id)
    assert restarted.get(detail).json()["status"] == "已归档"
    assert restarted.post("/api/v1/auth/logout", headers=ORIGIN).status_code == 204
    assert client.get(detail).status_code == 401

    assert login(client, username="test_lab").json()["role"] == "lab"
    assert client.get(detail).status_code == 200
    with Session(isolated_engine) as db:
        db.get(LoginSession, token_hash(client.cookies[COOKIE])).expires_at = now() - timedelta(seconds=1)
        db.commit()
    assert client.get(detail).status_code == 401


def test_password_change_and_local_reset_keep_identity_and_revoke_sessions(isolated_engine, tmp_path, monkeypatch):
    migrate(isolated_engine, "test")
    username = "password_admin"
    old = secrets.token_urlsafe(15)
    initial = secrets.token_hex(4)
    changed = secrets.token_hex(4)
    reset = secrets.token_hex(4)
    with Session(isolated_engine) as db:
        with pytest.raises(ValueError, match="8 到 256"):
            initialize_admin(db, username, initial[:7])
        initialize_admin(db, username, initial)
        user = db.scalar(select(User).where(User.username == username))
        assert hasher.verify(user.password_hash, initial)
        admin_id = user.id
        user.password_hash = hasher.hash(old)  # An older account exercises the existing verifier.
        db.add(User(username="other_lab", password_hash=hasher.hash(old), role=Role.LAB))
        db.commit()

    app = create_app(tmp_path, profile="test", engine=isolated_engine)
    first, second, other, anonymous = (TestClient(app, base_url=BASE_URL) for _ in range(4))

    def login(client, password, name=username):
        return client.post("/api/v1/auth/login", headers=ORIGIN, json={"username": name, "password": password})

    assert login(first, old).status_code == 200
    assert login(second, old).status_code == 200
    assert login(other, old, "other_lab").status_code == 200
    created = first.post("/api/v1/projects", headers=ORIGIN, json={"name": "改密核验虚拟项目"}).json()
    project_path = f"/api/v1/projects/{created['id']}"
    before = first.get(project_path).json()
    path = "/api/v1/auth/password"
    payload = {"current_password": old, "new_password": changed, "confirm_password": changed}
    assert anonymous.post(path, headers=ORIGIN, json=payload).status_code == 401
    assert first.post(path, json=payload).status_code == 403
    assert first.post(path, headers=ORIGIN, json={**payload, "current_password": initial}).status_code == 400
    assert first.post(path, headers=ORIGIN, json={**payload, "new_password": changed[:7]}).status_code == 422
    assert first.post(path, headers=ORIGIN, json={**payload, "confirm_password": initial}).status_code == 422
    assert second.get("/api/v1/auth/me").status_code == 200
    assert first.post(path, headers=ORIGIN, json=payload).status_code == 204
    for browser in (first, second):
        assert browser.get("/api/v1/auth/me").status_code == 401
        assert login(browser, old).status_code == 401
        assert login(browser, changed).status_code == 200

    def run_reset(target, password, confirm):
        inputs = iter([password, confirm])
        monkeypatch.setattr("builtins.input", lambda _: target)
        monkeypatch.setattr("envmonitor.cli.hidden_input", lambda _: next(inputs))
        update_admin(isolated_engine, "test", reset=True)

    with pytest.raises(ValueError, match="8 到 256"):
        run_reset(username, reset[:7], reset[:7])
    with pytest.raises(ValueError, match="不一致"):
        run_reset(username, reset, initial)
    with pytest.raises(ValueError, match="未找到"):
        run_reset("other_lab", reset, reset)
    run_reset(username, reset, reset)
    for browser in (first, second):
        assert browser.get("/api/v1/auth/me").status_code == 401
    assert other.get("/api/v1/auth/me").status_code == 200
    assert login(first, changed).status_code == 401
    assert login(first, reset).status_code == 200
    assert first.get(project_path).json() == before
    with Session(isolated_engine) as db:
        admin = db.get(User, admin_id)
        assert admin.username == username and admin.role == Role.ADMIN
        assert admin.password_hash.startswith("$argon2id$") and hasher.verify(admin.password_hash, reset)
        audit = db.scalar(select(ProjectChange).where(ProjectChange.project_id == UUID(created["id"])))
        assert audit.actor_id == admin_id and audit.action == "create"


def test_database_health_distinguishes_migration_states(isolated_engine, tmp_path):
    client = TestClient(create_app(tmp_path, profile="test", engine=isolated_engine), base_url=BASE_URL)
    path = "/api/v1/health/database"
    assert client.get(path).json()["code"] == "uninitialized"
    migrate(isolated_engine, "test")
    assert client.get(path).json() == {"status": "ok"}
    with isolated_engine.begin() as connection:
        connection.execute(text("UPDATE alembic_version SET version_num = 'test_wrong_revision'"))
    assert client.get(path).json()["code"] == "version_mismatch"

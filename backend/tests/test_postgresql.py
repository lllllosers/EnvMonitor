import hashlib
import os
import secrets
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import timedelta
from time import perf_counter
from uuid import UUID, uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from envmonitor.auth import hasher, initialize_admin, token_hash
from envmonitor.backup import backup_database
from envmonitor.cli import update_admin
from envmonitor.db import DatabaseSetupError, business_session, check_database, database_engine
from envmonitor.main import create_app
from envmonitor.migrate import migrate, migration_config
from envmonitor.models import Indicator, LoginSession, ProjectChange, ReferenceChange, Role, User, bottle_indicators, now
from envmonitor.login_limits import LoginLimits
from envmonitor.versions import Versions

BASE_URL = "http://127.0.0.1"
ORIGIN = {"Origin": BASE_URL}
COOKIE = "envmonitor_test_session"
M1_REVISION = "20261205_05"
PRE_UI03 = "20261205_01"
PRE_M1D = "20261205_03"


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


def run_backup_tool(engine, tool, *options):
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("PG")}
    env["PGPASSWORD"] = engine.url.password
    target = ["--host", "127.0.0.1", "--port", "5432", "--username", "envmonitor_test", "--no-password"]
    result = subprocess.run([tool, *target, *options], env=env, capture_output=True, timeout=45, check=False)
    assert result.returncode == 0, f"{tool} failed with exit code {result.returncode}"


def test_console_backup_is_verified_restorable_and_excludes_migration(isolated_engine, tmp_path, monkeypatch):
    from envmonitor import backup as backup_module
    from envmonitor.db import MIGRATION_LOCK

    migrate(isolated_engine, 'test')
    with isolated_engine.connect() as connection:
        schema = connection.scalar(text('SELECT current_schema()'))
    with Session(isolated_engine) as db:
        initialize_admin(db, 'virtual_m1e_backup', 'virtual-backup-password')

    with isolated_engine.begin() as migration:
        migration.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': MIGRATION_LOCK})
        with pytest.raises(RuntimeError, match='正在迁移'):
            backup_database(isolated_engine, 'test', tmp_path, test_schema=schema)
    assert list(tmp_path.iterdir()) == []

    result = backup_database(isolated_engine, 'test', tmp_path, test_schema=schema)
    checksum = result.path.with_suffix('.dump.sha256')
    assert checksum.read_text().split()[0] == hashlib.sha256(result.path.read_bytes()).hexdigest() == result.sha256
    assert result.size == result.path.stat().st_size
    assert M1_REVISION in result.path.name

    with isolated_engine.begin() as connection:
        # Restore only into the existing fixture's disposable, exclusively owned schema.
        connection.execute(DropSchema(schema, cascade=True))
    run_backup_tool(isolated_engine, 'pg_restore', '--single-transaction', '--exit-on-error',
                    '--dbname', 'envmonitor_test', str(result.path))
    with isolated_engine.connect() as connection:
        assert connection.scalar(text('SELECT version_num FROM alembic_version')) == M1_REVISION
        assert connection.scalar(text('SELECT username FROM app_users')) == 'virtual_m1e_backup'

    def fail_dump(*_):
        raise RuntimeError('虚拟备份故障')

    monkeypatch.setattr(backup_module, 'backup_tool', fail_dump)
    with pytest.raises(RuntimeError, match='虚拟备份故障'):
        backup_database(isolated_engine, 'test', tmp_path, test_schema=schema)
    assert set(tmp_path.iterdir()) == {result.path, checksum}


def test_lan_login_cooldown_and_invalid_cookie(isolated_engine, tmp_path):
    from ipaddress import IPv4Interface
    from envmonitor.network import LanInterface

    migrate(isolated_engine, 'test')
    with Session(isolated_engine) as db:
        initialize_admin(db, 'virtual_m1e_admin', 'virtual-admin-password')
    lan = LanInterface(7, 'WLAN', IPv4Interface('192.168.10.5/24'))
    base = 'http://192.168.10.5:8089'
    now_value = [0]
    app = create_app(tmp_path, profile='test', engine=isolated_engine, lan=lan)
    app.state.login_limits = LoginLimits(clock=lambda: now_value[0])
    with TestClient(app, base_url=base, client=('192.168.10.12', 9000)) as browser:
        def login(name, password):
            return browser.post('/api/v1/auth/login', headers={'Origin': base, 'X-Forwarded-For': '203.0.113.9'},
                                json={'username': name, 'password': password})

        for name in ('virtual_m1e_admin', 'unknown'):
            for _ in range(6):
                response = login(name, 'wrong-password')
                assert response.status_code == 401 and response.json()['detail'] == '用户名或密码错误。'
        blocked = login('virtual_m1e_admin', 'virtual-admin-password')
        assert blocked.status_code == 429 and blocked.headers['Retry-After'] == '60'
        now_value[0] += 60
        success = login('virtual_m1e_admin', 'virtual-admin-password')
        assert success.status_code == 200
        assert 'httponly' in success.headers['Set-Cookie'].lower() and 'samesite=strict' in success.headers['Set-Cookie'].lower()
        assert browser.get('/api/v1/auth/me').status_code == 200
        assert browser.post('/api/v1/auth/logout', headers={'Origin': base}).status_code == 204
        browser.cookies.set(COOKIE, 'virtual-invalid-cookie')
        assert browser.get('/api/v1/auth/me').status_code == 401


def test_version_report_distinguishes_older_database_and_loaded_source(isolated_engine, tmp_path, monkeypatch):
    from envmonitor.versions import Source

    with isolated_engine.begin() as connection:
        config = migration_config()
        config.attributes['connection'] = connection
        command.upgrade(config, PRE_M1D)
    versions = Versions(Source('loaded', False, 'old-backend', 'old-front'), tmp_path)
    monkeypatch.setattr('envmonitor.versions.source_version', lambda: Source('local', True, 'new-backend', 'new-front'))
    report = versions.report(isolated_engine, 'test')
    assert report['backend']['commit'] == 'loaded' and report['workspace']['commit'] == 'local'
    assert report['database']['current'] == [PRE_M1D] and report['database']['required'] == [M1_REVISION]
    assert {'source_update', 'rebuild_frontend', 'migrate_database', 'database_incompatible', 'unknown'} <= set(report['states'])
    migrate(isolated_engine, 'test')
    assert versions.report(isolated_engine, 'test')['database']['state'] == 'ok'


@pytest.fixture
def m1d(isolated_engine, tmp_path):
    migrate(isolated_engine, "test")
    app = create_app(tmp_path, profile="test", engine=isolated_engine)
    actors = {}
    with Session(isolated_engine) as db:
        for role in (Role.ADMIN, Role.LAB, Role.LAB):
            token = secrets.token_urlsafe(32)
            user = User(username=f"virtual_task_{len(actors)}", role=role, password_hash="虚拟")
            db.add(user)
            db.flush()
            db.add(LoginSession(token_hash=token_hash(token), user_id=user.id, expires_at=now() + timedelta(hours=1)))
            actors[str(user.id)] = token
        db.commit()
    clients = []
    for user_id, token in actors.items():
        client = TestClient(app, base_url=BASE_URL)
        client.cookies.set(COOKIE, token)
        clients.append((user_id, client))
    try:
        yield clients
    finally:
        for _, client in clients:
            client.close()


def task_call(client, method, path, body=None, expected=200):
    if method == "POST" and path.startswith("/tasks/projects/") and path.endswith("/generate") and "request_id" not in body:
        check = client.post("/api/v1" + path.removesuffix("/generate") + "/preview", headers=ORIGIN, json=body)
        tokens = [row.get("preview_token", "") for row in check.json()] if check.status_code == 200 else [""] * len(body["entries"])
        body = {**body, "request_id": str(uuid4()), "preview_tokens": tokens}
    response = client.request(method, "/api/v1" + path, headers=ORIGIN, json=body)
    assert response.status_code == expected, response.text
    return response.json() if expected != 204 else None


def receive_task_bottles(client, project, *rows):
    path = f"/samples/projects/{project}"
    previews = task_call(client, "POST", path + "/preview", {"samples": rows})
    assert all(not row["error"] for row in previews)
    receipt = task_call(client, "POST", path + "/receipts", {
        "samples": rows, "request_id": str(uuid4()), "confirm_duplicates": True,
        "checklist_status": "已核对",
        "preview_tokens": [row["preview_token"] for row in previews],
    }, 201)
    return [row for row in task_call(client, "GET", f"/samples?project_id={project}")["rows"]
            if row["receipt_id"] == receipt["receipt_id"]]


def task_catalog_entries(client):
    inputs = ({"name": "虚拟定向指标甲", "notes": ""}, {"name": "虚拟定向指标乙", "notes": ""})
    indicator, second = [task_call(client, "POST", "/reference/indicators", body, 201) for body in inputs]
    method_data = {
        "name": "虚拟检测方法", "indicator_id": indicator["id"], "standard_no": "虚拟任务方法",
        "version": "1", "sample_categories": ["地表水", "地下水"], "scope": "虚拟适用范围",
    }
    method = task_call(client, "POST", "/reference/methods", method_data, 201)
    return indicator["id"], second["id"], method["id"], method_data


def task_preview_payload(client, path, entries):
    plan = task_call(client, "POST", path + "/preview", {"entries": entries})
    return {"request_id": str(uuid4()), "entries": entries,
            "preview_tokens": [row.get("preview_token", "") for row in plan]}


def test_r07_sample_review_follows_actual_facts_and_task_readiness(m1d):
    (admin_id, client), _, _ = m1d
    indicator, second, method, _ = task_catalog_entries(client)
    project = task_call(client, "POST", "/projects", {"name": "虚拟核对状态项目"}, 201)["id"]
    original = {"original_code": "000032", "category": "地表水", "blind": True, "indicator_ids": [indicator],
                "sampled_on": "2026-12-03"}
    sample, = receive_task_bottles(client, project, {**original, "reviewed": True})
    path = f"/samples/{sample['id']}"
    before = task_call(client, "GET", path)
    assert before["review_status"] == "已核对"
    update = {**original, "reason": "虚拟样品纠错"}
    note = task_call(client, "PUT", path, {**update, "notes": "虚拟补记", "received_at": before["received_at"]})
    assert note["reviewed_at"] == before["reviewed_at"]
    update = {**update, "indicator_ids": [indicator, second]}
    changed = task_call(client, "PUT", path, update)
    assert changed["review_status"] == "待核对" and changed["reviewed_by"] is None
    history = task_call(client, "GET", path)["history"]
    assert history[0]["changes"]["reviewed_at"] == {"from": before["reviewed_at"], "to": None}
    assert history[0]["changes"]["reviewed_by"] == {"from": admin_id, "to": None}
    task_call(client, "PUT", path, {**update, "indicator_ids": [second, indicator], "reviewed": True})
    confirmed = task_call(client, "GET", path)
    assert confirmed["review_status"] == "已核对"
    reordered = task_call(client, "PUT", path, update)
    assert reordered["reviewed_at"] == confirmed["reviewed_at"]
    task_call(client, "POST", f"/tasks/projects/{project}/generate", {"entries": [
        {"sample_id": sample["id"], "indicator_id": indicator, "source": "planned", "method_id": method,
         "assignee_id": admin_id}
    ]})
    assert task_call(client, "GET", "/tasks?status=待实验")["total"] == 1
    changed = task_call(client, "PUT", path, {**update, "sampled_on": "2026-12-04",
                                            "received_at": "2026-12-04T09:00:00+08:00"})
    assert changed["review_status"] == "待核对" and changed["sampled_on"] == "2026-12-04"
    assert changed["received_at_override"] is not None
    assert task_call(client, "GET", "/tasks?status=待实验")["total"] == 0
    assert task_call(client, "GET", "/tasks?status=待核对")["total"] == 1
    task_call(client, "POST", f"/samples/projects/{project}/review", {"sample_ids": [sample["id"]]})
    assert task_call(client, "GET", "/tasks?status=待实验")["total"] == 1


def test_r07_draft_review_key_tracks_recognition_and_ignores_notes(m1d):
    (_, client), _, _ = m1d
    project = task_call(client, "POST", "/projects", {"name": "虚拟草稿核对项目"}, 201)["id"]
    site = {"name": "虚拟点位", "category": "地表水", "code": "01"}
    site_id = task_call(client, "POST", "/reference/sites", site, 201)["id"]
    path = f"/samples/projects/{project}"
    row = {"original_code": "202612db01"}

    def preview(sample):
        return task_call(client, "POST", path + "/preview", {"samples": [sample]})[0]

    before = preview(row)
    checked = preview({**row, "reviewed": True, "notes": "虚拟备注"})
    assert before["review_key"] == checked["review_key"] and before["preview_token"] != checked["preview_token"]
    task_call(client, "PUT", f"/reference/sites/{site_id}", {**site, "name": "虚拟修订点位"})
    after = preview(row)
    assert before["actual_site_id"] == after["actual_site_id"] and before["review_key"] != after["review_key"]
    task_call(client, "POST", path + "/receipts", {
        "request_id": str(uuid4()), "samples": [{**row, "reviewed": True, "notes": "虚拟备注"}],
        "preview_tokens": [checked["preview_token"]],
    }, 409)


def test_ui05_project_revocation_and_batch_review(m1d):
    (_, admin), (_, lab), (_, other) = m1d
    indicator, _, _, _ = task_catalog_entries(admin)
    empty = task_call(lab, "POST", "/projects", {"name": "虚拟误建空项目"}, 201)["id"]
    revoke = {"confirmed": True, "reason": "虚拟重复建立"}
    task_call(other, "POST", f"/projects/{empty}/revoke", revoke, 403)
    task_call(lab, "POST", f"/projects/{empty}/revoke", revoke)
    assert empty not in {row["id"] for row in task_call(admin, "GET", "/projects")}
    assert empty in {row["id"] for row in task_call(admin, "GET", "/projects?revoked=true")}
    task_call(lab, "POST", f"/samples/projects/{empty}/preview", {"samples": [{"original_code": "TEST"}]}, 409)
    project = task_call(lab, "POST", "/projects", {"name": "虚拟撤销保护项目"}, 201)["id"]
    site = task_call(admin, "POST", "/reference/sites", {"name": "虚拟点位", "category": "地表水", "code": "02"}, 201)
    prefix = f"/samples/projects/{project}"
    samples = [{"original_code": code, "indicator_ids": [indicator]} for code in ("202612db02-3", "202612DB02-3")]
    preview = task_call(lab, "POST", prefix + "/preview", {"samples": samples})
    assert all(row["actual_site_id"] == site["id"] and row["duplicates"] for row in preview)
    receipt = task_call(lab, "POST", prefix + "/receipts", {
        "request_id": str(uuid4()), "samples": samples, "confirm_duplicates": True,
        "preview_tokens": [row["preview_token"] for row in preview],
    }, 201)["receipt_id"]
    groups = task_call(lab, "GET", f"/samples?grouped=true&project_id={project}&search=db02")
    assert groups["total"] == 1 and groups["rows"][0]["group_count"] == 2
    rows = task_call(lab, "GET", f"/samples?group_key={groups['rows'][0]['group_key']}")["rows"]
    assert {row["bottle_no"] for row in rows} == {1, 2}
    assert {row["original_code"] for row in rows} == {"202612db02-3", "202612DB02-3"}
    assert all(row["physical_status"] == "已接收" and row["review_status"] == "待核对" for row in rows)
    task_call(lab, "PATCH", f"/samples/receipts/{receipt}/checklist", {"checklist_status": "已核对"})
    assert task_call(lab, "GET", f"/samples/{rows[0]['id']}")["review_status"] == "待核对"
    assert task_call(lab, "POST", prefix + "/review", {"receipt_id": receipt}) == {"reviewed": 2}
    reviewed = task_call(lab, "GET", f"/samples/{rows[0]['id']}")
    assert reviewed["review_status"] == "已核对" and reviewed["reviewed_at"] and reviewed["reviewer_name"]
    assert task_call(lab, "GET", f"/samples?project_id={project}&review=reviewed&checklist=已核对&site_search=DB02")["total"] == 2
    path = f"/tasks/projects/{project}"
    entry = {"sample_id": rows[0]["id"], "indicator_id": indicator, "source": "planned"}
    task_call(lab, "POST", path + "/generate", {"entries": [entry]})
    task_call(lab, "POST", f"/projects/{project}/revoke", revoke, 409)
    task_call(lab, "PATCH", f"/samples/{rows[0]['id']}/cancel", {"reason": "虚拟撤销"}, 409)
    task = task_call(admin, "GET", f"/tasks?view=all&project_id={project}")["rows"][0]
    task_call(admin, "PATCH", f"/tasks/{task['id']}/cancel", {"reason": "虚拟误建"})
    for sample in rows:
        task_call(lab, "PATCH", f"/samples/{sample['id']}/cancel", {"reason": "虚拟撤销"})
    task_call(lab, "POST", f"/projects/{project}/revoke", revoke)
    assert task_call(lab, "GET", f"/samples?project_id={project}")["total"] == 0
    assert task_call(lab, "GET", f"/samples?project_id={project}&physical=all")["total"] == 2
    assert task_call(lab, "GET", f"/tasks?project_id={project}&status=已取消&view=all")["total"] == 1
    task_call(lab, "POST", path + "/generate", {"entries": [entry]}, 409)


def test_r07_task_plan_changes_replay_and_concurrent_request(m1d):
    (admin_id, client), _, _ = m1d
    indicator, extra, method, method_input = task_catalog_entries(client)
    project = task_call(client, "POST", "/projects", {"name": "虚拟 R07 任务项目"}, 201)["id"]
    sample, = receive_task_bottles(client, project, {"original_code": "00007", "indicator_ids": [indicator]})
    path = f"/tasks/projects/{project}"
    entry = {"sample_id": sample["id"], "indicator_id": indicator, "source": "planned",
             "method_id": method, "assignee_id": admin_id}
    old = task_preview_payload(client, path, [entry])
    task_call(client, "PUT", f"/reference/methods/{method}", {**method_input, "scope": "虚拟变化后的适用范围"})
    task_call(client, "POST", path + "/generate", old, 409)
    old = task_preview_payload(client, path, [entry])
    task_call(client, "PUT", f"/samples/{sample['id']}", {"original_code": "00007", "category": "地表水",
              "indicator_ids": [indicator], "reason": "虚拟补充类别"})
    task_call(client, "POST", path + "/generate", old, 409)
    new = task_preview_payload(client, path, [entry])
    with ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(task_call, client, "POST", path + "/generate", new) for _ in range(2)]
        assert [job.result(timeout=10) for job in jobs] == [{"created": 1, "skipped": 0}] * 2
    task_call(client, "PATCH", f"/reference/methods/{method}/status", {"active": False})
    assert task_call(client, "POST", path + "/generate", new) == {"created": 1, "skipped": 0}
    assert task_call(client, "POST", path + "/generate", {"entries": [entry]}) == {"created": 0, "skipped": 1}
    task_call(client, "POST", path + "/generate", {"entries": [
        {**entry, "indicator_id": extra, "method_id": None, "source": "additional", "reason": "虚拟追加"},
    ]})
    detail = task_call(client, "GET", f"/samples/{sample['id']}")
    assert len(detail["indicator_snapshot"]) == len(detail["additional_tasks"]) == 1
    assert len(detail["current_tasks"]) == 2
    task_call(client, "PATCH", f"/tasks/{detail['additional_tasks'][0]['id']}/cancel", {"reason": "虚拟撤回追加"})
    detail = task_call(client, "GET", f"/samples/{sample['id']}")
    assert len(detail["indicator_snapshot"]) == len(detail["current_tasks"]) == len(detail["cancelled_tasks"]) == 1


def test_ui05_thousand_bottles_and_three_thousand_tasks(m1d, isolated_engine):
    (admin_id, client), _, _ = m1d
    indicator, second, method, _ = task_catalog_entries(client)
    third = task_call(client, "POST", "/reference/indicators", {"name": "虚拟规模第三指标"}, 201)["id"]
    project = task_call(client, "POST", "/projects", {"name": "虚拟千瓶项目"}, 201)["id"]
    with isolated_engine.begin() as db:
        db.execute(text("INSERT INTO monitoring_sites (id, name, category, code) VALUES (:id,:name,'地表水',:code)"),
                   [{"id": uuid4(), "name": f"虚拟规模点位 {n}", "code": f"{n:03d}"} for n in range(1, 201)])
    prefix = f"/samples/projects/{project}"
    body = "瓶身编号\t瓶数\n" + "\n".join(f"202612db{index:03d}\t5" for index in range(1, 201))
    parsed = task_call(client, "POST", prefix + "/paste", {"text": body})
    assert len(parsed) == 200 and sum(row["quantity"] for row in parsed) == 1000
    rows = [{**{k: value for k, value in group.items() if k != "quantity"},
             "sampled_on": "2026-12-01" if index < 500 else "2026-12-02",
             "received_at": "2026-12-03T08:00:00+08:00" if index == 499 else None,
             "indicator_ids": [indicator, second, third]}
            for index, group in enumerate(item for item in parsed for _ in range(item["quantity"]))]
    timer = perf_counter()
    preview = task_call(client, "POST", prefix + "/preview", {"samples": rows})
    preview_time = perf_counter() - timer
    data = {"request_id": str(uuid4()), "samples": rows, "preview_tokens": [row["preview_token"] for row in preview],
            "confirm_duplicates": True}
    task_call(client, "POST", prefix + "/receipts", {**data, "preview_tokens": [*data["preview_tokens"][:-1], "0" * 64]}, 409)
    assert task_call(client, "GET", f"/samples?project_id={project}")["total"] == 0
    assert task_call(client, "GET", prefix + "/batches")["total"] == 0
    timer = perf_counter()
    receipt = task_call(client, "POST", prefix + "/receipts", data, 201)
    receive_time = perf_counter() - timer
    assert task_call(client, "POST", prefix + "/receipts", data, 201) == receipt
    assert task_call(client, "GET", f"/samples?project_id={project}&sampled_from=2026-12-02")["total"] == 500
    assert task_call(client, "GET", f"/samples?project_id={project}&grouped=true")["total"] == 201
    candidates = task_call(client, "GET", f"/tasks/projects/{project}/candidates?all_matching=true")
    assert candidates["total"] == len(candidates["rows"]) == 1000
    assert len({row["id"] for row in candidates["rows"]}) == 1000
    entries = [{"sample_id": sample["id"], "indicator_id": item, "source": "planned", "assignee_id": admin_id,
                "method_id": method if item == indicator else None}
               for sample in candidates["rows"] for item in (indicator, second, third)]
    path = f"/tasks/projects/{project}"
    timer = perf_counter()
    payload = task_preview_payload(client, path, entries)
    plan_time = perf_counter() - timer
    timer = perf_counter()
    assert task_call(client, "POST", path + "/generate", payload) == {"created": 3000, "skipped": 0}
    generate_time = perf_counter() - timer
    assert task_call(client, "POST", path + "/generate", payload) == {"created": 3000, "skipped": 0}
    assert task_call(client, "GET", "/tasks?view=mine")["total"] == 3000
    print(f"UI05 1000 bottles, 3000 tasks: preview {preview_time:.2f}s, receive {receive_time:.2f}s, "
          f"plan {plan_time:.2f}s, generate {generate_time:.2f}s")


def test_ui05_upgrade_preserves_m1d_history_and_does_not_infer_review(isolated_engine):
    ids = {name: uuid4() for name in ("u", "p", "r", "first", "second", "t")}
    keep = ("detection_tasks", "task_method_references", "personal_task_scopes", "sample_receipts", "reference_changes")

    def history(db):
        return {table: db.exec_driver_sql(f"SELECT to_jsonb({table})::text FROM {table} ORDER BY 1").scalars().all()
                for table in keep}

    with isolated_engine.begin() as db:
        config = migration_config()
        config.attributes["connection"] = db
        command.upgrade(config, "20261205_04")
        ids["m"], ids["i"] = db.execute(text("SELECT id, indicator_id FROM method_versions LIMIT 1")).one()
        db.execute(text("INSERT INTO app_users (id, username, password_hash, role) VALUES (:u,'virtual_ui05','虚拟','admin')"), ids)
        db.execute(text("""INSERT INTO projects (id,name,created_at,updated_at,created_by,updated_by)
                        VALUES (:p,'虚拟历史项目',now(),now(),:u,:u)"""), ids)
        db.execute(text("""INSERT INTO sample_receipts (id,project_id,received_at,receiver_id,receiver_name,recorded_by,
                        checklist_status,request_digest,created_at) VALUES (:r,:p,now(),:u,'虚拟',:u,'已核对','虚拟',now())"""), ids)
        db.execute(text("""INSERT INTO samples (id,project_id,receipt_id,original_code,category,recognition,blind,bottle_name,
                           indicator_snapshot,status,cancel_reason,notes,created_at,updated_at,updated_by)
                           VALUES (:first,:p,:r,'00001db02','地表水','{}',false,'','[]','已接收','','甲',now(),now(),:u),
                                  (:second,:p,:r,'00001DB02','地表水','{}',false,'','[]','已取消','虚拟撤销','乙',now(),now(),:u)"""), ids)
        db.execute(text("""INSERT INTO detection_tasks (id,sample_id,indicator_id,indicator_name,method_id,method_snapshot,
                           assignee_id,source,created_at,created_by,updated_at,updated_by)
                           VALUES (:t,:first,:i,'虚拟保留指标',:m,'{}',:u,'planned',now(),:u,now(),:u)"""), ids)
        db.execute(text("INSERT INTO task_method_references VALUES (:t,:m)"), ids)
        db.execute(text("INSERT INTO personal_task_scopes VALUES (:p,:u,now(),false)"), ids)
        db.execute(text("""INSERT INTO reference_changes (id,resource,record_id,actor_id,changed_at,action,changes)
                           VALUES (:t,'detection_tasks',:t,:u,now(),'create','{}')"""), ids)
        snapshot = history(db)
        original = db.execute(text("SELECT id, original_code, status, notes FROM samples ORDER BY id")).all()
    migrate(isolated_engine, "test")
    migrate(isolated_engine, "test")
    with isolated_engine.connect() as db:
        assert history(db) == snapshot
        rows = db.execute(text("""SELECT id, original_code, status, notes, normalized_code, bottle_no, reviewed_at
                                 FROM samples ORDER BY id""")).all()
        assert [row[:4] for row in rows] == original
        assert {row.bottle_no for row in rows} == {1, 2}
        assert all(row.normalized_code == "00001DB02" and row.reviewed_at is None for row in rows)


def test_task_generation_is_atomic_idempotent_and_uses_physical_bottles(m1d, isolated_engine):
    (admin_id, client), _lab, _other = m1d
    indicator, second, method, _ = task_catalog_entries(client)
    project = task_call(client, "POST", "/projects", {"name": "虚拟并发任务项目"}, 201)["id"]
    bottle_rows = receive_task_bottles(client, project, *[
        {"original_code": "虚拟同编号", "category": "地表水", "blind": True, "reviewed": True, "indicator_ids": [indicator, second]}
    ] * 2)
    assert len({row["id"] for row in bottle_rows}) == 2
    path = f"/tasks/projects/{project}"
    assert task_call(client, "GET", path + "/summary")["pending_planned"] == 4
    good = [
        {"sample_id": row["id"], "indicator_id": item, "source": "planned", "assignee_id": admin_id,
         "method_id": method if item == indicator else None}
        for row in bottle_rows for item in (indicator, second)
    ]
    invalid = [*good[:-1], {**good[-1], "method_id": method}]
    preview = task_call(client, "POST", path + "/preview", {"entries": invalid})
    assert [row["state"] for row in preview] == ["new"] * 3 + ["invalid"]
    task_call(client, "POST", path + "/generate", {"entries": invalid}, 422)
    task_call(client, "POST", path + "/generate", {"entries": good + good[:1]}, 422)
    with isolated_engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM detection_tasks")) == 0
        assert db.scalar(text("SELECT count(*) FROM reference_changes WHERE resource = 'detection_tasks'")) == 0

    with ThreadPoolExecutor(2) as executor:
        futures = [executor.submit(task_call, client, "POST", path + "/generate", {"entries": good}) for _ in range(2)]
        assert sorted(future.result(timeout=10)["created"] for future in futures) == [0, 4]
    summary = task_call(client, "GET", path + "/summary")
    assert (summary["received"], summary["tasks"], summary["indicator_kinds"], summary["mine"], summary["pending_planned"]) == (2, 4, 2, 4, 0)
    assert summary["states"]["待实验"] == summary["states"]["待确定方法"] == 2
    workload = task_call(client, "GET", "/tasks/workload")
    assert {item["indicator_id"]: item["count"] for item in workload} == {indicator: 2, second: 2}
    results = task_call(client, "GET", f"/tasks?view=mine&status=待实验&project_id={project}&indicator_id={indicator}")
    assert results["total"] == 2
    first = results["rows"][0]
    task_call(client, "PATCH", f"/tasks/{first['id']}/cancel", {"reason": "虚拟误建"})
    preview = task_call(client, "POST", path + "/preview", {"entries": good})
    assert sorted(row["state"] for row in preview) == ["cancelled", "existing", "existing", "existing"]
    retry = task_call(client, "POST", path + "/generate", {"entries": [{**row, "method_id": None, "assignee_id": None} for row in good]})
    assert retry == {"created": 0, "skipped": 4}
    cancelled = task_call(client, "GET", "/tasks?status=已取消")["rows"][0]
    assert cancelled["id"] == first["id"] and cancelled["method_id"] == method and cancelled["assignee_id"] == admin_id
    assert task_call(client, "GET", f"/tasks?sample_id={first['sample_id']}")["total"] == 2
    task_call(client, "PATCH", f"/tasks/{first['id']}/restore", {"reason": "虚拟任务恢复"})
    assert task_call(client, "GET", "/tasks?status=待实验")["total"] == 2
    task_call(client, "PATCH", f"/reference/methods/{method}/status", {"active": False})
    assert task_call(client, "GET", "/tasks?status=待核对")["total"] == 2
    task_call(client, "PATCH", f"/tasks/{first['id']}/cancel", {"reason": "虚拟暂停安排"})
    task_call(client, "PATCH", f"/tasks/{first['id']}/restore", {"reason": "原方法停用"}, 422)
    task_call(client, "PATCH", f"/tasks/{first['id']}/restore", {"reason": "待定新方法", "method_id": None})
    history = task_call(client, "GET", f"/tasks/{first['id']}/history")
    assert history[0]["changes"]["method_snapshot"]["from"]["id"] == method


def test_task_permissions_personal_scope_append_and_supplement(m1d):
    (_admin_id, admin), (lab_id, lab), (other_id, other) = m1d
    indicator, second, method, _ = task_catalog_entries(admin)
    series = task_call(admin, "POST", "/reference/series", {"name": "虚拟分配系列"}, 201)["id"]
    project = task_call(lab, "POST", "/projects", {"name": "虚拟个人范围项目", "series_id": series, "business_year": 2026}, 201)["id"]
    first, = receive_task_bottles(lab, project, {"original_code": "虚拟甲", "blind": True, "indicator_ids": [indicator]})
    path = f"/tasks/projects/{project}"
    entry = {"sample_id": first["id"], "indicator_id": indicator, "source": "planned"}
    task_call(lab, "POST", path + "/generate", {"entries": [{**entry, "assignee_id": other_id}]}, 403)
    assert task_call(lab, "POST", path + "/generate", {"entries": [entry]})["created"] == 1
    task = task_call(lab, "GET", "/tasks?view=unassigned")["rows"][0]
    task_call(lab, "PATCH", f"/tasks/{task['id']}/cancel", {"reason": "虚拟未认领取消"}, 403)
    adjustment = {"ids": [task["id"]], "reason": "虚拟调整"}
    task_call(lab, "PATCH", "/tasks/adjust", {**adjustment, "method_id": method}, 403)
    assert task_call(lab, "PATCH", "/tasks/adjust", {**adjustment, "assignee_id": lab_id, "method_id": method})["updated"] == 1
    task_call(other, "PATCH", "/tasks/adjust", {**adjustment, "assignee_id": other_id}, 403)
    assert task_call(other, "GET", "/tasks")["total"] == 0
    lab_list = task_call(lab, "GET", f"/tasks?series_id={series}&business_year=2026&category=unknown&code=虚拟&method_id={method}&status=待核对")
    assert lab_list["total"] == 1 and lab_list["rows"][0]["sample_status"] == "待核对"
    correction = {"original_code": "虚拟甲", "indicator_ids": [indicator], "reviewed": True, "blind": True, "reason": "虚拟类别确认"}
    task_call(lab, "PUT", f"/samples/{first['id']}", {**correction, "category": "污水"}, 409)
    task_call(lab, "PUT", f"/samples/{first['id']}", {**correction, "category": "地表水"})
    assert task_call(lab, "GET", "/tasks?status=待实验")["total"] == 1
    scope = task_call(lab, "PUT", path + "/scope")
    assert scope["confirmed_at"] and not scope["needs_review"]
    new, = receive_task_bottles(lab, project, {"original_code": "虚拟补送", "blind": True})
    after_receipt = task_call(lab, "GET", path + "/summary")
    assert after_receipt["received"] == 2 and after_receipt["mine"] == 1 and after_receipt["scope"]["needs_review"]
    task_call(lab, "PUT", path + "/scope")
    extra = {"sample_id": new["id"], "indicator_id": second, "source": "additional", "assignee_id": lab_id}
    task_call(lab, "POST", path + "/generate", {"entries": [extra]}, 422)
    assert task_call(lab, "POST", path + "/generate", {"entries": [{**extra, "reason": "虚拟补送委托追加"}]})["created"] == 1
    summary = task_call(lab, "GET", path + "/summary")
    assert summary["mine"] == 2 and summary["scope"]["needs_review"]
    assert task_call(lab, "GET", f"/samples/{new['id']}")["indicator_snapshot"] == []
    append = {"sample_id": first["id"], "indicator_id": second, "source": "additional", "reason": "虚拟追加"}
    task_call(admin, "POST", path + "/generate", {"entries": [append]})
    task_call(lab, "PUT", path + "/scope")
    task_call(other, "PUT", path + "/scope")
    task_call(admin, "PATCH", "/tasks/adjust", {**adjustment, "assignee_id": other_id})
    assert task_call(lab, "GET", path + "/summary")["scope"]["needs_review"]
    assert task_call(other, "GET", path + "/summary")["scope"]["needs_review"]
    assert task_call(other, "GET", path + "/summary")["mine"] == 1
    assert task_call(admin, "GET", f"/projects/{project}")["status"] == "进行中"


def test_task_history_catalog_guards_and_sample_protection(m1d, isolated_engine):
    (admin_id, admin), _lab, _other = m1d
    indicator, second, method, method_data = task_catalog_entries(admin)
    next_method = task_call(admin, "POST", "/reference/methods", {
        **method_data, "version": "2", "sample_categories": [], "scope": "",
    }, 201)["id"]
    project = task_call(admin, "POST", "/projects", {"name": "虚拟历史保护项目"}, 201)["id"]
    first, = receive_task_bottles(admin, project, {
        "original_code": "虚拟历史样品", "category": "污水", "reviewed": True, "blind": True, "indicator_ids": [indicator],
    })
    path = f"/tasks/projects/{project}"
    plan = {"sample_id": first["id"], "indicator_id": indicator, "source": "planned", "assignee_id": admin_id}
    task_call(admin, "POST", path + "/generate", {"entries": [{**plan, "method_id": method}]}, 422)
    preview = task_call(admin, "POST", path + "/preview", {"entries": [{**plan, "method_id": next_method}]})
    assert preview[0]["warnings"] == ["方法适用性待核对"]
    task_call(admin, "PATCH", f"/reference/methods/{next_method}/status", {"active": False})
    task_call(admin, "POST", path + "/generate", {"entries": [{**plan, "method_id": next_method}]}, 422)
    task_call(admin, "PATCH", f"/reference/methods/{next_method}/status", {"active": True})
    task_call(admin, "PATCH", f"/reference/indicators/{indicator}/status", {"active": False})
    task_call(admin, "POST", path + "/generate", {"entries": [{**plan, "method_id": next_method}]}, 422)
    task_call(admin, "PATCH", f"/reference/indicators/{indicator}/status", {"active": True})
    task_call(admin, "POST", path + "/generate", {"entries": [{**plan, "method_id": next_method}]})
    task = task_call(admin, "GET", "/tasks?status=待核对")["rows"][0]
    sample_path = f"/samples/{first['id']}"
    original = {"original_code": "虚拟历史样品", "category": "污水", "reviewed": True, "blind": True,
                "indicator_ids": [indicator], "reason": "虚拟纠错"}
    for change in ({"category": "地表水"}, {"indicator_ids": []}, {"original_code": "虚拟改号"}):
        task_call(admin, "PUT", sample_path, {**original, **change}, 409)
    task_call(admin, "PUT", sample_path, {**original, "notes": "保留身份的虚拟备注"})
    task_call(admin, "PATCH", sample_path + "/cancel", {"reason": "虚拟误登记"}, 409)
    task_call(admin, "PUT", f"/reference/indicators/{indicator}", {"name": "虚拟历史指标改名"}, 409)
    task_call(admin, "DELETE", f"/reference/indicators/{indicator}", expected=409)
    task_call(admin, "PUT", f"/reference/methods/{next_method}", {
        **method_data, "version": "2", "scope": "变更历史范围", "confirm_identity_correction": True,
    }, 409)
    task_call(admin, "PATCH", "/tasks/adjust", {"ids": [task["id"]], "method_id": None, "reason": "虚拟重新核对依据"})
    task_call(admin, "DELETE", f"/reference/methods/{next_method}", expected=409)
    history = task_call(admin, "GET", f"/tasks/{task['id']}/history")
    assert history[0]["changes"]["method_snapshot"]["from"]["version"] == "2"
    assert history[0]["changes"]["reason"]["to"] == "虚拟重新核对依据"
    with isolated_engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM task_method_references")) == 1
    task_call(admin, "PATCH", f"/reference/methods/{next_method}/status", {"active": False})
    task_call(admin, "PATCH", f"/tasks/{task['id']}/cancel", {"reason": "虚拟任务取消"})
    task_call(admin, "PATCH", sample_path + "/cancel", {"reason": "虚拟样品取消"})
    task_call(admin, "PATCH", f"/tasks/{task['id']}/restore", {"reason": "虚拟恢复"}, 409)
    task_call(admin, "POST", path + "/generate", {"entries": [{
        **plan, "indicator_id": second, "source": "additional", "reason": "虚拟追加",
    }]}, 409)


def test_m1d_upgrade_rollback_and_backup_restore(isolated_engine, tmp_path):
    user, project, receipt, sample = (str(uuid4()) for _ in range(4))
    with isolated_engine.begin() as connection:
        config = migration_config()
        config.attributes["connection"] = connection
        command.upgrade(config, PRE_M1D)
        schema = connection.scalar(text("SELECT current_schema()"))
        connection.execute(text("""
            INSERT INTO app_users (id,username,password_hash,role) VALUES (:user,'virtual_m1d','虚拟摘要','admin')
        """), {"user": user})
        connection.execute(text("""
            INSERT INTO projects (id,name,created_at,updated_at,created_by,updated_by,business_year)
            VALUES (:project,'虚拟迁移项目',now(),now(),:user,:user,2026)
        """), {"user": user, "project": project})
        connection.execute(text("""
            INSERT INTO sample_receipts (id,project_id,received_at,receiver_id,receiver_name,recorded_by,
                                         checklist_status,request_digest,created_at)
            VALUES (:receipt,:project,now(),:user,'虚拟人员',:user,'未收到','虚拟摘要',now())
        """), {"receipt": receipt, "project": project, "user": user})
        connection.execute(text("""
            INSERT INTO samples (id,project_id,receipt_id,original_code,category,recognition,blind,bottle_name,
                                 indicator_snapshot,status,notes,created_at,updated_at,updated_by)
            VALUES (:sample,:project,:receipt,'虚拟原始编号','地表水','{}',false,'','[]','待核对','虚拟备注',now(),now(),:user)
        """), {"sample": sample, "project": project, "receipt": receipt, "user": user})
        connection.execute(text("INSERT INTO sample_indicators SELECT :sample,id FROM indicators LIMIT 1"), {"sample": sample})
        connection.execute(text("""
            INSERT INTO reference_changes (id,resource,record_id,actor_id,changed_at,action,changes)
            VALUES (:id,'samples',:sample,:user,now(),'receive','{}')
        """), {"id": uuid4(), "sample": sample, "user": user})
        tables = connection.scalars(text("""
            SELECT tablename FROM pg_tables WHERE schemaname = current_schema() AND tablename <> 'alembic_version'
        """)).all()

    def snapshot(connection):
        added = {"projects": ["revoked_at", "revoked_by", "revoke_reason"],
                 "samples": ["normalized_code", "bottle_no", "reviewed_at", "reviewed_by"]}
        return {name: connection.execute(text(
            f"SELECT (to_jsonb({name}) - CAST(:added AS text[]))::text FROM {name} ORDER BY 1"),
            {"added": added.get(name, [])}).scalars().all() for name in tables}

    with isolated_engine.connect() as connection:
        before = snapshot(connection)
    archive = tmp_path / "m1d-before-virtual.dump"
    run_backup_tool(isolated_engine, "pg_dump", "--format=custom", "--schema", schema,
                    "--file", str(archive), "envmonitor_test")
    try:
        with isolated_engine.begin() as connection:
            connection.execute(text("CREATE TABLE task_method_references (placeholder integer)"))
        with pytest.raises(ProgrammingError):
            migrate(isolated_engine, "test")
        with isolated_engine.begin() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == PRE_M1D
            assert connection.scalar(text("SELECT to_regclass('detection_tasks')")) is None
            assert snapshot(connection) == before
            connection.execute(text("DROP TABLE task_method_references"))
        migrate(isolated_engine, "test")
        migrate(isolated_engine, "test")
        with isolated_engine.begin() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == M1_REVISION
            assert connection.scalar(text("SELECT count(*) FROM detection_tasks")) == 0
            assert snapshot(connection) == before
            assert schema.startswith("pytest_") and len(schema) == 39
            connection.execute(DropSchema(schema, cascade=True))
        run_backup_tool(isolated_engine, "pg_restore", "--single-transaction", "--exit-on-error",
                        "--dbname", "envmonitor_test", str(archive))
        with isolated_engine.connect() as connection:
            assert snapshot(connection) == before
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == PRE_M1D
        migrate(isolated_engine, "test")
        with isolated_engine.connect() as connection:
            assert snapshot(connection) == before
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == M1_REVISION
    finally:
        archive.unlink(missing_ok=True)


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
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == M1_REVISION
        assert connection.scalar(text("SELECT count(*) FROM projects")) == 0
    with pytest.raises(DatabaseSetupError):
        migrate(isolated_engine, "dev")


@pytest.fixture
def migration_lock_engine(isolated_engine):
    migrate(isolated_engine, "test")

    @event.listens_for(isolated_engine, "begin")
    def set_lock_timeout(connection):
        connection.exec_driver_sql("SET LOCAL lock_timeout = '750ms'")

    return isolated_engine


@pytest.mark.parametrize("rollback", [False, True], ids=["commit", "rollback"])
def test_business_shared_lock_blocks_migrate(migration_lock_engine, rollback):
    engine = migration_lock_engine
    outcome = pytest.raises(RuntimeError, match="测试业务中断") if rollback else nullcontext()
    with outcome, business_session(engine, "test") as business:
        assert business.scalar(text("SELECT 1")) == 1
        with pytest.raises(DBAPIError) as blocked:
            migrate(engine, "test")
        assert blocked.value.orig.sqlstate == "55P03"
        assert "pg_advisory_xact_lock(" in blocked.value.statement
        if rollback:
            raise RuntimeError("测试业务中断")
        business.commit()

    migrate(engine, "test")


@pytest.mark.parametrize("rollback", [False, True], ids=["commit", "rollback"])
def test_migration_exclusive_lock_blocks_business(migration_lock_engine, monkeypatch, rollback):
    engine = migration_lock_engine
    upgrade = command.upgrade

    def check_business_during_upgrade(config, revision):
        with pytest.raises(DBAPIError) as blocked, business_session(engine, "test") as business:
            business.scalar(text("SELECT 1"))
        assert blocked.value.orig.sqlstate == "55P03"
        assert "pg_advisory_xact_lock_shared(" in blocked.value.statement
        if rollback:
            raise RuntimeError("测试迁移中断")
        upgrade(config, revision)

    outcome = pytest.raises(RuntimeError, match="测试迁移中断") if rollback else nullcontext()
    with monkeypatch.context() as patch, outcome:
        patch.setattr(command, "upgrade", check_business_during_upgrade)
        migrate(engine, "test")

    with business_session(engine, "test") as business:
        assert business.scalar(text("SELECT version_num FROM alembic_version")) == M1_REVISION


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



def test_upgrade_from_m0_and_restore_isolated_backup(isolated_engine, tmp_path):
    user_id, project_id, audit_id = uuid4(), uuid4(), uuid4()
    with isolated_engine.begin() as connection:
        config = migration_config()
        config.attributes["connection"] = connection
        command.upgrade(config, "20261204_01")
        schema = connection.scalar(text("SELECT current_schema()"))
        connection.execute(text("""
            INSERT INTO app_users (id, username, password_hash, role)
            VALUES (:id, 'upgrade_virtual_user', 'virtual-fixture', 'lab')
        """), {"id": user_id})
        connection.execute(text("""
            INSERT INTO projects (id, name, created_at, updated_at, created_by, updated_by)
            VALUES (:project, '虚拟迁移项目', now(), now(), :user, :user)
        """), {"project": project_id, "user": user_id})
        connection.execute(text("""
            INSERT INTO project_changes (id, project_id, actor_id, changed_at, action, changes)
            VALUES (:id, :project, :user, now(), 'create', '{"name": {"to": "虚拟迁移项目"}}')
        """), {"id": audit_id, "project": project_id, "user": user_id})
        connection.execute(text("""
            INSERT INTO login_sessions (token_hash, user_id, expires_at)
            VALUES ('virtual-fixture', :id, now() + interval '1 hour')
        """), {"id": user_id})
        old_rows = {
            table: connection.execute(text(f"SELECT * FROM {table}")).mappings().one()
            for table in ("app_users", "projects", "project_changes", "login_sessions")
        }

    archive = tmp_path / "m0-virtual.dump"
    run_backup_tool(isolated_engine, "pg_dump", "--format=custom", "--schema", schema,
                    "--file", str(archive), "envmonitor_test")

    with isolated_engine.begin() as connection:
        connection.execute(text("CREATE TABLE reference_changes (placeholder integer)"))
    client = TestClient(create_app(tmp_path, profile="test", engine=isolated_engine), base_url=BASE_URL)
    assert client.get("/api/v1/health/database").json()["code"] == "version_mismatch"
    assert client.post("/api/v1/auth/login", headers=ORIGIN,
                       json={"username": "upgrade_virtual_user", "password": "virtual"}).json()["code"] == "version_mismatch"
    with pytest.raises(ProgrammingError):
        migrate(isolated_engine, "test")
    with isolated_engine.begin() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "20261204_01"
        assert connection.scalar(text("SELECT to_regclass('monitoring_sites')")) is None
        assert connection.scalar(text("SELECT count(*) FROM app_users")) == 1
        connection.execute(text("DROP TABLE reference_changes"))

    def assert_old_data(connection):
        for table, old in old_rows.items():
            current = connection.execute(text(f"SELECT * FROM {table}")).mappings().one()
            assert {name: current[name] for name in old} == dict(old)

    migrate(isolated_engine, "test")
    with isolated_engine.begin() as connection:
        assert_old_data(connection)
        assert connection.scalar(text("SELECT full_name FROM app_users")) == ""
        assert connection.scalar(text("SELECT count(*) FROM indicators")) == 14
        connection.execute(text("UPDATE indicators SET notes = '保留用户配置' WHERE name = '氨氮'"))
    migrate(isolated_engine, "test")
    with isolated_engine.begin() as connection:
        assert connection.scalar(text("SELECT notes FROM indicators WHERE name = '氨氮'")) == "保留用户配置"
        assert schema.startswith("pytest_") and len(schema) == len("pytest_") + 32
        connection.execute(DropSchema(schema, cascade=True))

    try:
        run_backup_tool(isolated_engine, "pg_restore", "--single-transaction", "--exit-on-error",
                        "--dbname", "envmonitor_test", str(archive))
        with isolated_engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "20261204_01"
            assert_old_data(connection)
        migrate(isolated_engine, "test")
        with isolated_engine.connect() as connection:
            assert_old_data(connection)
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == M1_REVISION
    finally:
        archive.unlink(missing_ok=True)



def test_m1c_upgrade_from_r05_backup_preserves_projects_and_reference_data(isolated_engine, tmp_path):
    user_id, project_id, site_id = uuid4(), uuid4(), uuid4()
    with isolated_engine.begin() as connection:
        config = migration_config()
        config.attributes["connection"] = connection
        command.upgrade(config, "20261205_02")
        schema = connection.scalar(text("SELECT current_schema()"))
        connection.execute(text("""
            INSERT INTO app_users (id, username, password_hash, role, full_name)
            VALUES (:id, 'm1c_virtual_legacy', 'virtual-fixture', 'lab', '虚拟人员')
        """), {"id": user_id})
        connection.execute(text("""
            INSERT INTO projects (id, name, description, created_at, updated_at, created_by, updated_by)
            VALUES (:id, '虚拟历史项目', '虚拟保留说明', now(), now(), :user, :user)
        """), {"id": project_id, "user": user_id})
        connection.execute(text("""
            INSERT INTO monitoring_sites (id, name, category, code, quality_target, region, notes)
            VALUES (:id, '虚拟旧点位', '地表水', '001', 'Ⅱ类', '虚拟地区', '虚拟旧备注')
        """), {"id": site_id})
        original = {table: connection.execute(text(f"SELECT * FROM {table}")).mappings().all()
                    for table in ("projects", "app_users", "monitoring_sites", "indicators", "method_versions")}

    archive = tmp_path / "r05-virtual.dump"
    run_backup_tool(isolated_engine, "pg_dump", "--format=custom", "--schema", schema,
                    "--file", str(archive), "envmonitor_test")

    def assert_preserved(connection):
        for table, previous in original.items():
            current = {row["id"]: row for row in connection.execute(text(f"SELECT * FROM {table}")).mappings()}
            assert len(current) == len(previous)
            assert all({key: current[row["id"]][key] for key in row} == dict(row) for row in previous)

    try:
        with isolated_engine.begin() as connection:
            connection.execute(text("CREATE TABLE samples (placeholder integer)"))
        with pytest.raises(ProgrammingError):
            migrate(isolated_engine, "test")
        with isolated_engine.begin() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "20261205_02"
            assert connection.scalar(text("SELECT to_regclass('sample_receipts')")) is None
            assert "business_year" not in connection.execute(text("SELECT * FROM projects")).keys()
            assert_preserved(connection)
            connection.execute(text("DROP TABLE samples"))

        migrate(isolated_engine, "test")
        migrate(isolated_engine, "test")
        with isolated_engine.begin() as connection:
            assert_preserved(connection)
            assert connection.execute(text("SELECT business_year, series_id, expected_bottles FROM projects")).one() == (None, None, None)
            assert connection.scalar(text("SELECT count(*) FROM samples")) == 0
            assert schema.startswith("pytest_") and len(schema) == len("pytest_") + 32
            connection.execute(DropSchema(schema, cascade=True))

        run_backup_tool(isolated_engine, "pg_restore", "--single-transaction", "--exit-on-error",
                        "--dbname", "envmonitor_test", str(archive))
        with isolated_engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "20261205_02"
            assert_preserved(connection)
        migrate(isolated_engine, "test")
        with isolated_engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == M1_REVISION
            assert_preserved(connection)
    finally:
        archive.unlink(missing_ok=True)



def test_sample_receipts_recognition_history_and_protection(isolated_engine, tmp_path):
    migrate(isolated_engine, "test")
    password = secrets.token_urlsafe(18)
    with Session(isolated_engine) as db:
        initialize_admin(db, "m1c_virtual_admin", password)
        db.add(User(username="m1c_virtual_lab", password_hash=hasher.hash(password), role=Role.LAB))
        db.commit()

    def logged_in(username):
        client = TestClient(create_app(tmp_path, profile="test", engine=isolated_engine), base_url=BASE_URL)
        assert client.post("/api/v1/auth/login", headers=ORIGIN,
                           json={"username": username, "password": password}).status_code == 200
        return client

    admin, lab = logged_in("m1c_virtual_admin"), logged_in("m1c_virtual_lab")
    base = "/api/v1"

    def write(method, path, data=None, client=lab):
        return client.request(method, base + path, headers=ORIGIN, json=data)

    def create(path, data, client=lab):
        response = write("POST", path, data, client)
        assert response.status_code == 201, response.json()
        return response.json()

    def confirmed_receipt(path, data):
        response = write("POST", path.removesuffix("/receipts") + "/preview", {"samples": data["samples"]})
        assert response.status_code == 200
        return {**data, "preview_tokens": [row["preview_token"] for row in response.json()]}

    series = create("/reference/series", {"name": "虚拟长期系列"}, admin)
    project_data = {"name": "虚拟例行监测", "series_id": series["id"], "business_year": 2026,
                    "period_type": "月度", "period_month": 12, "business_type": "例行监测",
                    "expected_bottles": 1, "notified_on": "2026-12-01"}
    project = create("/projects", project_data)
    project_path = "/projects/" + project["id"]
    separate = create("/projects", {"name": "虚拟采测分离", "business_type": "采测分离"})
    other = create("/projects", {"name": "虚拟分期项目", "series_id": series["id"],
                                 "business_year": 2027, "period_type": "季度", "period_quarter": 1})
    assert [row["id"] for row in lab.get(base + "/projects", params={
        "business_year": 2026, "period_month": 12, "series_id": series["id"], "business_type": "例行监测",
    }).json()] == [project["id"]]
    assert lab.get(base + "/projects", params={"period_quarter": 1}).json()[0]["id"] == other["id"]
    assert write("DELETE", "/reference/series/" + series["id"], client=admin).status_code == 409
    assert write("PUT", "/reference/series/" + series["id"], {"name": "虚拟不同业务"}, admin).status_code == 409

    river = create("/reference/sites", {"name": "虚拟河点", "category": "地表水", "code": "01"}, admin)
    longer = create("/reference/sites", {"name": "虚拟长代码点", "category": "地表水", "code": "010"}, admin)
    variant = create("/reference/sites", {"name": "虚拟带后缀点", "category": "地表水", "code": "01-01"}, admin)
    ground = create("/reference/sites", {"name": "虚拟井", "category": "地下水", "code": "01"}, admin)
    waste = create("/reference/sites", {"name": "虚拟排放点", "category": "污水", "code": "01"}, admin)
    inactive = create("/reference/sites", {"name": "虚拟停用点", "category": "地表水", "code": "02"}, admin)
    assert write("PATCH", f"/reference/sites/{inactive['id']}/status", {"active": False}, admin).status_code == 200

    def preview(project_id, *codes):
        response = write("POST", f"/samples/projects/{project_id}/preview", {
            "samples": [{"original_code": code} for code in codes],
        })
        assert response.status_code == 200
        return response.json()

    first, long, ambiguous, dx, fs, wt, bad_month, stopped, unknown, exponent = preview(
        project["id"], "202612db01", "202612DB010", "202612DB01-01", "202612DX01", "202612FS01",
        "202612WT01-01", "202613DB01", "202612DB02", "0001", "1.2E+19",
    )
    assert [row["actual_site_id"] for row in (first, long, dx, fs)] == [river["id"], longer["id"], ground["id"], waste["id"]]
    assert ambiguous["actual_site_id"] is None and "多种解释" in ambiguous["status"]
    assert wt["marker"] == "WT" and wt["suffix"] == "-01" and wt["actual_category"] == "" and wt["actual_site_id"] is None
    assert "月份无效" in bad_month["status"] and "停用" in stopped["status"]
    assert unknown["actual_category"] == "" and "科学计数法" in exponent["status"]
    assert preview(project["id"], "202612DB01-X")[0]["suffix"] == "-X"
    digits = "00001234567890123456"
    assert preview(project["id"], digits)[0]["actual_category"] == ""
    surface, separate_dx, short_number = preview(separate["id"], digits, "202612DX01", "12345")
    assert (surface["actual_category"], separate_dx["actual_category"], short_number["actual_category"]) == ("地表水", "地下水", "")
    assert not surface["actual_site_id"] and not separate_dx["year_month"] and separate_dx["actual_site_id"] is None
    assert write("DELETE", "/reference/sites/" + variant["id"], client=admin).status_code == 204

    paste = write("POST", "/samples" + project_path + "/paste", {"text": digits + "\n0001"})
    assert paste.json() == [{"original_code": digits}, {"original_code": "0001"}]
    extended = write("POST", "/samples" + project_path + "/paste", {
        "text": "原始瓶身编号\t点位代码\t采样日期\t拟检指标\n虚拟瓶\tFS01\t2026-12-04\t氨氮",
    })
    assert extended.status_code == 200 and extended.json()[0]["site_id"] == waste["id"]
    assert write("POST", "/samples" + project_path + "/paste", {"text": "原始瓶身编号\t未知列\n虚拟瓶\t值"}).status_code == 422

    indicator = create("/reference/indicators", {"name": "虚拟指标"}, admin)
    bottle = create("/reference/bottles", {"name": "虚拟分瓶", "indicator_ids": [indicator["id"]]}, admin)
    receiver = admin.get(base + "/samples/receivers").json()
    receiver_id = next(person["id"] for person in receiver if person["name"] == "m1c_virtual_admin")
    sample = {"original_code": "202612DB01", "bottle_id": bottle["id"], "indicator_ids": [indicator["id"]]}
    batch = {"request_id": str(uuid4()), "received_at": "2026-12-05T08:00:00+08:00", "receiver_id": receiver_id,
             "samples": [sample, sample], "checklist_status": "未收到"}
    receipts = "/samples" + project_path + "/receipts"
    assert write("POST", receipts, batch).status_code == 409
    confirmed = confirmed_receipt(receipts, {**batch, "confirm_duplicates": True})
    assert write("POST", receipts, {**confirmed, "confirm_duplicates": False}).status_code == 409
    retry_client = logged_in("m1c_virtual_lab")
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(create, receipts, confirmed, client) for client in (lab, retry_client)]
        result, replayed = (attempt.result(timeout=12) for attempt in attempts)
    assert replayed == result
    assert write("POST", receipts, {**confirmed, "notes": "虚拟内容变化"}).status_code == 409
    rows = lab.get(base + "/samples", params={"project_id": project["id"]}).json()["rows"]
    assert len({row["id"] for row in rows}) == 2
    assert all(row["receiver_id"] == receiver_id and row["recorded_by"] != receiver_id for row in rows)
    assert all(row["site_snapshot"]["name"] == "虚拟河点" and row["status"] == "已接收" for row in rows)
    assert lab.get(base + project_path).json()["received_count"] == 2
    assert write("PATCH", "/samples/receipts/" + result["receipt_id"] + "/checklist", {"checklist_status": "已核对"}).status_code == 200
    assert lab.get(base + "/samples/" + rows[0]["id"]).json()["checklist_status"] == "已核对"
    second_batch = create(receipts, confirmed_receipt(receipts, {
        "request_id": str(uuid4()), "samples": [{"original_code": digits}],
    }))
    assert second_batch["receipt_id"] != result["receipt_id"]
    assert lab.get(base + project_path).json()["pending_count"] == 3

    cross_path = "/samples/projects/" + other["id"] + "/receipts"
    cross = create(cross_path, confirmed_receipt(cross_path, {
        "request_id": str(uuid4()), "confirm_duplicates": True, "samples": [sample],
    }))
    assert cross["receipt_id"]
    batches_path = base + "/samples" + project_path + "/batches"
    assert lab.get(batches_path).json()["total"] == 2
    matching_batch = lab.get(batches_path, params={"receipt_id": result["receipt_id"]}).json()
    assert matching_batch["total"] == 1 and matching_batch["rows"][0]["id"] == result["receipt_id"]
    assert lab.get(batches_path, params={"receipt_id": cross["receipt_id"]}).json() == {"total": 0, "rows": []}
    assert "其他项目" in preview(project["id"], sample["original_code"])[0]["duplicates"][-1]
    assert lab.get(base + "/samples", params={"site_id": river["id"]}).json()["total"] == 3
    assert lab.get(base + "/samples", params={"site_id": river["id"], "series_id": series["id"], "business_year": 2027}).json()["total"] == 1
    assert lab.get(base + "/samples", params={"unlinked": True, "search": digits}).json()["rows"][0]["original_code"] == digits

    invalid_batch = confirmed_receipt(receipts, {"request_id": str(uuid4()), "samples": [
        {"original_code": "虚拟待回滚瓶"}, {"original_code": "虚拟错误瓶", "category": "地表水", "site_id": river["id"]},
    ]})
    invalid_batch["samples"][1]["category"] = "污水"
    assert write("POST", receipts, invalid_batch).status_code == 409
    assert lab.get(base + "/samples", params={"search": "虚拟待回滚瓶"}).json()["total"] == 0
    invalid_combo = confirmed_receipt(receipts, {
        "request_id": str(uuid4()), "samples": [{"original_code": "虚拟停用冲突", "bottle_id": bottle["id"]}],
    })
    assert write("PATCH", f"/reference/indicators/{indicator['id']}/status", {"active": False}, admin).status_code == 200
    conflict = write("POST", receipts, invalid_combo)
    assert conflict.status_code == 409 and "停用指标" in conflict.json()["detail"]
    assert write("DELETE", "/reference/bottles/" + bottle["id"], client=admin).status_code == 409

    site_path = "/reference/sites/" + river["id"]
    assert write("DELETE", site_path, client=admin).status_code == 409
    site_edit = {"name": "虚拟河点更正", "category": "地表水", "code": "01"}
    assert write("PUT", site_path, site_edit, admin).status_code == 409
    assert write("PUT", site_path, {**site_edit, "code": "9", "correction_reason": "虚拟说明"}, admin).status_code == 409
    assert write("PUT", site_path, {**site_edit, "correction_reason": "虚拟名称录入纠错"}, admin).status_code == 200

    sample_path = "/samples/" + rows[0]["id"]
    corrected = write("PUT", sample_path, {
        **sample, "site_id": river["id"], "category": "地表水", "auto_match": False, "reviewed": True,
        "notes": "虚拟纠错备注", "reason": "虚拟补记",
    })
    assert corrected.status_code == 200
    assert corrected.json()["site_snapshot"]["name"] == "虚拟河点"
    assert write("PATCH", sample_path + "/cancel", {"reason": "虚拟重复登记"}).status_code == 200
    assert lab.get(base + sample_path).json()["cancel_reason"] == "虚拟重复登记"
    assert write("DELETE", sample_path).status_code == 405
    with Session(isolated_engine) as db:
        entries = db.scalars(select(ReferenceChange).where(ReferenceChange.record_id == UUID(rows[0]["id"]))
                             .order_by(ReferenceChange.changed_at)).all()
        assert [entry.action for entry in entries] == ["receive", "edit", "cancel"]
        assert entries[1].changes["reason"]["to"] == "虚拟补记"



@pytest.fixture
def r06_admin(isolated_engine, tmp_path):
    migrate(isolated_engine, "test")
    password = secrets.token_urlsafe(18)
    with Session(isolated_engine) as db:
        initialize_admin(db, "r06_virtual_admin", password)
    client = TestClient(create_app(tmp_path, profile="test", engine=isolated_engine), base_url=BASE_URL)
    assert client.post("/api/v1/auth/login", headers=ORIGIN,
                       json={"username": "r06_virtual_admin", "password": password}).status_code == 200
    return client


def test_receipt_rejects_changed_preview_and_replays_success(isolated_engine, r06_admin):
    client = r06_admin
    project = client.post("/api/v1/projects", headers=ORIGIN, json={"name": "虚拟预览核对项目"}).json()
    prefix = f"/api/v1/samples/projects/{project['id']}"

    def create_site(code):
        response = client.post("/api/v1/reference/sites", headers=ORIGIN,
                               json={"name": f"虚拟点位{code}", "category": "地表水", "code": code})
        assert response.status_code == 201
        return response.json()["id"]

    def enabled(site_id, active):
        assert client.patch(f"/api/v1/reference/sites/{site_id}/status", headers=ORIGIN,
                            json={"active": active}).status_code == 200

    def prepare(*rows, request_id=None):
        response = client.post(prefix + "/preview", headers=ORIGIN, json={"samples": rows})
        assert response.status_code == 200
        previews = response.json()
        return {"request_id": request_id or str(uuid4()), "samples": rows,
                "preview_tokens": [row["preview_token"] for row in previews]}, previews

    def assert_changed(batch, expected_count):
        receipt = client.post(prefix + "/receipts", headers=ORIGIN, json=batch)
        assert receipt.status_code == 409 and "重新预览" in receipt.json()["detail"]
        assert client.get("/api/v1/samples").json()["total"] == expected_count
        with isolated_engine.connect() as connection:
            assert not connection.scalar(text("SELECT EXISTS (SELECT 1 FROM sample_receipts WHERE id = :id)"),
                                         {"id": UUID(batch["request_id"])})

    point_id = create_site("01")
    batch, preview = prepare({"original_code": "虚拟未识别"}, {"original_code": "202612DB01"})
    assert preview[1]["actual_site_id"] == point_id
    enabled(point_id, False)
    assert_changed(batch, 0)
    with isolated_engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM reference_changes WHERE action = 'receive'")) == 0
    enabled(point_id, True)

    manual, _ = prepare({"original_code": "虚拟手动编号", "site_id": point_id, "auto_match": False})
    assert client.put(f"/api/v1/reference/sites/{point_id}", headers=ORIGIN, json={
        "name": "虚拟新代码点位", "category": "地表水", "code": "02",
    }).status_code == 200
    assert_changed(manual, 0)

    unmatched, first = prepare({"original_code": "202612DB09"})
    assert first[0]["actual_site_id"] is None
    added = create_site("09")
    assert_changed(unmatched, 0)
    updated, newer = prepare(*unmatched["samples"], request_id=unmatched["request_id"])
    assert newer[0]["actual_site_id"] == added
    registered = client.post(prefix + "/receipts", headers=ORIGIN, json=updated)
    assert registered.status_code == 201
    assert client.get("/api/v1/samples").json()["rows"][0]["site_id"] == added

    enabled(added, False)
    replay = client.post(prefix + "/receipts", headers=ORIGIN, json=updated)
    assert replay.status_code == 201 and replay.json() == registered.json()
    assert client.get("/api/v1/samples").json()["total"] == 1

    other, outcome = prepare({"original_code": "202612DB02", "blind": True},
                             {"original_code": "202612DB002", "auto_match": False, "category": "地表水"})
    assert all(row["actual_site_id"] is None for row in outcome)
    assert client.post(prefix + "/receipts", headers=ORIGIN, json=other).status_code == 201


def test_groundwater_targets_preserve_legacy_and_use_existing_fields(r06_admin):
    client = r06_admin
    base = "/api/v1/reference"
    grounds = client.get(base + "/water-categories").json()["groundwater_targets"]
    assert grounds == ["Ⅰ类", "Ⅱ类", "Ⅲ类", "Ⅳ类", "Ⅴ类", "待确认"]
    old = {"name": "虚拟地下水点", "category": "地下水", "code": "001",
           "evaluation_basis": "GB/T 14848—2017 地下水质量标准", "quality_target": "虚拟历史目标表述"}
    created = client.post(base + "/sites", headers=ORIGIN, json=old)
    assert created.status_code == 201
    site = base + "/sites/" + created.json()["id"]
    assert client.put(site, headers=ORIGIN, json={**old, "notes": "虚拟补记"}).status_code == 200
    assert client.get(site).json()["quality_target"] == old["quality_target"]

    extended = {"text": "水样类别\t点位编号\t点位名称\t评价标准或依据\t水质目标或排放级别\n"
                        "地下水\t002\t虚拟标准点\tGB/T 14848—2017 地下水质量标准\tⅡ类\n"
                        "地下水\t003\t虚拟特殊点\t虚拟其他依据\t虚拟特殊目标"}
    preview = client.post(base + "/sites/import/preview", headers=ORIGIN, json=extended).json()
    assert [row["quality_target"] for row in preview] == ["Ⅱ类", "虚拟特殊目标"]
    assert all(not row["errors"] for row in preview)
    assert client.post(base + "/sites/import", headers=ORIGIN, json=extended).json() == {"created": 2}
    assert client.post(base + "/sites", headers=ORIGIN, json={
        **old, "category": "地表水",
    }).status_code == 422
    assert client.post(base + "/sites", headers=ORIGIN, json={
        **old, "category": "污水", "evaluation_basis": "虚拟排放标准", "quality_target": "虚拟排放级别",
    }).status_code == 201


def test_business_guard_blocks_invalid_database_before_ordinary_writes(isolated_engine, tmp_path):
    client = TestClient(create_app(tmp_path, profile="test", engine=isolated_engine), base_url=BASE_URL)
    payload = {"username": "virtual", "password": "virtual"}

    def blocked(code, protected=client):
        login = protected.post("/api/v1/auth/login", headers=ORIGIN, json=payload)
        assert login.status_code == 503
        assert login.json()["code"] == code
        assert set(login.json()) == {"code", "detail"}
        protected.cookies.set("envmonitor_test_session" if protected is client else "envmonitor_session", "virtual")
        guarded = protected.get("/api/v1/reference/indicators")
        assert guarded.json()["code"] == code
        assert protected.get("/api/v1/health").status_code == 200

    blocked("uninitialized")
    migrate(isolated_engine, "test")
    wrong_profile = TestClient(create_app(tmp_path, profile="dev", engine=isolated_engine), base_url=BASE_URL)
    blocked("wrong_target", wrong_profile)
    for version in ("20261204_01", PRE_UI03, "20261205_02", "20261205_03", "20990101_99"):
        with isolated_engine.begin() as connection:
            connection.execute(text("UPDATE alembic_version SET version_num = :version"), {"version": version})
        blocked("version_mismatch")
    with isolated_engine.begin() as connection:
        connection.execute(text("UPDATE alembic_version SET version_num = :version"), {"version": M1_REVISION})
        connection.execute(text("ALTER TABLE equipment DROP COLUMN serial_no"))
    blocked("invalid_structure")


def test_reference_catalog_profile_and_atomic_import(isolated_engine, tmp_path):
    migrate(isolated_engine, "test")
    password = secrets.token_urlsafe(18)
    with Session(isolated_engine) as db:
        initialize_admin(db, "catalog_admin", password)
        db.add(User(username="catalog_lab", password_hash=hasher.hash(password), role=Role.LAB))
        db.commit()

    def sign_in(username):
        client = TestClient(create_app(tmp_path, profile="test", engine=isolated_engine), base_url=BASE_URL)
        assert client.post("/api/v1/auth/login", headers=ORIGIN,
                           json={"username": username, "password": password}).status_code == 200
        return client

    admin, lab = sign_in("catalog_admin"), sign_in("catalog_lab")
    base = "/api/v1/reference"
    profile_path = "/api/v1/auth/profile"

    def post(resource, values, client=admin):
        return client.post(f"{base}/{resource}", headers=ORIGIN, json=values)

    def edit(resource, record, values):
        return admin.put(f"{base}/{resource}/{record['id']}", headers=ORIGIN, json=values)

    def status(resource, record, active):
        return admin.patch(f"{base}/{resource}/{record['id']}/status", headers=ORIGIN, json={"active": active})

    ammonia = next(row for row in lab.get(base + "/indicators").json() if row["name"] == "氨氮")
    initial = lab.get(base + "/methods").json()
    assert [(row["standard_no"], row["version"], row["sample_categories"]) for row in initial] == [
        ("HJ 535—2009", "2009", ["地表水", "地下水", "污水"])
    ]
    assert post("departments", {"name": "虚拟科室"}, lab).status_code == 403
    assert admin.post(base + "/departments", json={"name": "虚拟科室"}).status_code == 403
    department = post("departments", {"name": "虚拟科室"}).json()
    assert edit("departments", department, {"name": "虚拟科室调整"}).status_code == 200
    profile = {"full_name": "虚拟实验员", "personnel_no": "001", "department_id": department["id"],
               "position": "虚拟岗位", "favorite_indicator_ids": [ammonia["id"]]}
    for extra in ({"role": "admin"}, {"user_id": department["id"]}, {"username": "catalog_admin"}):
        assert lab.put(profile_path, headers=ORIGIN, json={**profile, **extra}).status_code == 422
    assert lab.put(profile_path, headers=ORIGIN, json=profile).json() == profile
    assert lab.get("/api/v1/auth/me").json()["role"] == "lab"
    assert admin.get(profile_path).json()["full_name"] == ""
    assert status("departments", department, False).status_code == 200
    assert admin.put(profile_path, headers=ORIGIN, json=profile).status_code == 422
    assert lab.put(profile_path, headers=ORIGIN, json=profile).status_code == 200
    assert lab.post("/api/v1/auth/logout", headers=ORIGIN).status_code == 204
    lab = sign_in("catalog_lab")
    assert lab.get(profile_path).json() == profile

    surface = {"name": "虚拟点位甲", "code": "01", "category": "地表水"}
    assert post("sites", {**surface, "code": 1}).status_code == 422
    site = post("sites", surface).json()
    assert post("sites", {**surface, "category": "地下水"}).status_code == 201
    assert post("sites", {**surface, "code": "1"}).status_code == 201
    assert post("sites", {**surface, "code": " 01 "}).status_code == 409
    assert edit("sites", site, {**surface, "name": "虚拟点位甲调整"}).status_code == 200
    assert status("sites", site, False).status_code == 200
    assert lab.get(base + "/sites", params={"category": "地表水", "active": False}).json()[0]["code"] == "01"

    import_path = "sites/import"
    bad = {"text": "水样类别\t点位编号\t点位名称\n地表水\t01\t冲突\n雨水\t02\t错误\n地下水\t003\t重复\n地下水\t003\t重复\n错误行"}
    preview = post(import_path + "/preview", bad).json()
    assert [row["line"] for row in preview] == [2, 3, 4, 5, 6]
    assert all(row["errors"] for row in preview)
    assert post(import_path, bad).status_code == 409
    good = {"text": "地表水\t004\t虚拟点位乙\n地下水\t004\t虚拟点位丙"}
    assert post(import_path + "/preview", good).json()[0]["code"] == "004"
    assert post("sites", {"name": "并发新增", "code": "004", "category": "地下水"}).status_code == 201
    assert post(import_path, good).status_code == 409
    assert all(row["category"] == "地下水" for row in lab.get(base + "/sites", params={"search": "004"}).json())
    assert post(import_path, {"text": "地表水\t005\t批量新增"}).json() == {"created": 1}

    indicator = post("indicators", {"name": "虚拟指标"}).json()
    assert edit("indicators", indicator, {"name": "虚拟指标调整"}).status_code == 200
    method = {"name": "虚拟测试方法", "indicator_id": indicator["id"], "standard_no": "虚拟标准", "version": "A"}
    first = post("methods", method).json()
    second = post("methods", {**method, "version": "B"}).json()
    assert first["id"] != second["id"]
    assert post("methods", method).status_code == 409
    assert edit("methods", first, {**method, "version": "B", "confirm_identity_correction": True}).status_code == 409
    assert edit("methods", first, {**method, "notes": "虚拟方法备注", "sample_categories": ["地表水"]}).status_code == 200
    assert status("methods", first, False).status_code == 200

    combo = {"name": "虚拟分瓶组合", "indicator_ids": [ammonia["id"], indicator["id"]]}
    bottle = post("bottles", combo).json()
    assert edit("bottles", bottle, {**combo, "indicator_ids": [indicator["id"], indicator["id"]]}).status_code == 422
    assert edit("bottles", bottle, {**combo, "indicator_ids": [indicator["id"]]}).status_code == 200
    assert status("bottles", bottle, False).status_code == 200
    assert status("indicators", indicator, False).status_code == 200
    assert post("bottles", {**combo, "name": "新的虚拟组合"}).status_code == 422
    assert post("bottles/apply-templates", {}).json() == {"created": 10, "skipped": 0}
    seeded = next(row for row in lab.get(base + "/bottles").json() if row["name"] == "总磷单瓶")
    assert edit("bottles", seeded, {"name": "自定义虚拟组合", "indicator_ids": [ammonia["id"]]}).status_code == 200
    assert post("bottles/apply-templates", {}).json() == {"created": 0, "skipped": 10}
    assert lab.get(base + "/bottles", params={"search": "自定义"}).json()[0]["id"] == seeded["id"]

    device = {"name": "虚拟仪器", "code": "001", "model": "V1850", "category": "分光光度计"}
    one = post("equipment", device).json()
    assert post("equipment", {**device, "code": "002"}).status_code == 201
    assert post("equipment", device).status_code == 409
    assert edit("equipment", one, {**device, "location": "虚拟位置"}).status_code == 200
    assert status("equipment", one, False).status_code == 200
    assert lab.get(base + "/equipment", params={"search": "V1850", "active": True}).json()[0]["code"] == "002"
    with isolated_engine.begin() as connection:
        connection.execute(text("ALTER TABLE reference_changes ADD CHECK (action <> 'import') NOT VALID"))
    assert post(import_path, {"text": "地表水\t006\t审计失败行"}).status_code == 503
    assert lab.get(base + "/sites", params={"search": "006"}).json() == []
    with Session(isolated_engine) as db:
        assert db.scalar(select(ReferenceChange).where(ReferenceChange.resource == "profile")).changes["full_name"]["to"] == "已修改"
        changes = db.scalars(select(ReferenceChange).where(ReferenceChange.record_id == UUID(one["id"]))
                             .order_by(ReferenceChange.changed_at)).all()
        assert [change.action for change in changes] == ["create", "edit", "status"]
        assert changes[-1].changes == {"active": {"from": True, "to": False}}



def test_legacy_site_headers_keep_optional_notes_and_extended_headers_stay_strict(isolated_engine, tmp_path):
    migrate(isolated_engine, "test")
    password = secrets.token_urlsafe(18)
    with Session(isolated_engine) as db:
        initialize_admin(db, "site_import_admin", password)

    client = TestClient(create_app(tmp_path, profile="test", engine=isolated_engine), base_url=BASE_URL)
    assert client.post("/api/v1/auth/login", headers=ORIGIN,
                       json={"username": "site_import_admin", "password": password}).status_code == 200
    path = "/api/v1/reference/sites/import"
    legacy_columns = "水样类别\t点位编号\t点位名称"

    for index, header in enumerate(("", legacy_columns + "\n", legacy_columns + "\t备注\n")):
        codes = [f"0{index}{suffix}" for suffix in range(1, 4)]
        pasted = {"text": header + "\n".join((
            f"地表水\t{codes[0]}\t虚拟无备注",
            f"地表水\t{codes[1]}\t虚拟有备注\t原版备注",
            f"地表水\t{codes[2]}\t虚拟空备注\t",
        ))}
        preview = client.post(path + "/preview", headers=ORIGIN, json=pasted)
        assert preview.status_code == 200
        rows = preview.json()
        start = 2 if header else 1
        assert [row["line"] for row in rows] == list(range(start, start + 3))
        assert [row["code"] for row in rows] == codes
        assert [row["notes"] for row in rows] == ["", "原版备注", ""]
        assert all(row["region"] == "" and not row["errors"] for row in rows)
        assert client.post(path, headers=ORIGIN, json=pasted).json() == {"created": 3}

    sites = "/api/v1/reference/sites"
    records = {row["code"]: row for row in client.get(sites).json()}
    assert len(records) == 9
    assert all(records[f"0{index}2"]["notes"] == "原版备注" for index in range(3))
    assert all(not row["region"] for row in records.values())

    extended = "点位名称\t水样类别\t点位编号\t所属地区\t备注"
    bad_batch = {"text": extended + "\n" + "\n".join((
        "虚拟合法行\t污水\t0100\t虚拟地区\t扩展备注",
        "虚拟少列\t污水\t0101\t虚拟地区",
        "虚拟多列\t污水\t0102\t虚拟地区\t扩展备注\t多余值",
    ))}
    preview = client.post(path + "/preview", headers=ORIGIN, json=bad_batch)
    assert preview.status_code == 200
    first, short, long = preview.json()
    assert first["notes"] == "扩展备注" and first["region"] == "虚拟地区" and not first["errors"]
    assert all(row["errors"] == ["列数须与表头一致，空列也请保留。"] for row in (short, long))
    assert client.post(path, headers=ORIGIN, json=bad_batch).status_code == 409
    assert client.get(sites, params={"category": "污水"}).json() == []

    for invalid_header in (
        legacy_columns + "\t未知列", legacy_columns + "\t所属地区\t所属地区", "点位编号\t点位名称\t所属地区",
    ):
        invalid = {"text": invalid_header + "\n污水\t0103\t虚拟无效表头\t虚拟地区"}
        assert client.post(path + "/preview", headers=ORIGIN, json=invalid).status_code == 422


def test_bottle_templates_validate_new_associations_atomically(isolated_engine, tmp_path):
    migrate(isolated_engine, "test")
    password = secrets.token_urlsafe(18)
    with Session(isolated_engine) as db:
        initialize_admin(db, "template_admin", password)

    client = TestClient(create_app(tmp_path, profile="test", engine=isolated_engine), base_url=BASE_URL)
    assert client.post("/api/v1/auth/login", headers=ORIGIN,
                       json={"username": "template_admin", "password": password}).status_code == 200
    base = "/api/v1/reference"
    indicators = {row["name"]: row["id"] for row in client.get(base + "/indicators").json()}
    custom = client.post(base + "/bottles", headers=ORIGIN, json={
        "name": "总磷单瓶", "notes": "虚拟自定义配置", "indicator_ids": [indicators["氨氮"]],
    })
    assert custom.status_code == 201
    custom_id = custom.json()["id"]
    assert client.patch(f"{base}/bottles/{custom_id}/status", headers=ORIGIN, json={"active": False}).status_code == 200

    def catalog_snapshot():
        with isolated_engine.connect() as connection:
            associations = connection.execute(select(bottle_indicators).order_by(
                bottle_indicators.c.combination_id, bottle_indicators.c.indicator_id
            )).all()
            audit_ids = connection.scalars(select(ReferenceChange.id).where(
                ReferenceChange.resource == "bottles"
            ).order_by(ReferenceChange.id)).all()
        return client.get(base + "/bottles").json(), associations, audit_ids

    def apply_templates():
        return client.post(base + "/bottles/apply-templates", headers=ORIGIN)

    # A conflict on the last template must roll back otherwise valid earlier inserts, links and audits.
    original = catalog_snapshot()
    label = "溶解性总固体"
    indicator_id = UUID(indicators[label])
    indicator_path = f"{base}/indicators/{indicator_id}"

    def assert_rejected(reason):
        response = apply_templates()
        assert response.status_code == 409
        detail = response.json()["detail"]
        assert f"默认指标「{label}」{reason}" in detail
        assert "本次未新增任何分瓶组合" in detail
        assert "指标目录" in detail
        assert catalog_snapshot() == original

    assert client.put(indicator_path, headers=ORIGIN, json={"name": "虚拟更名指标"}).status_code == 200
    replacement = client.post(base + "/indicators", headers=ORIGIN, json={"name": label})
    assert replacement.status_code == 201
    assert_rejected("已更名为「虚拟更名指标」")

    with Session(isolated_engine) as db:
        db.delete(db.get(Indicator, indicator_id))
        db.commit()
    assert_rejected("缺失")

    with Session(isolated_engine) as db:
        db.get(Indicator, UUID(replacement.json()["id"])).name = "虚拟同名替代项"
        db.flush()
        db.add(Indicator(id=indicator_id, name=label, active=False))
        db.commit()
    assert_rejected("已停用")

    assert client.patch(indicator_path + "/status", headers=ORIGIN, json={"active": True}).status_code == 200
    assert apply_templates().json() == {"created": 9, "skipped": 1}
    current = client.get(base + "/bottles").json()
    assert next(row for row in current if row["id"] == custom_id) == original[0][0]
    new = next(row for row in current if row["name"] == f"{label}单瓶")
    assert new["indicator_ids"] == [str(indicator_id)]
    new_path = f"{base}/bottles/{new['id']}"
    protected = client.delete(new_path, headers=ORIGIN)
    assert protected.status_code == 409
    assert "系统模板" in protected.json()["detail"] and "停用" in protected.json()["detail"]
    assert client.put(new_path, headers=ORIGIN, json={
        "name": "虚拟已应用组合", "indicator_ids": [indicators["氨氮"]],
    }).status_code == 200
    assert client.patch(new_path + "/status", headers=ORIGIN, json={"active": False}).status_code == 200
    assert client.delete(new_path, headers=ORIGIN).status_code == 409
    assert client.put(indicator_path, headers=ORIGIN, json={"name": "虚拟再次更名"}).status_code == 200
    before_retry = catalog_snapshot()
    assert apply_templates().json() == {"created": 0, "skipped": 10}
    assert catalog_snapshot() == before_retry
    retained = client.get(new_path).json()
    assert retained["name"] == "虚拟已应用组合" and retained["active"] is False
    # A custom combination with the original template name still has its own ID.
    custom_path = f"{base}/bottles/{custom_id}"
    assert client.delete(custom_path, headers=ORIGIN).status_code == 204
    assert client.get(custom_path).status_code == 404
    assert client.get(new_path).json() == retained



def test_ui03_reference_workflows(isolated_engine, tmp_path):
    migrate(isolated_engine, "test")
    password = secrets.token_urlsafe(18)
    with Session(isolated_engine) as db:
        initialize_admin(db, "ui03_admin", password)
        db.add(User(username="ui03_lab", password_hash=hasher.hash(password), role=Role.LAB))
        db.commit()

    def client_for(username):
        client = TestClient(create_app(tmp_path, profile="test", engine=isolated_engine), base_url=BASE_URL)
        assert client.post("/api/v1/auth/login", headers=ORIGIN,
                           json={"username": username, "password": password}).status_code == 200
        return client

    admin, lab = client_for("ui03_admin"), client_for("ui03_lab")
    base = "/api/v1/reference/"
    profile = "/api/v1/auth/profile"

    def write(method, path, data=None, client=admin):
        return client.request(method, base + path, headers=ORIGIN, json=data)

    def create(resource, values):
        response = write("POST", resource, values)
        assert response.status_code == 201, response.json()
        return response.json()

    options = lab.get(base + "water-categories").json()
    assert options["codes"] == {"地表水": "DB", "地下水": "DX", "污水": "FS"}
    for category, prefix in options["codes"].items():
        row = create("sites", {"name": f"虚拟{category}点", "category": category, "code": "01",
                               "region": "虚拟区", "quality_target": "Ⅰ类" if prefix == "DB" else "虚拟限值组"})
        assert row["display_code"] == prefix + "01"
        rows = lab.get(base + "sites", params={"search": prefix.lower() + "01", "category": category}).json()
        assert [item["id"] for item in rows] == [row["id"]]
    assert len(lab.get(base + "sites", params={"search": "虚拟区"}).json()) == 3
    surface = lab.get(base + "sites", params={"search": "DB01"}).json()[0]
    assert write("POST", "sites", {"name": "虚拟无效", "category": "地表水", "code": "02",
                                   "quality_target": "虚拟一级"}).status_code == 422
    assert write("POST", "sites", {"name": "虚拟无效", "category": "FS", "code": "02"}).status_code == 422
    site_path = "sites/" + surface["id"]
    moved = {"name": surface["name"], "category": "污水", "code": "002", "quality_target": "虚拟排放级别"}
    assert write("PUT", site_path, moved).status_code == 409
    assert write("PUT", site_path, {**moved, "confirm_evaluation_change": True}).json()["display_code"] == "FS002"
    assert write("PUT", site_path, {**moved, "category": "地下水", "quality_target": ""}).json()["quality_target"] == ""
    with pytest.raises(IntegrityError), isolated_engine.begin() as connection:
        connection.execute(text("UPDATE monitoring_sites SET category = '地表水', quality_target = 'invalid'"))

    old = {"text": "污水\t003\t虚拟旧格式\t旧格式备注"}
    assert write("POST", "sites/import", old).json() == {"created": 1}
    extended = {"text": "点位名称\t水样类别\t点位编号\t所属地区\t所属水体或监测对象\t具体位置\t评价标准或依据\t水质目标或排放级别\t备注\n"
                        "虚拟扩展\t污水\t0004\t虚拟片区\t虚拟对象\t虚拟位置\t虚拟依据\t虚拟限值\t扩展备注"}
    preview = write("POST", "sites/import/preview", extended).json()
    assert preview[0]["region"] == "虚拟片区" and not preview[0]["errors"]
    assert write("POST", "sites/import", extended).json() == {"created": 1}
    assert write("POST", "sites/import", extended).status_code == 409
    assert lab.get(base + "sites", params={"search": "FS003"}).json()[0]["notes"] == "旧格式备注"
    assert lab.get(base + "sites", params={"search": "FS0004"}).json()[0]["location"] == "虚拟位置"
    wrong = {"text": "水样类别\t点位编号\t点位名称\t水质目标或排放级别\n地表水\t09\t虚拟错误\t虚拟排放类别"}
    assert "Ⅰ至Ⅴ类" in write("POST", "sites/import/preview", wrong).json()[0]["errors"][0]

    seeded = lab.get(base + "methods").json()[0]
    details = lab.get(base + "methods/" + seeded["id"]).json()
    assert details["indicator_name"] == "氨氮" and "生活污水" in details["scope"]
    assert details["official_url"].startswith("https://www.mee.gov.cn/")
    assert write("DELETE", "methods/" + seeded["id"]).status_code == 409
    indicator = create("indicators", {"name": "虚拟待引用指标"})
    another = create("indicators", {"name": "虚拟常用指标"})
    indicator_path = "indicators/" + indicator["id"]
    assert write("DELETE", indicator_path, client=lab).status_code == 403
    assert write("POST", "indicators", {"name": "越权"}, client=lab).status_code == 403
    method = {"indicator_id": indicator["id"], "standard_no": "虚拟标准", "version": "1",
              "name": "虚拟待纠错方法", "sample_categories": ["地下水", "污水"]}
    assert write("POST", "methods", {**method, "official_url": "javascript:alert(1)"}).status_code == 422
    assert write("POST", "methods", {**method, "sample_categories": ["污水", "污水"]}).status_code == 422
    first = create("methods", method)
    with pytest.raises(IntegrityError), isolated_engine.begin() as connection:
        connection.execute(text("UPDATE method_versions SET sample_categories = ARRAY['虚拟未知类别']"))
    correction = {**method, "name": "虚拟已纠错方法", "standard_no": "虚拟标准更正"}
    assert write("PUT", "methods/" + first["id"], correction).status_code == 409
    updated = write("PUT", "methods/" + first["id"], {**correction, "confirm_identity_correction": True}).json()
    assert updated["id"] == first["id"] and updated["sample_categories"] == ["地下水", "污水"]
    second = create("methods", {**correction, "version": "2"})
    assert second["id"] != first["id"]
    assert lab.get(base + "indicators", params={"search": indicator["name"]}).json()[0]["method_count"] == 2
    for row in (indicator, another):
        response = lab.put(profile + "/favorite-indicators/" + row["id"], headers=ORIGIN, json={"active": True})
        assert response.json() == {"favorite": True}
    assert {row["id"] for row in lab.get(base + "indicators?favorites=true").json()} == {indicator["id"], another["id"]}
    assert admin.get(base + "indicators?favorites=true").json() == []
    combo = create("bottles", {"name": "虚拟待删除组合", "indicator_ids": [indicator["id"]]})
    assert "检测方法、分瓶组合、个人常用指标" in write("DELETE", indicator_path).json()["detail"]
    assert lab.put(profile + "/favorite-indicators/" + indicator["id"], headers=ORIGIN,
                   json={"active": False}).status_code == 200
    assert lab.get(profile).json()["favorite_indicator_ids"] == [another["id"]]
    seeded_id = details["indicator_id"]
    assert write("DELETE", "indicators/" + seeded_id).status_code == 409

    department = create("departments", {"name": "虚拟已引用科室"})
    user_profile = lab.get(profile).json()
    assert lab.put(profile, headers=ORIGIN, json={**user_profile, "department_id": department["id"]}).status_code == 200
    assert "人员资料" in write("DELETE", "departments/" + department["id"]).json()["detail"]
    assert lab.put(profile, headers=ORIGIN, json=user_profile).status_code == 200
    assert write("DELETE", "departments/" + department["id"]).status_code == 204

    equipment = create("equipment", {"name": "虚拟设备", "code": "01", "model": "V1850", "category": "虚拟类别甲"})
    create("equipment", {"name": "虚拟备用设备", "code": "02", "model": "V1850", "category": "虚拟类别乙"})
    assert write("PATCH", "equipment/" + equipment["id"] + "/status", {"active": False}).status_code == 200
    assert lab.get(base + "equipment", params={"category": "虚拟类别甲", "active": True}).json() == []
    assert set(lab.get(base + "equipment/categories").json()) == {"虚拟类别乙", "虚拟类别甲"}
    assert write("DELETE", "equipment/" + equipment["id"]).status_code == 204
    assert write("DELETE", site_path).status_code == 204

    combo_path = "bottles/" + combo["id"]
    with isolated_engine.begin() as connection:
        connection.execute(text("ALTER TABLE reference_changes ADD CONSTRAINT test_block_delete CHECK (action <> 'delete') NOT VALID"))
    assert write("DELETE", combo_path).status_code == 503
    assert lab.get(base + combo_path).json()["indicator_ids"] == [indicator["id"]]
    with isolated_engine.begin() as connection:
        connection.execute(text("ALTER TABLE reference_changes DROP CONSTRAINT test_block_delete"))
    assert write("DELETE", combo_path).status_code == 204
    assert lab.get(base + combo_path).status_code == 404
    for method_row in (first, second):
        assert write("DELETE", "methods/" + method_row["id"]).status_code == 204
    assert write("DELETE", indicator_path).status_code == 204
    with Session(isolated_engine) as db:
        changes = db.scalars(select(ReferenceChange).where(ReferenceChange.record_id == UUID(combo["id"]))
                             .order_by(ReferenceChange.changed_at)).all()
        assert [change.action for change in changes] == ["create", "delete"]
        assert changes[-1].changes["indicator_ids"] == {"from": [indicator["id"]], "to": None}
        assert changes[-1].changes["name"]["from"] == combo["name"]
        method_audit = db.scalar(select(ReferenceChange).where(
            ReferenceChange.record_id == UUID(first["id"]), ReferenceChange.action == "edit"
        ))
        assert method_audit.changes["standard_no"]["to"] == correction["standard_no"]



def test_ui03_upgrade_preserves_old_reference_data_and_restores_backup(isolated_engine, tmp_path):
    user, dept, indicator, combo, site, device, method_one, method_unknown, project = (uuid4() for _ in range(9))
    ids = {
        "user": user, "dept": dept, "indicator": indicator, "combo": combo, "site": site,
        "device": device, "method_one": method_one, "method_unknown": method_unknown, "project": project,
    }
    fixtures = {
        "departments": "INSERT INTO departments (id, name) VALUES (:dept, '虚拟科室')",
        "app_users": """INSERT INTO app_users (id,username,password_hash,role,full_name,department_id)
                         VALUES (:user,'virtual_ui03','虚拟摘要','admin','虚拟人员',:dept)""",
        "login_sessions": """INSERT INTO login_sessions (token_hash,user_id,expires_at)
                              VALUES ('虚拟摘要',:user, now() + interval '1 hour')""",
        "projects": """INSERT INTO projects (id,name,created_at,updated_at,created_by,updated_by)
                        VALUES (:project,'虚拟项目',now(),now(),:user,:user)""",
        "project_changes": """INSERT INTO project_changes (id,project_id,actor_id,changed_at,action,changes)
                               VALUES (:project,:project,:user,now(),'create','{}')""",
        "indicators": "INSERT INTO indicators (id,name) VALUES (:indicator,'虚拟指标')",
        "user_indicators": "INSERT INTO user_indicators VALUES (:user,:indicator)",
        "bottle_combinations": "INSERT INTO bottle_combinations (id,name,active) VALUES (:combo,'虚拟配置',false)",
        "bottle_indicators": "INSERT INTO bottle_indicators VALUES (:combo,:indicator)",
        "monitoring_sites": """INSERT INTO monitoring_sites (id,name,category,code,notes)
                                VALUES (:site,'虚拟点位','地下水','0001','保留的旧备注')""",
        "equipment": """INSERT INTO equipment (id,name,code,model,category,location)
                         VALUES (:device,'虚拟设备','0001','V1850','虚拟类别','虚拟旧位置')""",
        "reference_changes": """INSERT INTO reference_changes (id,resource,record_id,actor_id,changed_at,action,changes)
                                 VALUES (:site,'sites',:site,:user,now(),'create','{}')""",
        "method_versions": """INSERT INTO method_versions (id,name,indicator_id,standard_no,version,sample_category,notes)
                               VALUES (:method_one,'虚拟单类别方法',:indicator,'虚拟标准','1','地下水','虚拟已维护'),
                                      (:method_unknown,'虚拟未知方法',:indicator,'虚拟标准','2','','虚拟已维护')""",
    }

    def rows(connection, table):
        return connection.execute(text(f"SELECT * FROM {table} ORDER BY to_jsonb({table})::text")).mappings().all()

    def assert_original(connection, migrated):
        for table, original in before.items():
            current = [dict(row) for row in rows(connection, table)]
            if migrated and table == "method_versions":
                for row in current:
                    row["sample_category"] = next(iter(row["sample_categories"]), "")
            for row in current:
                for key in set(row) - set(original[0]):
                    row.pop(key)
            assert sorted(current, key=str) == sorted(original, key=str), table

    with isolated_engine.begin() as connection:
        config = migration_config()
        config.attributes["connection"] = connection
        command.upgrade(config, PRE_UI03)
        schema = connection.scalar(text("SELECT current_schema()"))
        for statement in fixtures.values():
            connection.execute(text(statement), ids)
        connection.execute(text("UPDATE method_versions SET sample_category = '地表水', notes = '保留人工维护' WHERE standard_no LIKE 'HJ%'"))
        before = {table: [dict(row) for row in rows(connection, table)] for table in fixtures}

    archive = tmp_path / "pre-ui03-virtual.dump"
    run_backup_tool(isolated_engine, "pg_dump", "--format=custom", "--schema", schema,
                    "--file", str(archive), "envmonitor_test")
    try:
        with isolated_engine.begin() as connection:
            connection.execute(text("ALTER TABLE method_versions ADD COLUMN scope integer"))
        with pytest.raises(ProgrammingError):
            migrate(isolated_engine, "test")
        with isolated_engine.begin() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == PRE_UI03
            assert "region" not in rows(connection, "monitoring_sites")[0]
            assert "sample_categories" not in rows(connection, "method_versions")[0]
            connection.execute(text("ALTER TABLE method_versions DROP COLUMN scope"))
            assert_original(connection, migrated=False)

        migrate(isolated_engine, "test")
        migrate(isolated_engine, "test")
        with isolated_engine.begin() as connection:
            assert_original(connection, migrated=True)
            upgraded = {row["id"]: row for row in rows(connection, "method_versions")}
            assert upgraded[method_one]["sample_categories"] == ["地下水"]
            assert upgraded[method_unknown]["sample_categories"] == []
            seeded = next(row for row in upgraded.values() if row["standard_no"].startswith("HJ"))
            assert seeded["sample_categories"] == ["地表水"]
            assert seeded["notes"] == "保留人工维护" and "工业废水" in seeded["scope"]
            assert rows(connection, "monitoring_sites")[0]["quality_target"] == ""
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == M1_REVISION
            assert schema.startswith("pytest_") and len(schema) == len("pytest_") + 32
            connection.execute(DropSchema(schema, cascade=True))

        run_backup_tool(isolated_engine, "pg_restore", "--single-transaction", "--exit-on-error",
                        "--dbname", "envmonitor_test", str(archive))
        with isolated_engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == PRE_UI03
            assert_original(connection, migrated=False)
        migrate(isolated_engine, "test")
        with isolated_engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == M1_REVISION
            assert_original(connection, migrated=True)
    finally:
        archive.unlink(missing_ok=True)

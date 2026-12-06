from contextlib import ExitStack
from hashlib import sha256
from ipaddress import IPv4Interface
import json
from threading import Barrier
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from envmonitor import local_runtime
from envmonitor.login_limits import LoginLimits
from envmonitor.main import create_app
from envmonitor.network import LanInterface
from envmonitor.runtime import RuntimeFailure, Validation, listen_socket


def test_single_instance_lock_is_released_and_log_rotation_is_bounded(tmp_path, monkeypatch):
    path = tmp_path / "events.log"
    backup = tmp_path / "events.log.1"
    monkeypatch.setattr(local_runtime, "RUN_DIR", tmp_path)
    monkeypatch.setattr(local_runtime, "LOG_FILE", path)
    monkeypatch.setattr(local_runtime, "PREVIOUS_LOG", backup)
    monkeypatch.setattr(local_runtime, "MAX_LOG_BYTES", 96)

    with local_runtime.instance_lock("console"):
        with pytest.raises(local_runtime.InstanceBusy), local_runtime.instance_lock("console"):
            pytest.fail("The second console unexpectedly acquired the lock")
    with local_runtime.instance_lock("console"):
        pass

    for index in range(10):
        local_runtime.record_event(f"运行事件 {index}")
    assert local_runtime.recent_log(1).endswith("运行事件 9")
    assert path.stat().st_size <= 96
    assert backup.stat().st_size <= 96


def test_login_limits_reserve_parallel_attempts_and_expire():
    now = [0]
    limits = LoginLimits(clock=lambda: now[0], cooldown=60)
    entered = Barrier(7)

    def attempt(index):
        with limits.attempt(f'192.168.0.{index + 10}', 'same-account'):
            entered.wait(timeout=5)
            entered.wait(timeout=5)
            raise HTTPException(401)

    with ThreadPoolExecutor(max_workers=6) as workers:
        jobs = [workers.submit(attempt, index) for index in range(6)]
        entered.wait(timeout=5)
        try:
            with pytest.raises(HTTPException, match='429'), limits.attempt('192.168.0.30', 'same-account'):
                pytest.fail('The seventh concurrent attempt was accepted')
        finally:
            entered.wait(timeout=5)
        for job in jobs:
            with pytest.raises(HTTPException, match='401'):
                job.result(timeout=5)

    with pytest.raises(HTTPException, match='429'), limits.attempt('192.168.0.40', 'same-account'):
        pytest.fail('The account cooldown was bypassed')
    now[0] = 60
    with limits.attempt('192.168.0.40', 'same-account'):
        pass

    limits = LoginLimits(clock=lambda: now[0], maximum=13)
    with ExitStack() as attempts:
        for index in range(12):
            attempts.enter_context(limits.attempt('one-source', f'account-{index}'))
        with pytest.raises(HTTPException, match='429'), limits.attempt('one-source', 'account-0'):
            pytest.fail('The source capacity was bypassed')
        with pytest.raises(HTTPException, match='429'), limits.attempt('another-source', 'new-account'):
            pytest.fail('The resource cap was bypassed')
    assert not limits.pending


def test_lan_validates_host_origin_and_direct_peer(tmp_path):
    lan = LanInterface(7, 'WLAN', IPv4Interface('192.168.10.5/24'))
    base = 'http://192.168.10.5:8089'
    app = create_app(tmp_path, profile='test', lan=lan)
    with TestClient(app, base_url=base, client=('192.168.10.12', 9000)) as browser:
        assert browser.get('/api/v1/health').status_code == 200
        assert browser.get('/api/v1/health', headers={'Host': 'evil.invalid'}).status_code == 400
        assert browser.post('/api/v1/auth/login', headers={'Origin': 'http://another.invalid'},
                            json={'username': 'virtual', 'password': 'virtual'}).status_code == 403
    with TestClient(app, base_url=base, client=('192.168.11.12', 9000)) as browser:
        assert browser.get('/api/v1/health', headers={'X-Forwarded-For': '192.168.10.12'}).status_code == 403


def test_socket_uses_exclusive_loopback_and_validation_cannot_bypass_instance_scope(tmp_path, monkeypatch):
    monkeypatch.setattr('envmonitor.runtime.RUN_DIR', tmp_path)
    isolated = tmp_path / 'isolated'
    schema = 'm1e_' + 'a' * 32
    assert Validation.from_options('test', 18088, isolated, schema).schema == schema
    for arguments in (('dev', 18088, isolated, schema), ('test', 8088, isolated, schema),
                      ('test', 18088, isolated, 'public'), ('test', 18088, tmp_path.parent, schema)):
        with pytest.raises(RuntimeFailure):
            Validation.from_options(*arguments)
    with listen_socket(0) as listener:
        host, port = listener.getsockname()
        assert host == '127.0.0.1'
        with pytest.raises(RuntimeFailure), listen_socket(port):
            pytest.fail('The second listener unexpectedly bound the port')
    with listen_socket(port):
        pass


def test_active_app_serves_the_build_it_reports_even_after_rebuild(tmp_path, monkeypatch):
    from envmonitor.versions import Source

    def build(digest, body):
        files = {'index.html': body, 'assets/main.js': body}
        for name, content in files.items():
            (tmp_path / name).write_bytes(content)
        (tmp_path / 'envmonitor-build.json').write_text(json.dumps({
            'commit': digest, 'dirty': False, 'frontend': digest, 'built_at': '2026-12-06',
            'files': {name: sha256(value).hexdigest() for name, value in files.items()},
        }))

    (tmp_path / 'assets').mkdir()
    build('old', b'old build')
    loaded = Source('old', False, 'old', 'old')
    monkeypatch.setattr('envmonitor.main.database_engine', lambda _: None)
    app = create_app(tmp_path, loaded=loaded)
    build('new', b'new build')
    monkeypatch.setattr('envmonitor.versions.source_version', lambda: Source('new', False, 'old', 'new'))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        assert client.get('/').content == b'old build'
        assert client.get('/assets/main.js').content == b'old build'
        report = client.get('/api/v1/diagnostics/version').json()
        assert report['frontend']['commit'] == 'old'
        assert 'restart_web' in report['states']

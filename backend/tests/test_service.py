import socket

from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from envmonitor import main
from envmonitor.db import DatabaseSetupError, database_engine

BASE_URL = "http://127.0.0.1"
ORIGIN = {"Origin": BASE_URL}


def test_service_endpoints_and_openapi(tmp_path):
    client = TestClient(main.create_app(tmp_path), base_url=BASE_URL)
    health = client.get("/api/v1/health")
    info = client.get("/api/v1/info")
    schema = client.get("/openapi.json")

    assert health.json() == {"status": "ok"}
    assert info.json() == {"name": "EnvMonitor"}
    assert schema.status_code == 200
    assert {"/api/v1/auth/login", "/api/v1/projects", "/api/v1/health"} <= schema.json()["paths"].keys()


def test_unbuilt_web_and_unconfigured_database(tmp_path, monkeypatch):
    def no_config(_profile):
        raise DatabaseSetupError("配置缺失")

    monkeypatch.setattr(main, "database_engine", no_config)
    client = TestClient(main.create_app(tmp_path), base_url=BASE_URL)
    assert client.get("/").json() == {"detail": "前端尚未构建"}
    assert client.get("/api/v1/health").status_code == 200
    error = client.get("/api/v1/health/database")
    assert error.status_code == 503
    assert "ConfigureDb" in error.json()["detail"]
    assert error.json()["code"] == "unconfigured"


def test_database_connection_failure(tmp_path):
    template = database_engine("test", "unused")
    try:
        with socket.socket() as port:
            # An owned socket with no listener makes this failure independent of PostgreSQL state.
            port.bind(("127.0.0.1", 0))
            engine = create_engine(template.url.set(port=port.getsockname()[1]), connect_args={"connect_timeout": 2})
            try:
                client = TestClient(main.create_app(tmp_path, profile="test", engine=engine), base_url=BASE_URL)
                error = client.get("/api/v1/health/database")
                assert error.status_code == 503
                assert error.json()["code"] == "connection_failed"
            finally:
                engine.dispose()
    finally:
        template.dispose()


def test_api_denies_untrusted_host_origin_and_anonymous_access(tmp_path):
    # These paths reject the request before any connection is attempted.
    engine = database_engine("test", "unused")
    client = TestClient(main.create_app(tmp_path, profile="test", engine=engine), base_url=BASE_URL)
    assert client.get("/api/v1/health", headers={"Host": "other.example"}).status_code == 400
    rejected = client.post("/api/v1/auth/login", json={"username": "virtual", "password": "virtual"})
    assert rejected.status_code == 403
    assert client.get("/api/v1/projects").status_code == 401
    assert client.post("/api/v1/projects", headers=ORIGIN, json={"name": "演示"}).status_code == 401
    engine.dispose()


def test_built_web_serves_routes_without_swallowing_api_or_asset_errors(tmp_path):
    (tmp_path / "index.html").write_text("<main>EnvMonitor</main>", encoding="utf-8")
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "app.js").write_text("void 0", encoding="utf-8")
    client = TestClient(main.create_app(tmp_path), base_url=BASE_URL)

    for route in ("/", "/projects", "/projects/example"):
        response = client.get(route)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
        assert response.headers["cache-control"] == "no-cache"
        assert "EnvMonitor" in response.text
    assert client.get("/assets/app.js").text == "void 0"
    assert client.get("/assets/missing.js").status_code == 404
    assert client.get("/api/v1/missing").json() == {"detail": "接口或资源不存在"}

from fastapi.testclient import TestClient

from envmonitor.main import create_app


def test_service_endpoints_and_openapi(tmp_path):
    client = TestClient(create_app(tmp_path))
    health = client.get("/api/v1/health")
    info = client.get("/api/v1/info")
    schema = client.get("/openapi.json")

    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    assert info.status_code == 200
    assert info.json() == {"name": "EnvMonitor", "mode": "demo"}
    assert schema.status_code == 200
    assert set(schema.json()["paths"]) == {"/api/v1/health", "/api/v1/info"}


def test_unbuilt_web_keeps_api_available(tmp_path):
    client = TestClient(create_app(tmp_path))

    root = client.get("/")
    assert root.status_code == 404
    assert root.json() == {"detail": "前端尚未构建"}
    assert client.get("/api/v1/health").status_code == 200


def test_built_web_serves_routes_without_swallowing_api_or_asset_errors(tmp_path):
    (tmp_path / "index.html").write_text("<main>EnvMonitor</main>", encoding="utf-8")
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "app.js").write_text("void 0", encoding="utf-8")
    client = TestClient(create_app(tmp_path))

    for route in ("/", "/projects", "/projects/example"):
        response = client.get(route)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
        assert response.headers["cache-control"] == "no-cache"
        assert "EnvMonitor" in response.text
    assert client.get("/assets/app.js").text == "void 0"
    assert client.get("/assets/missing.js").status_code == 404
    unknown_api = client.get("/api/v1/missing")
    assert unknown_api.status_code == 404
    assert unknown_api.json() == {"detail": "接口或资源不存在"}

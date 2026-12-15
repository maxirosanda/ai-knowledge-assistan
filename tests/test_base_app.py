from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_endpoint_returns_application_status():
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["application"] == "AI Knowledge Assistant"
    assert body["version"] == "0.1.0"


def test_frontend_root_is_served():
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "AI Knowledge Assistant" in response.text


def test_frontend_static_assets_are_served():
    response = client.get("/static/css/styles.css")
    assert response.status_code == 200
    assert ".status-dot" in response.text

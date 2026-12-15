from datetime import datetime, timedelta, timezone
import jwt
from fastapi.testclient import TestClient
from app.main import app
from app.core.config import get_settings

client = TestClient(app)
settings = get_settings()

@app.get('/api/test-private')
def api_private():
    return {"ok": True}

@app.post('/api/test-write')
def api_write():
    return {"written": True}

def login(username, password):
    return client.post('/api/auth/login', json={"username": username, "password": password})

def test_login_editor_and_lector():
    for username, password, role in [("test-editor", "editor-test-password", "editor"), ("test-lector", "lector-test-password", "lector")]:
        response = login(username, password)
        assert response.status_code == 200
        assert response.json()["user"]["role"] == role
        assert settings.auth_cookie_name in response.cookies

def test_invalid_credentials_are_indistinguishable():
    a = login("missing-user", "wrong-password")
    b = login("test-editor", "wrong-password")
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json()

def test_session_and_logout():
    login("test-editor", "editor-test-password")
    assert client.get('/api/auth/me').json()["user"]["role"] == "editor"
    response = client.post('/api/auth/logout', headers={"Origin": "http://testserver"})
    assert response.status_code == 200
    assert client.get('/api/auth/me').status_code == 401

def test_private_routes_require_session():
    client.cookies.clear()
    assert client.get('/api/test-private').status_code == 401
    assert client.post('/api/test-write', headers={"Origin": "http://testserver"}).status_code == 401

def test_lector_can_read_but_cannot_write():
    client.cookies.clear()
    login("test-lector", "lector-test-password")
    assert client.get('/api/test-private').status_code == 200
    assert client.post('/api/test-write', headers={"Origin": "http://testserver"}).status_code == 403

def test_editor_can_write_with_csrf_origin():
    client.cookies.clear()
    login("test-editor", "editor-test-password")
    assert client.post('/api/test-write', headers={"Origin": "http://testserver"}).status_code == 200

def test_editor_write_rejected_without_csrf_origin():
    client.cookies.clear()
    login("test-editor", "editor-test-password")
    assert client.post('/api/test-write').status_code == 403

def test_invalid_signature_and_expired_token_are_401():
    client.cookies.clear()
    client.cookies.set(settings.auth_cookie_name, "not.a.valid.jwt")
    assert client.get('/api/auth/me').status_code == 401
    expired = jwt.encode({"sub": "test-editor", "role": "editor", "iat": datetime.now(timezone.utc)-timedelta(hours=2), "exp": datetime.now(timezone.utc)-timedelta(hours=1), "jti": "expired"}, settings.jwt_secret_key, algorithm="HS256")
    client.cookies.set(settings.auth_cookie_name, expired)
    assert client.get('/api/auth/me').status_code == 401

def test_token_role_cannot_be_manipulated():
    client.cookies.clear()
    login("test-lector", "lector-test-password")
    payload = {"sub": "test-lector", "role": "editor", "iat": datetime.now(timezone.utc), "exp": datetime.now(timezone.utc)+timedelta(minutes=10), "jti": "tampered"}
    forged = jwt.encode(payload, "attacker-secret-key-with-32-bytes-long", algorithm="HS256")
    client.cookies.set(settings.auth_cookie_name, forged)
    assert client.post('/api/test-write', headers={"Origin": "http://testserver"}).status_code == 401

def test_no_registration_route_and_health_public():
    client.cookies.clear()
    assert client.get('/health').status_code == 200
    login('test-editor', 'editor-test-password')
    assert client.post('/api/auth/register', headers={'Origin': 'http://testserver'}).status_code == 404


def test_lector_can_logout_and_session_is_cleared():
    client.cookies.clear()
    login("test-lector", "lector-test-password")
    assert client.get('/api/auth/me').status_code == 200
    response = client.post('/api/auth/logout', headers={"Origin": "http://testserver"})
    assert response.status_code == 200
    assert response.json() == {"authenticated": False}
    assert client.get('/api/auth/me').status_code == 401


def test_logout_still_requires_valid_csrf_origin():
    client.cookies.clear()
    login("test-lector", "lector-test-password")
    response = client.post('/api/auth/logout')
    assert response.status_code == 403
    assert client.get('/api/auth/me').status_code == 200

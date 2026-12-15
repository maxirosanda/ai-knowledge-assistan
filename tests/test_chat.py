from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.core.config import get_settings
from app.services.openai_service import ChatProviderError


class FakeChatService:
    settings = SimpleNamespace(openai_model="test-model")
    def __init__(self, answer="Respuesta simulada", error=None):
        self.answer, self.error = answer, error
        self.received = None
    async def generate_answer(self, question, context=None):
        self.received = (question, context)
        if self.error:
            raise self.error
        return self.answer


@pytest.fixture
def client():
    from app.api.chat import get_openai_chat_service
    fake = FakeChatService()
    app.dependency_overrides[get_openai_chat_service] = lambda: fake
    with TestClient(app) as test_client:
        test_client.post("/api/auth/login", json={"username": "test-editor", "password": "editor-test-password"})
        yield test_client, fake
    app.dependency_overrides.clear()


def test_chat_returns_model_answer(client):
    http, fake = client
    response = http.post("/api/chat", json={"question": "¿Qué es una resistencia?"}, headers={"Origin": "http://testserver"})
    assert response.status_code == 200
    assert response.json() == {"answer": "Respuesta simulada", "model": "test-model"}
    assert fake.received == ("¿Qué es una resistencia?", None)


def test_chat_validates_question(client):
    http, _ = client
    response = http.post("/api/chat", json={"question": "   "}, headers={"Origin": "http://testserver"})
    assert response.status_code == 422


@pytest.mark.parametrize(("kind", "status"), [("rate_limit", 429), ("timeout", 504), ("authentication", 502), ("connection", 503)])
def test_provider_errors_are_safe(client, kind, status):
    http, _ = client
    from app.api.chat import get_openai_chat_service
    app.dependency_overrides[get_openai_chat_service] = lambda: FakeChatService(error=ChatProviderError(kind))
    response = http.post("/api/chat", json={"question": "hola"}, headers={"Origin": "http://testserver"})
    assert response.status_code == status
    assert "api_key" not in response.text.lower()
    assert "traceback" not in response.text.lower()


def test_chat_requires_authentication():
    from app.api.chat import get_openai_chat_service
    app.dependency_overrides[get_openai_chat_service] = lambda: FakeChatService()
    with TestClient(app) as http:
        response = http.post("/api/chat", json={"question": "hola"}, headers={"Origin": "http://testserver"})
    assert response.status_code == 401
    app.dependency_overrides.clear()

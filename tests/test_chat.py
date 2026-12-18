import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.services.openai_service import ChatProviderError
from app.schemas.chat import ChatResponse, ChatSource


class FakeRAGService:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.received = result, error, None
    async def answer(self, question, top_k=5):
        self.received = (question, top_k)
        if self.error:
            raise self.error
        return self.result or ChatResponse(answer="Respuesta simulada", sources=[ChatSource(id="c1", filename="apunte.md", page_start=2, score=.9)], evidence_status="sufficient")


@pytest.fixture
def client():
    from app.services.rag_service import get_rag_service
    fake = FakeRAGService()
    app.dependency_overrides[get_rag_service] = lambda: fake
    with TestClient(app) as test_client:
        test_client.post("/api/auth/login", json={"username": "test-editor", "password": "editor-test-password"})
        yield test_client, fake
    app.dependency_overrides.clear()


def test_chat_returns_answer_sources_and_evidence_status(client):
    http, fake = client
    response = http.post("/api/chat", json={"question": "¿Qué es una resistencia?"}, headers={"Origin": "http://testserver"})
    assert response.status_code == 200
    data = response.json()
    assert data["answer"] == "Respuesta simulada"
    assert data["conversation_id"]
    assert data["evidence_status"] == "sufficient"
    assert data["sources"][0]["filename"] == "apunte.md"
    assert fake.received == ("¿Qué es una resistencia?", 5)


def test_chat_passes_custom_top_k(client):
    http, fake = client
    response = http.post("/api/chat", json={"question": "hola", "top_k": 8}, headers={"Origin": "http://testserver"})
    assert response.status_code == 200
    assert fake.received == ("hola", 8)


def test_chat_validates_question(client):
    http, _ = client
    response = http.post("/api/chat", json={"question": "   "}, headers={"Origin": "http://testserver"})
    assert response.status_code == 422


@pytest.mark.parametrize(("kind", "status"), [("rate_limit", 429), ("timeout", 504), ("authentication", 502), ("connection", 503)])
def test_provider_errors_are_safe(client, kind, status):
    http, _ = client
    from app.services.rag_service import get_rag_service
    app.dependency_overrides[get_rag_service] = lambda: FakeRAGService(error=ChatProviderError(kind))
    response = http.post("/api/chat", json={"question": "hola"}, headers={"Origin": "http://testserver"})
    assert response.status_code == status
    assert "api_key" not in response.text.lower()
    assert "traceback" not in response.text.lower()


def test_chat_requires_authentication():
    from app.services.rag_service import get_rag_service
    app.dependency_overrides[get_rag_service] = lambda: FakeRAGService()
    with TestClient(app) as http:
        response = http.post("/api/chat", json={"question": "hola"}, headers={"Origin": "http://testserver"})
    assert response.status_code == 401
    app.dependency_overrides.clear()

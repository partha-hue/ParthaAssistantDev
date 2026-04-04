from pathlib import Path
import sys

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from main import Settings, create_app


def build_test_app():
    settings = Settings(
        app_name="Northstar Chat Test",
        environment="test",
        chat_provider="mock",
        openai_api_key=None,
        openai_model="gpt-4.1-mini",
        cohere_api_key=None,
        cohere_model="command-a-03-2025",
        cors_origins=["*"],
        trusted_hosts=["*"],
        max_input_chars=4000,
        max_history_messages=16,
        rate_limit_requests=100,
        rate_limit_window_seconds=60,
        request_timeout_seconds=10,
        frontend_dist=Path("chatbot-ui/dist"),
    )
    return create_app(settings)


def test_healthcheck_reports_configured_provider():
    client = TestClient(build_test_app())
    response = client.get("/api/health")

    assert response.status_code == 200
    data = response.json()
    assert data["configured"] is True
    assert data["provider"] == "mock"


def test_chat_returns_mock_reply():
    client = TestClient(build_test_app())
    response = client.post(
        "/api/chat",
        json={
            "message": "Plan a clean launch checklist",
            "history": [{"role": "assistant", "content": "Hello"}],
        },
    )

    assert response.status_code == 200
    data = response.json()
    assert data["provider"] == "mock"
    assert "Demo mode is active" in data["reply"]
    assert data["request_id"]


def test_chat_rejects_invalid_payload():
    client = TestClient(build_test_app())
    response = client.post("/api/chat", json={"message": "   ", "history": []})

    assert response.status_code == 422
    data = response.json()
    assert data["detail"] == "Invalid request payload."
    assert data["request_id"]

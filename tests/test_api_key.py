"""T2-04 acceptance: a request without the key returns 401.

Uses build_app() so each test gets its own app with its own key. The real module-level app
reads APP_API_KEY at import time and is covered by the fail-closed test below.
"""

from fastapi.testclient import TestClient

from app.main import app as module_app
from app.main import build_app

KEY = "test-service-key-123"


def _app_with_route(key):
    app = build_app(key)

    @app.get("/things")
    def things() -> dict[str, str]:
        return {"ok": "yes"}

    return app


def test_health_is_open_without_key():
    client = TestClient(_app_with_route(KEY))
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_request_without_key_returns_401():
    client = TestClient(_app_with_route(KEY))
    response = client.get("/things")
    assert response.status_code == 401
    assert response.json()["error"] == "unauthorized"


def test_wrong_key_returns_401():
    client = TestClient(_app_with_route(KEY))
    response = client.get("/things", headers={"X-API-Key": "wrong"})
    assert response.status_code == 401


def test_right_key_reaches_the_route():
    client = TestClient(_app_with_route(KEY))
    response = client.get("/things", headers={"X-API-Key": KEY})
    assert response.status_code == 200
    assert response.json() == {"ok": "yes"}


def test_unknown_path_without_key_is_401_not_404():
    # The check runs before routing, so a probe cannot tell which routes exist.
    client = TestClient(_app_with_route(KEY))
    response = client.get("/no-such-route")
    assert response.status_code == 401


def test_401_body_does_not_echo_the_key():
    client = TestClient(_app_with_route(KEY))
    response = client.get("/things", headers={"X-API-Key": "guess-123"})
    assert KEY not in response.text
    assert "guess-123" not in response.text


def test_unset_key_fails_closed():
    client = TestClient(_app_with_route(None))
    assert client.get("/things", headers={"X-API-Key": ""}).status_code == 401
    assert client.get("/things", headers={"X-API-Key": "anything"}).status_code == 401
    assert client.get("/health").status_code == 200


def test_empty_key_fails_closed():
    client = TestClient(_app_with_route(""))
    assert client.get("/things", headers={"X-API-Key": ""}).status_code == 401


def test_module_app_without_env_key_is_closed(monkeypatch):
    # The module-level app read APP_API_KEY at import. In the test environment it is unset.
    monkeypatch.delenv("APP_API_KEY", raising=False)
    client = TestClient(module_app)
    assert client.get("/health").status_code == 200
    assert client.get("/docs").status_code == 401
    assert client.get("/openapi.json").status_code == 401

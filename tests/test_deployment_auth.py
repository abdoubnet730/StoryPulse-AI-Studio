import base64

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from app.deployment_auth import DeploymentBasicAuthMiddleware


async def home(request: Request):
    return PlainTextResponse("private dashboard")


async def health(request: Request):
    return PlainTextResponse("ok")


def make_client():
    inner = Starlette(routes=[
        Route("/", home),
        Route("/api/health", health),
    ])
    inner.add_middleware(DeploymentBasicAuthMiddleware)
    return TestClient(inner)


def test_local_mode_does_not_require_auth(monkeypatch):
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("APP_AUTH_USERNAME", raising=False)
    monkeypatch.delenv("APP_AUTH_PASSWORD", raising=False)
    response = make_client().get("/")
    assert response.status_code == 200


def test_production_fails_closed_without_credentials(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("APP_AUTH_USERNAME", raising=False)
    monkeypatch.delenv("APP_AUTH_PASSWORD", raising=False)
    assert make_client().get("/").status_code == 503


def test_production_requires_valid_basic_auth(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("APP_AUTH_USERNAME", "preview-user")
    monkeypatch.setenv("APP_AUTH_PASSWORD", "test-password")
    client = make_client()
    assert client.get("/").status_code == 401
    token = base64.b64encode(b"preview-user:test-password").decode()
    response = client.get("/", headers={"Authorization": f"Basic {token}"})
    assert response.status_code == 200
    assert response.text == "private dashboard"


def test_health_probe_is_public_and_minimal(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("APP_AUTH_USERNAME", raising=False)
    monkeypatch.delenv("APP_AUTH_PASSWORD", raising=False)
    response = make_client().get("/api/health")
    assert response.status_code == 200
    assert response.text == "ok"


def test_real_fastapi_app_protects_dashboard_but_keeps_health_probe(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("APP_AUTH_USERNAME", raising=False)
    monkeypatch.delenv("APP_AUTH_PASSWORD", raising=False)
    client = TestClient(app)

    health_response = client.get("/api/health")
    assert health_response.status_code == 200
    assert health_response.json()["status"] == "ok"

    denied = client.get("/")
    assert denied.status_code == 503

    monkeypatch.setenv("APP_AUTH_USERNAME", "preview-user")
    monkeypatch.setenv("APP_AUTH_PASSWORD", "test-password")
    token = base64.b64encode(b"preview-user:test-password").decode()
    allowed = client.get("/", headers={"Authorization": f"Basic {token}"})
    assert allowed.status_code == 200
    assert "StoryPulse" in allowed.text

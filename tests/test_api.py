from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)

def test_health():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"

def test_channels_have_ten_seeded_entries():
    response = client.get("/api/channels")
    assert response.status_code == 200
    assert len(response.json()) == 10

def test_create_and_list_job():
    channels = client.get("/api/channels").json()
    response = client.post("/api/jobs", json={
        "channel_id": channels[0]["id"], "topic": "Test story topic",
        "episode": 1, "target_seconds": 60
    })
    assert response.status_code == 200
    assert response.json()["status"] == "planned"
    assert any(x["id"] == response.json()["id"] for x in client.get("/api/jobs").json())

def test_prepare_assets_endpoint_creates_storyboard_and_srt():
    channels = client.get("/api/channels").json()
    job = client.post("/api/jobs", json={
        "channel_id": channels[0]["id"], "topic": "A test story for captions",
        "episode": 1, "target_seconds": 60
    }).json()
    script = ("A mysterious discovery changes everything. " * 18) + "[VISUAL] A map on a desk"
    saved = client.patch(f"/api/jobs/{job['id']}", json={"script": script, "status": "scripted"})
    assert saved.status_code == 200
    prepared = client.post(f"/api/jobs/{job['id']}/prepare")
    assert prepared.status_code == 200
    assert prepared.json()["storyboard"]
    assert "-->" in prepared.json()["srt"]
    assets = client.get(f"/api/jobs/{job['id']}/assets")
    assert assets.json()["srt"] == prepared.json()["srt"]

def test_prepare_requires_script_and_downloads_srt():
    channels = client.get("/api/channels").json()
    job = client.post("/api/jobs", json={
        "channel_id": channels[0]["id"], "topic": "Another caption test",
        "episode": 1, "target_seconds": 60
    }).json()
    missing = client.post(f"/api/jobs/{job['id']}/prepare")
    assert missing.status_code == 400
    client.patch(f"/api/jobs/{job['id']}", json={
        "script": "A story begins with a surprising clue. " * 30
    })
    prepared = client.post(f"/api/jobs/{job['id']}/prepare")
    assert prepared.status_code == 200
    download = client.get(f"/api/jobs/{job['id']}/captions.srt")
    assert download.status_code == 200
    assert "Content-Disposition" in download.headers
    assert "-->" in download.text

def test_render_endpoint_requires_saved_script():
    channels = client.get("/api/channels").json()
    job = client.post("/api/jobs", json={
        "channel_id": channels[0]["id"], "topic": "Render validation story",
        "episode": 1, "target_seconds": 60
    }).json()
    response = client.post(f"/api/jobs/{job['id']}/render")
    assert response.status_code == 400

def test_preflight_reports_safe_defaults():
    response = client.get("/api/preflight")
    assert response.status_code == 200
    assert response.json()["automatic_spending"] is False
    assert response.json()["publishing_connected"] is False
    assert response.json()["video_resolution"] in {"720p", "1080p"}

def test_trends_endpoint_is_resilient(monkeypatch):
    import app.main as main_module
    monkeypatch.setattr(main_module, "get_trends", lambda: {
        "items": [], "regions": ["DZ", "US"], "source": "Google Trends RSS",
        "partial": True, "errors": ["network unavailable"]
    })
    response = client.get("/api/trends")
    assert response.status_code == 200
    assert response.json()["partial"] is True

def test_ai_gateway_calls_are_locked_off_by_default(monkeypatch):
    import os
    monkeypatch.setenv("AI_ALLOW_REQUESTS", "false")
    monkeypatch.setenv("AI_API_KEY", "test-placeholder")
    monkeypatch.setenv("AI_MODEL", "auto:cheap")
    response = client.post("/api/batch/plan", json={"target_seconds": 60})
    assert response.status_code == 403
    assert "zero-cost safety lock" in response.json()["detail"]


def test_reviewed_episode_can_be_marked_completed():
    channels = client.get("/api/channels").json()
    job = client.post("/api/jobs", json={
        "channel_id": channels[0]["id"], "topic": "Review workflow test",
        "episode": 1, "target_seconds": 60
    }).json()
    response = client.patch(f"/api/jobs/{job['id']}", json={"status": "completed"})
    assert response.status_code == 200
    assert response.json()["status"] == "completed"


def test_analytics_endpoint_reports_channel_and_episode_totals():
    response = client.get("/api/analytics")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total_episodes"] >= 0
    assert payload["scripted_episodes"] >= 0
    assert len(payload["channels"]) == 10

def test_channel_can_be_paused_and_resumed():
    channel = client.get("/api/channels").json()[0]
    paused = client.patch(f"/api/channels/{channel['id']}", json={"enabled": False})
    assert paused.status_code == 200
    assert paused.json()["enabled"] == 0
    resumed = client.patch(f"/api/channels/{channel['id']}", json={"enabled": True})
    assert resumed.status_code == 200
    assert resumed.json()["enabled"] == 1


def test_publishing_status_reports_connection_flags():
    response = client.get("/api/publishing/status")
    assert response.status_code == 200
    assert set(response.json()["providers"]) == {"tiktok", "instagram", "youtube", "instagram_media_host"}
    assert isinstance(response.json()["history"], list)

def test_publish_requires_explicit_consent():
    response = client.post("/api/jobs/missing/publish", json={
        "platforms": ["youtube"], "consent": False
    })
    assert response.status_code == 400
    assert "consent" in response.json()["detail"].lower()

def test_schedule_requires_explicit_consent():
    response = client.post("/api/jobs/missing/schedule", json={
        "platforms": ["youtube"], "consent": False,
        "scheduled_at": "2027-01-01T12:00:00+00:00"
    })
    assert response.status_code == 400
    assert "consent" in response.json()["detail"].lower()

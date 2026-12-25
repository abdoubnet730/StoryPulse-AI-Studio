from pathlib import Path

import pytest

from app import agent_tools


def test_workspace_path_cannot_escape():
    with pytest.raises(ValueError):
        agent_tools._safe_workspace_path("../outside.txt")


def test_workspace_path_rejects_absolute_paths(tmp_path):
    with pytest.raises(ValueError):
        agent_tools._safe_workspace_path(str(tmp_path / "outside.txt"))


def test_workspace_write_read_and_list(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_tools, "WORKSPACE_DIR", tmp_path.resolve())
    agent_tools.write_file("drafts/episode.md", "A short story.")
    assert agent_tools.read_file("drafts/episode.md") == "A short story."
    assert agent_tools.list_files() == ["drafts/episode.md"]


def test_project_reader_blocks_secrets_and_private_folders():
    for path in (".env", ".git/config", "data/db.sqlite", "exports/video.mp4", "../outside"):
        with pytest.raises(ValueError):
            agent_tools._safe_project_path(path)


def test_project_reader_can_read_project_docs(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_tools, "REPO_ROOT", tmp_path.resolve())
    (tmp_path / "README.md").write_text("StoryPulse docs", encoding="utf-8")
    assert agent_tools.read_project_file("README.md") == "StoryPulse docs"


def test_run_checks_only_allows_named_profiles(monkeypatch):
    seen = []
    def fake_run(command, **kwargs):
        seen.append(command)
        assert kwargs["shell"] is False
        return type("Result", (), {"returncode": 0, "stdout": "ok", "stderr": ""})()
    monkeypatch.setattr(agent_tools.subprocess, "run", fake_run)
    result = agent_tools.run_checks("compile")
    assert "[compile] exit_code=0" in result
    assert len(seen) == 1
    with pytest.raises(ValueError):
        agent_tools.run_checks("echo unsafe")


def test_tool_registry_does_not_expose_shell():
    assert "run_shell" not in agent_tools.TOOL_REGISTRY
    assert "run_checks" in agent_tools.TOOL_REGISTRY


def test_url_guard_blocks_http_and_local_hosts():
    with pytest.raises(ValueError):
        agent_tools._assert_public_https_url("http://example.com")
    with pytest.raises(ValueError):
        agent_tools._assert_public_https_url("https://127.0.0.1/private")


def test_github_tool_validates_identifiers():
    with pytest.raises(ValueError):
        agent_tools.github_get_repo("../owner", "repo")

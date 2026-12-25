from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import agent_tools, ceo_agent


def test_workspace_rejects_parent_traversal():
    with pytest.raises(ValueError):
        agent_tools._safe_workspace_path("../.env")


def test_workspace_rejects_absolute_path():
    with pytest.raises(ValueError):
        agent_tools._safe_workspace_path(str(Path("/tmp/outside.txt")))


def test_write_and_read_workspace_file(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_tools, "WORKSPACE_DIR", tmp_path.resolve())
    agent_tools.write_file("notes/draft.md", "hello StoryPulse")
    assert agent_tools.read_file("notes/draft.md") == "hello StoryPulse"
    assert agent_tools.list_files() == ["notes/draft.md"]


def test_project_reader_blocks_env_and_private_dirs():
    for path in (".env", ".git/config", "data/storypulse.db", "../outside"):
        with pytest.raises(ValueError):
            agent_tools._safe_project_path(path)


def test_project_reader_reads_normal_file(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_tools, "REPO_ROOT", tmp_path.resolve())
    (tmp_path / "README.md").write_text("public docs", encoding="utf-8")
    assert agent_tools.read_project_file("README.md") == "public docs"


def test_run_checks_rejects_arbitrary_command():
    with pytest.raises(ValueError):
        agent_tools.run_checks("python -c 'print(1)'")
    assert "run_shell" not in agent_tools.TOOL_REGISTRY


def test_fetch_url_blocks_non_https_and_localhost():
    with pytest.raises(ValueError):
        agent_tools._assert_public_https_url("http://example.com")
    with pytest.raises(ValueError):
        agent_tools._assert_public_https_url("https://localhost/admin")


def test_github_metadata_validates_repo_names():
    with pytest.raises(ValueError):
        agent_tools.github_get_repo("owner/../../", "repo")


def test_get_client_requires_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        ceo_agent.get_client()


def test_get_client_initializes_sdk_without_network(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "unit-test-key")
    client = ceo_agent.get_client()
    assert hasattr(client, "interactions")


def test_ask_structured_uses_interactions_response_schema():
    class FakeClient:
        class Interactions:
            @staticmethod
            def create(**kwargs):
                assert kwargs["store"] is False
                assert kwargs["response_format"] == ceo_agent.RouteDecision.model_json_schema()
                return SimpleNamespace(output_text='{"worker":"coder","reasoning":"Inspect source."}')
        interactions = Interactions()

    result = ceo_agent.ask_structured(
        FakeClient(), "system", "task", ceo_agent.RouteDecision
    )
    assert result.worker == "coder"


def test_ask_with_tools_executes_only_registered_tool():
    class FakeClient:
        def __init__(self):
            self.calls = 0
        class _Interactions:
            def __init__(self, outer):
                self.outer = outer
            def create(self, **kwargs):
                self.outer.calls += 1
                if self.outer.calls == 1:
                    call = SimpleNamespace(
                        type="function_call",
                        name="write_file",
                        arguments={"path": "agent-output.txt", "content": "draft"},
                        id="call-1",
                    )
                    return SimpleNamespace(steps=[call], output_text="")
                assert kwargs["input"][-1]["type"] == "function_result"
                assert kwargs["input"][-1]["call_id"] == "call-1"
                return SimpleNamespace(steps=[], output_text="Draft saved.")
        @property
        def interactions(self):
            return self._Interactions(self)

    result = ceo_agent.ask_with_tools(FakeClient(), "worker", "write a draft")
    assert result == "Draft saved."


def test_orchestrator_persists_task_status(tmp_path, monkeypatch):
    tasks_path = tmp_path / "tasks.json"
    tasks_path.write_text(json.dumps([{
        "id": "t1",
        "title": "Write a draft",
        "details": "Draft a short note.",
        "status": "pending",
    }]), encoding="utf-8")

    monkeypatch.setattr(ceo_agent, "get_client", lambda: object())
    monkeypatch.setattr(
        ceo_agent,
        "ask_structured",
        lambda client, system, prompt, schema: (
            ceo_agent.RouteDecision(worker="writer", reasoning="Creative writing task.")
            if schema is ceo_agent.RouteDecision
            else ceo_agent.QAReview(passed=True, feedback="The output meets the request.")
        ),
    )
    monkeypatch.setattr(ceo_agent, "ask_with_tools", lambda *args, **kwargs: "A complete draft.")

    result = ceo_agent.run_orchestrator(tasks_path=tasks_path)
    assert result[0]["status"] == "done"
    assert result[0]["attempts"] == 1
    saved = json.loads(tasks_path.read_text(encoding="utf-8"))
    assert saved[0]["output"] == "A complete draft."

"""Gemini CEO orchestrator for StoryPulse AI Studio.

This is an opt-in CLI workflow. It never publishes content, spends money, or edits
application source files. The agent may write proposed patches only under ./workspace.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field
from dotenv import load_dotenv

from app.agent_tools import TOOL_DECLARATIONS, TOOL_REGISTRY

REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / ".env")
TASKS_FILE = REPO_ROOT / "tasks.json"
MODEL_NAME = os.getenv("GEMINI_MODEL") or "gemini-3.5-flash"
MAX_RETRIES = 1
MAX_TASKS = 20
MAX_TOOL_TURNS = 8


class RouteDecision(BaseModel):
    worker: Literal["planner", "coder", "writer"]
    reasoning: str = Field(max_length=1200)


class QAReview(BaseModel):
    passed: bool
    feedback: str = Field(max_length=2400)


WORKERS = {
    "planner": (
        "You are the StoryPulse planning specialist. Break the task into precise steps, "
        "acceptance criteria, dependencies, and a verification plan. Do not claim work was done."
    ),
    "coder": (
        "You are the StoryPulse coding specialist. Inspect project files using read_project_file. "
        "You may write proposed patches and implementation notes only into ./workspace using write_file. "
        "Never claim a patch was applied to the repository. Run only the supplied run_checks profiles. "
        "Do not ask for or expose secrets. Do not attempt arbitrary shell execution."
    ),
    "writer": (
        "You are the StoryPulse creative-writing specialist. Produce original scripts, story beats, "
        "scene directions, narration, and caption drafts appropriate to the specified channel."
    ),
    "qa": (
        "You are a strict independent QA reviewer. Check whether the worker output actually satisfies "
        "the task and acceptance criteria. Passing requires concrete evidence; plans and claims alone "
        "are not proof of implementation. Do not accept fabricated test results."
    ),
}


def get_client() -> Any:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured. Add it to your local .env or GitHub secret.")
    try:
        from google import genai
    except ImportError as exc:
        raise RuntimeError('Install the Gemini SDK with: pip install "google-genai>=3.8,<4"') from exc
    return genai.Client(api_key=api_key)


def _step_value(step: Any, key: str, default: Any = None) -> Any:
    if isinstance(step, dict):
        return step.get(key, default)
    return getattr(step, key, default)


def ask_structured(client: Any, system_prompt: str, user_prompt: str, schema: type[BaseModel]) -> BaseModel:
    interaction = client.interactions.create(
        model=MODEL_NAME,
        system_instruction=system_prompt,
        input=user_prompt,
        response_format=schema.model_json_schema(),
        store=False,
    )
    output = getattr(interaction, "output_text", None)
    if not output:
        raise RuntimeError("Gemini returned an empty structured response.")
    return schema.model_validate_json(output)


def ask_with_tools(
    client: Any,
    system_prompt: str,
    user_prompt: str,
    max_turns: int = MAX_TOOL_TURNS,
) -> str:
    history: list[dict[str, Any]] = [
        {"type": "user_input", "content": [{"type": "text", "text": user_prompt}]}
    ]
    interaction = client.interactions.create(
        model=MODEL_NAME,
        system_instruction=system_prompt,
        input=history,
        tools=TOOL_DECLARATIONS,
        store=False,
    )

    for _ in range(max(1, min(max_turns, MAX_TOOL_TURNS))):
        steps = list(getattr(interaction, "steps", None) or [])
        calls = [step for step in steps if _step_value(step, "type") == "function_call"]
        if not calls:
            return getattr(interaction, "output_text", None) or "Gemini returned no text output."

        history.extend(steps)
        results: list[dict[str, Any]] = []
        for call in calls:
            name = _step_value(call, "name", "")
            arguments = _step_value(call, "arguments", {})
            call_id = _step_value(call, "id", "")
            fn = TOOL_REGISTRY.get(name)
            if not fn:
                result: Any = {"error": f"Tool is not available: {name}"}
            else:
                try:
                    if isinstance(arguments, str):
                        arguments = json.loads(arguments)
                    if not isinstance(arguments, dict):
                        raise ValueError("Tool arguments must be a JSON object.")
                    result = fn(**arguments)
                except Exception as exc:
                    result = {"error": f"{type(exc).__name__}: {str(exc)[:500]}"}
            results.append({
                "type": "function_result",
                "name": name,
                "call_id": call_id,
                "result": result if isinstance(result, (dict, list, str, int, float, bool)) else str(result),
            })

        history.extend(results)
        interaction = client.interactions.create(
            model=MODEL_NAME,
            system_instruction=system_prompt,
            input=history,
            tools=TOOL_DECLARATIONS,
            store=False,
        )

    return getattr(interaction, "output_text", None) or "Maximum tool turns reached; no final answer was returned."


def _save_tasks(tasks_path: Path, tasks: list[dict[str, Any]]) -> None:
    tasks_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = tasks_path.with_name(tasks_path.name + ".tmp")
    temp_path.write_text(json.dumps(tasks, ensure_ascii=False, indent=2), encoding="utf-8")
    temp_path.replace(tasks_path)


def run_orchestrator(tasks_path: Path = TASKS_FILE, max_tasks: int = MAX_TASKS) -> list[dict[str, Any]]:
    """Run pending tasks with Gemini; persist status after every task."""
    client = get_client()
    tasks_path = Path(tasks_path)
    if not tasks_path.exists():
        _save_tasks(tasks_path, [{
            "id": "1",
            "title": "Review StoryPulse production pipeline and report improvement opportunities",
            "details": "Inspect the pipeline, renderer, publishing adapter, and tests. Propose changes in workspace only.",
            "acceptance_criteria": [
                "Findings cite actual project files or test output.",
                "Any proposed code is written only under workspace/.",
                "No source files or social accounts are changed.",
            ],
            "status": "pending",
        }])

    try:
        tasks = json.loads(tasks_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Could not read tasks file: {exc}") from exc
    if not isinstance(tasks, list):
        raise ValueError("tasks.json must contain a JSON array.")
    if len(tasks) > MAX_TASKS:
        raise ValueError(f"tasks.json may contain at most {MAX_TASKS} tasks.")

    for task in tasks:
        if not isinstance(task, dict) or not task.get("title"):
            raise ValueError("Each task must be an object with a title.")
        task.setdefault("status", "pending")

    processed = 0
    for task in tasks:
        if task.get("status") == "done" or processed >= max(1, min(int(max_tasks), MAX_TASKS)):
            continue
        if task.get("status") not in {"pending", "needs_review", "in_progress"}:
            continue

        route = ask_structured(
            client,
            "You are the StoryPulse CEO orchestrator. Choose the single best specialist for the task.",
            (
                f"Task: {task['title']}\n"
                f"Details: {task.get('details', '')}\n"
                f"Acceptance criteria: {json.dumps(task.get('acceptance_criteria', []), ensure_ascii=False)}"
            ),
            RouteDecision,
        )
        worker = route.worker
        task["assigned_to"] = worker
        task["routing_reason"] = route.reasoning
        task["status"] = "in_progress"
        task["attempts"] = 0
        task["output"] = ""
        task["qa_feedback"] = ""
        _save_tasks(tasks_path, tasks)

        feedback = ""
        for attempt in range(1, MAX_RETRIES + 2):
            prompt = (
                f"Task: {task['title']}\n"
                f"Details: {task.get('details', '')}\n"
                f"Acceptance criteria: {json.dumps(task.get('acceptance_criteria', []), ensure_ascii=False)}"
            )
            if feedback:
                prompt += f"\n\nAddress this QA feedback without overstating results:\n{feedback}"
            result = ask_with_tools(client, WORKERS[worker], prompt)
            review = ask_structured(
                client,
                WORKERS["qa"],
                f"Task: {task['title']}\nWorker: {worker}\nOutput:\n{result}",
                QAReview,
            )
            task["attempts"] = attempt
            task["output"] = result
            task["qa_feedback"] = review.feedback
            if review.passed:
                task["status"] = "done"
                break
            feedback = review.feedback

        if task["status"] != "done":
            task["status"] = "needs_review"
        _save_tasks(tasks_path, tasks)
        processed += 1

    return tasks


if __name__ == "__main__":
    final_tasks = run_orchestrator()
    print(json.dumps(final_tasks, ensure_ascii=False, indent=2))

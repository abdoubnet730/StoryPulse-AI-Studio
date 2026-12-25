"""Guarded local tools exposed to the StoryPulse Gemini agent.

The agent can inspect project source read-only, write drafts only under ./workspace,
and run a small allowlist of repository checks. It cannot execute arbitrary shell.
"""
from __future__ import annotations

import ipaddress
import os
import re
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_DIR = (REPO_ROOT / "workspace").resolve()
WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)

MAX_READ_BYTES = 200_000
MAX_WRITE_CHARS = 100_000
EXCLUDED_PROJECT_PARTS = {
    ".git", ".venv", "venv", "__pycache__", ".pytest_cache",
    "data", "exports", "media", "node_modules",
}
ALLOWED_CHECKS = {
    "pytest": [sys.executable, "-m", "pytest", "-q"],
    "compile": [sys.executable, "-m", "compileall", "-q", "app", "tests"],
    "javascript": ["node", "--check", "static/app.js"],
}


def _safe_workspace_path(relative_path: str) -> Path:
    if not isinstance(relative_path, str) or not relative_path.strip():
        raise ValueError("A non-empty relative workspace path is required.")
    candidate = Path(relative_path)
    if candidate.is_absolute() or any(part == ".." for part in candidate.parts):
        raise ValueError("Path must stay inside ./workspace.")
    target = (WORKSPACE_DIR / candidate).resolve()
    if target != WORKSPACE_DIR and WORKSPACE_DIR not in target.parents:
        raise ValueError("Path escapes workspace directory.")
    return target


def _safe_project_path(relative_path: str) -> Path:
    if not isinstance(relative_path, str) or not relative_path.strip():
        raise ValueError("A non-empty project-relative path is required.")
    candidate = Path(relative_path)
    if candidate.is_absolute() or any(part == ".." for part in candidate.parts):
        raise ValueError("Path must be project-relative.")
    if any(part.lower() in EXCLUDED_PROJECT_PARTS for part in candidate.parts):
        raise ValueError("This project path is not available to the agent.")
    if candidate.name.lower().startswith(".env") or candidate.name.lower() in {"secrets.json", "credentials.json"}:
        raise ValueError("Secret files are not available to the agent.")
    target = (REPO_ROOT / candidate).resolve()
    if target != REPO_ROOT and REPO_ROOT not in target.parents:
        raise ValueError("Path escapes the project directory.")
    return target


def read_file(path: str) -> str:
    """Read a file previously placed in the agent's private workspace."""
    target = _safe_workspace_path(path)
    if not target.is_file():
        raise FileNotFoundError(path)
    if target.stat().st_size > MAX_READ_BYTES:
        raise ValueError("File exceeds the 200 KB read limit.")
    return target.read_text(encoding="utf-8")


def read_project_file(path: str) -> str:
    """Read a non-secret source/documentation file from the repository."""
    target = _safe_project_path(path)
    if not target.is_file():
        raise FileNotFoundError(path)
    if target.stat().st_size > MAX_READ_BYTES:
        raise ValueError("Project file exceeds the 200 KB read limit.")
    return target.read_text(encoding="utf-8")


def write_file(path: str, content: str) -> str:
    """Write a draft or proposed patch only inside ./workspace."""
    if not isinstance(content, str) or len(content) > MAX_WRITE_CHARS:
        raise ValueError("Content must be text of at most 100,000 characters.")
    target = _safe_workspace_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    # Resolve again after mkdir to guard against pre-existing symlink parents.
    target = _safe_workspace_path(path)
    target.write_text(content, encoding="utf-8")
    return f"Wrote {len(content)} characters to workspace/{path}"


def list_files(subdir: str = ".") -> list[str]:
    """List files in the private agent workspace, excluding symlinks."""
    base = _safe_workspace_path(subdir)
    if not base.exists():
        return []
    if not base.is_dir():
        raise NotADirectoryError(subdir)
    files = []
    for item in base.rglob("*"):
        if item.is_file() and not item.is_symlink():
            files.append(str(item.relative_to(WORKSPACE_DIR)))
        if len(files) >= 500:
            break
    return sorted(files)


def run_checks(profile: str = "all", timeout: int = 180) -> str:
    """Run only predefined repository checks; arbitrary commands are never accepted."""
    if profile == "all":
        profiles = ["compile", "javascript", "pytest"]
    elif profile in ALLOWED_CHECKS:
        profiles = [profile]
    else:
        raise ValueError(f"Unknown check profile: {profile}")
    timeout = max(5, min(int(timeout), 180))
    output: list[str] = []
    for name in profiles:
        proc = subprocess.run(
            ALLOWED_CHECKS[name],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
            check=False,
        )
        output.append(
            f"[{name}] exit_code={proc.returncode}\n"
            f"stdout:\n{proc.stdout[-6000:]}\n"
            f"stderr:\n{proc.stderr[-3000:]}"
        )
        if proc.returncode:
            break
    return "\n\n".join(output)


def _assert_public_https_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Only public HTTPS URLs without embedded credentials are allowed.")
    if parsed.port not in (None, 443):
        raise ValueError("Only the standard HTTPS port is allowed.")
    host = parsed.hostname.lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise ValueError("Local network addresses are not allowed.")
    try:
        addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError("The URL host could not be resolved.") from exc
    for address in addresses:
        ip = ipaddress.ip_address(address[4][0])
        if not ip.is_global:
            raise ValueError("Private, loopback, and reserved network addresses are blocked.")


def github_get_repo(owner: str, repo: str) -> dict[str, Any]:
    """Fetch public GitHub repository metadata without exposing write credentials."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", owner) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", repo):
        raise ValueError("Invalid GitHub owner or repository name.")
    response = requests.get(
        f"https://api.github.com/repos/{owner}/{repo}",
        headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"},
        timeout=15,
        allow_redirects=False,
    )
    response.raise_for_status()
    data = response.json()
    return {
        "full_name": data.get("full_name"),
        "description": data.get("description"),
        "default_branch": data.get("default_branch"),
        "language": data.get("language"),
        "stars": data.get("stargazers_count"),
    }


def fetch_url(url: str, max_chars: int = 6000) -> str:
    """Fetch a public HTTPS text page with redirect and response-size limits."""
    _assert_public_https_url(url)
    max_chars = max(200, min(int(max_chars), 12_000))
    response = requests.get(
        url,
        timeout=15,
        headers={"User-Agent": "StoryPulse-CEO/1.0", "Accept": "text/plain,text/html,application/json"},
        allow_redirects=False,
        stream=True,
    )
    if 300 <= response.status_code < 400:
        raise ValueError("Redirects are blocked for safety.")
    response.raise_for_status()
    content_type = response.headers.get("content-type", "").lower()
    if not any(kind in content_type for kind in ("text/", "application/json", "application/xml")):
        raise ValueError("Only text-based public pages can be fetched.")
    chunks: list[bytes] = []
    total = 0
    for chunk in response.iter_content(1024):
        if not chunk:
            continue
        total += len(chunk)
        if total > 100_000:
            raise ValueError("Response exceeds the 100 KB fetch limit.")
        chunks.append(chunk)
    return b"".join(chunks).decode(response.encoding or "utf-8", errors="replace")[:max_chars]


TOOL_REGISTRY = {
    "read_file": read_file,
    "read_project_file": read_project_file,
    "write_file": write_file,
    "list_files": list_files,
    "run_checks": run_checks,
    "github_get_repo": github_get_repo,
    "fetch_url": fetch_url,
}

TOOL_DECLARATIONS = [
    {
        "type": "function",
        "name": "read_file",
        "description": "Read a UTF-8 file inside the private ./workspace folder.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    },
    {
        "type": "function",
        "name": "read_project_file",
        "description": "Read a non-secret project source or documentation file. Read-only.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    },
    {
        "type": "function",
        "name": "write_file",
        "description": "Create or overwrite a UTF-8 draft file only inside ./workspace; cannot edit project source files.",
        "parameters": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"],
        },
    },
    {
        "type": "function",
        "name": "list_files",
        "description": "List files inside the private ./workspace folder.",
        "parameters": {"type": "object", "properties": {"subdir": {"type": "string"}}},
    },
    {
        "type": "function",
        "name": "run_checks",
        "description": "Run only the predefined compile, JavaScript syntax, or pytest checks. Never accepts shell commands.",
        "parameters": {
            "type": "object",
            "properties": {
                "profile": {"type": "string", "enum": ["all", "compile", "javascript", "pytest"]},
                "timeout": {"type": "integer"},
            },
        },
    },
    {
        "type": "function",
        "name": "github_get_repo",
        "description": "Read public GitHub repository metadata.",
        "parameters": {
            "type": "object",
            "properties": {"owner": {"type": "string"}, "repo": {"type": "string"}},
            "required": ["owner", "repo"],
        },
    },
    {
        "type": "function",
        "name": "fetch_url",
        "description": "Fetch a public HTTPS text page; local/private network targets and redirects are blocked.",
        "parameters": {
            "type": "object",
            "properties": {"url": {"type": "string"}, "max_chars": {"type": "integer"}},
            "required": ["url"],
        },
    },
]

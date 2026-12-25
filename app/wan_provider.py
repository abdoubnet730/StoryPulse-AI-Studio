"""Alibaba Cloud Model Studio Wan video-generation API adapter.

This adapter submits asynchronous generation tasks and polls task status.
It intentionally does not trigger generation automatically: callers must invoke it
from an explicit user action and verify their account's regional model access.
"""
from __future__ import annotations

import os
from typing import Any
from urllib.parse import urljoin

import httpx


class WanConfigurationError(RuntimeError):
    """Wan API credentials or endpoint are missing/invalid."""


class WanAPIError(RuntimeError):
    """Wan API returned an unsuccessful response."""


def _config() -> tuple[str, str, str]:
    api_key = os.getenv("WAN_API_KEY", "").strip()
    base_url = os.getenv("WAN_API_BASE_URL", "https://dashscope-intl.aliyuncs.com").strip().rstrip("/")
    model = os.getenv("WAN_VIDEO_MODEL", "wan2.6-t2v").strip()
    if not api_key:
        raise WanConfigurationError("WAN_API_KEY is not configured in the server environment.")
    if not base_url.startswith("https://"):
        raise WanConfigurationError("WAN_API_BASE_URL must be an HTTPS endpoint for your Alibaba region.")
    if not model:
        raise WanConfigurationError("WAN_VIDEO_MODEL must be configured.")
    return api_key, base_url, model


def submit_text_to_video(
    prompt: str,
    *,
    resolution: str = "720P",
    ratio: str = "9:16",
    duration: int = 5,
    watermark: bool = True,
) -> dict[str, Any]:
    """Submit a Wan text-to-video task; returns task ID and provider status."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("A non-empty video prompt is required.")
    if len(prompt) > 2000:
        raise ValueError("Video prompt must be at most 2,000 characters.")
    if resolution not in {"480P", "720P", "1080P"}:
        raise ValueError("resolution must be 480P, 720P, or 1080P.")
    if ratio not in {"9:16", "16:9", "1:1", "4:3", "3:4"}:
        raise ValueError("Unsupported aspect ratio.")
    if not isinstance(duration, int) or duration < 2 or duration > 15:
        raise ValueError("duration must be an integer from 2 to 15 seconds.")

    api_key, base_url, model = _config()
    endpoint = urljoin(base_url + "/", "api/v1/services/aigc/video-generation/video-synthesis")
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "X-DashScope-Async": "enable",
    }
    payload = {
        "model": model,
        "input": {"prompt": prompt.strip()},
        "parameters": {
            "resolution": resolution,
            "ratio": ratio,
            "duration": duration,
            "watermark": bool(watermark),
        },
    }
    try:
        response = httpx.post(endpoint, headers=headers, json=payload, timeout=45.0)
    except httpx.HTTPError as exc:
        raise WanAPIError(f"Could not reach Alibaba Wan endpoint: {type(exc).__name__}") from exc
    if response.status_code >= 400:
        # Avoid returning provider response text, which could contain sensitive details.
        raise WanAPIError(f"Wan task submission failed with HTTP {response.status_code}.")
    try:
        data = response.json()
    except ValueError as exc:
        raise WanAPIError("Wan returned an invalid JSON response.") from exc
    task_id = data.get("output", {}).get("task_id")
    if not task_id:
        raise WanAPIError("Wan response did not include a task ID.")
    return {"task_id": str(task_id), "provider": "alibaba-wan", "model": model,
            "status": data.get("output", {}).get("task_status", "PENDING")}


def get_task_status(task_id: str) -> dict[str, Any]:
    """Read the status of an existing Wan task; does not submit another task."""
    if not isinstance(task_id, str) or not task_id.strip() or len(task_id) > 200:
        raise ValueError("A valid task ID is required.")
    api_key, base_url, _model = _config()
    endpoint = urljoin(base_url + "/", f"api/v1/tasks/{task_id.strip()}")
    try:
        response = httpx.get(
            endpoint,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=30.0,
        )
    except httpx.HTTPError as exc:
        raise WanAPIError(f"Could not reach Alibaba Wan task endpoint: {type(exc).__name__}") from exc
    if response.status_code >= 400:
        raise WanAPIError(f"Wan task status request failed with HTTP {response.status_code}.")
    try:
        data = response.json()
    except ValueError as exc:
        raise WanAPIError("Wan returned an invalid JSON response.") from exc
    output = data.get("output", {})
    return {
        "task_id": str(output.get("task_id", task_id)),
        "status": output.get("task_status", "UNKNOWN"),
        "video_url": output.get("video_url"),
        "request_id": data.get("request_id"),
        "code": output.get("code"),
        "message": output.get("message"),
    }

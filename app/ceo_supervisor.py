"""Read-only CEO supervisor for StoryPulse operations."""
from __future__ import annotations

def build_ceo_report(snapshot: dict) -> dict:
    channels = snapshot.get("channels", [])
    jobs = snapshot.get("jobs", {})
    statuses = jobs.get("statuses", {})
    total = int(jobs.get("total", 0))
    scripted = int(jobs.get("scripted", 0))
    rendered = int(jobs.get("rendered", 0))
    failed = int(statuses.get("failed", 0))
    review = int(statuses.get("review", 0))
    enabled = sum(1 for c in channels if c.get("enabled"))
    arabic = sum(1 for c in channels if c.get("enabled") and c.get("language") == "Arabic")
    english = sum(1 for c in channels if c.get("enabled") and c.get("language") == "English")
    priorities = []
    if not snapshot.get("ai_requests_enabled"):
        priorities.append({"priority":"high","title":"AI generation is locked","action":"Keep the zero-cost lock in place until an eligible account holder checks provider pricing and usage limits."})
    if not snapshot.get("ffmpeg_available"):
        priorities.append({"priority":"high","title":"Video rendering is unavailable","action":"Check FFmpeg availability in the deployed container before scheduling production."})
    if failed:
        priorities.append({"priority":"high","title":"Resolve failed episodes","action":f"Inspect {failed} failed episode(s) and their error messages before adding more work."})
    if review:
        priorities.append({"priority":"medium","title":"Review rendered episodes","action":f"Quality-check {review} episode(s) awaiting review; publishing remains a separate human-approved step."})
    if not snapshot.get("publishing_connected"):
        priorities.append({"priority":"medium","title":"Publishing is not connected","action":"Do not attempt automated posting until permitted platform accounts and official API authorization are configured."})
    if not priorities:
        priorities.append({"priority":"low","title":"Maintain quality checks","action":"Review scripts, captions, rendering quality and platform compliance before each release."})
    return {
        "agent":"StoryPulse CEO Supervisor","mode":"read_only",
        "summary":f"{enabled} active channels ({arabic} Arabic, {english} English); {total} episodes, {scripted} scripts, {rendered} rendered videos, {review} awaiting review and {failed} failed.",
        "metrics":{"active_channels":enabled,"arabic_channels":arabic,"english_channels":english,"episodes":total,"scripts":scripted,"rendered_videos":rendered,"awaiting_review":review,"failed":failed},
        "priorities":priorities,
        "guardrails":["No publishing or scheduling actions","No spending or paid API activation","No account, credential or environment-variable changes","Recommendations require human review"]
    }

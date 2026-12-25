"""Trigger the deployed StoryPulse research flow.

Set WORKFLOW_SLUG to the Render Workflow service slug before running.
RENDER_API_KEY must be set in the local environment; never commit it.
"""
from __future__ import annotations

import json
import os
import sys

from render import Render

topic = " ".join(sys.argv[1:]).strip() or "short-form storytelling channel strategy"
workflow_slug = os.environ.get("WORKFLOW_SLUG", "storypulse-workflows")
client = Render()
result = client.workflows.run_flow(f"{workflow_slug}/research_agent", [topic])
print(json.dumps({"status": result.status, "results": result.results}, indent=2, default=str))

# StoryPulse Render Workflows starter

This folder is a separate Render Workflow service. It does not replace or change the StoryPulse web service.

## Demonstrated features

- `research_agent` is a durable Flow with named, checkpointed `ctx.step` calls.
- `ctx.sleep("10s")` demonstrates a durable wait.
- `ctx.invoke(analyze_sources, ...)` invokes a separately registered Task.
- The Task has bounded retries; a failed invocation falls back to a checkpointed analysis step.
- Deterministic sample data means no AI key is needed.

Python 3.11+ and Render CLI 2.42.0+ are required for local validation of sleep and task invocation.

## Windows PowerShell: install dependencies

From this directory:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
render --version
```

If the Render CLI is missing, install it with:

```powershell
winget install render.cli
```

Open a new PowerShell window if `render` is not found. Confirm the CLI is version 2.42.0 or newer.

## Local validation

Terminal 1:

```powershell
cd workflows
.\.venv\Scripts\Activate.ps1
render workflows dev -- python main.py
```

Terminal 2:

```powershell
cd workflows
render workflows flows list --local -o text
render workflows start research_agent --local --input='["StoryPulse channel strategy"]' -o json
```

Copy the returned run ID and inspect it:

```powershell
render workflows tasks runs show RUN_ID --local -o json
```

Confirm the result includes source notes, analysis findings, and a final summary. Stop Terminal 1 with Ctrl+C after the test.

## Trigger after deployment

Set `RENDER_API_KEY` and `WORKFLOW_SLUG` as local environment variables (do not put secrets in this repository), then run:

```powershell
python client.py "short-form storytelling channel strategy"
```

This is a technical demonstration, not an active video publishing or monetization pipeline. Account-specific niche planning and ideation are separate app features to review before implementation.

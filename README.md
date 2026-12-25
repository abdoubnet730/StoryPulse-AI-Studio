# StoryPulse AI Studio

A local-first, queue-based studio for planning original storytelling videos across ten distinct channels.

## Included
- FastAPI backend with SQLite persistence.
- Multi-panel dashboard: Overview, Channels, Production, Insights, and System Settings.
- Channel pause/resume controls, production filters, live queue actions, local production analytics, and public trend-feed viewer.
- Script-to-storyboard preparation using [VISUAL] cues.
- Best-effort Google Trends RSS signals and an AI-assisted 50-episode daily topic planner (five-part series for each of ten channels).
- Readable caption segmentation and downloadable SubRip (.srt) subtitle files.
- Optional OpenAI-compatible text generation through a local FreeLLMAPI gateway.
- Official TikTok, Instagram Reels and YouTube publishing adapters with credential checks, explicit per-job consent, publishing history and a persistent scheduled-publication worker.
- Safe defaults: no posting without account credentials and explicit consent, AI calls locked off until a zero-cost provider route is confirmed, no secrets committed.

**Included:** local MP4 rendering from original motion-card storyboards, speech narration (free Edge TTS by default or a local system voice), and downloadable SRT captions. Rendering is 1080p vertical by default, using free local FFmpeg rendering; change `VIDEO_RESOLUTION=720p` in `.env` if exports are too slow on the computer. The generated scenes are designed motion cards, not stock footage or generative video. Social publishing adapters are included but remain disconnected until you authorize official platform credentials. TikTok and YouTube can publish local rendered files; Instagram Reels requires a publicly reachable HTTPS media URL from your own media host. Scheduled posts run only while the local app is running. The current supported deployment is a private local Windows workspace; do not expose this app to the public internet because authentication and multi-user access controls are not implemented. Cloud deployment requires a security and persistent-storage upgrade first.

## Windows setup
Requires Python 3.10+ and an internet connection for the first dependency install and default Edge TTS voice generation. Double-click `start_windows.bat` to create the virtual environment, install dependencies, create `.env`, and start the local dashboard. Keep its terminal window open while using the studio.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
uvicorn app.main:app --reload
```
Open http://127.0.0.1:8000.

## Optional FreeLLMAPI
Set `AI_BASE_URL=http://localhost:3001/v1`, `AI_API_KEY` to your local gateway key, and `AI_MODEL` to an ID returned by `/v1/models`. Keep the key only in `.env`; never commit it or paste it into chat. AI calls are disabled by default. Set `AI_ALLOW_REQUESTS=true` only after confirming that the configured gateway/model is genuinely free; a local gateway does not guarantee a free upstream provider. AI calls occur only when you manually trigger planning or script generation. The daily topic planner creates 50 planned topics only; it does not generate 50 scripts or promise 50 completed exports. The local machine processes renders one at a time.

## API
`/api/health`, `/api/preflight`, `/api/trends`, `/api/analytics`, `/api/batch/plan`, `/api/channels`, `PATCH /api/channels/{channel_id}`, `/api/jobs`, `/api/settings/status`, `POST /api/jobs`, `PATCH /api/jobs/{job_id}`, `POST /api/scripts/generate`, `POST /api/jobs/{job_id}/generate-script`, `POST /api/jobs/{job_id}/render`, `GET /api/jobs/{job_id}/render`, and `GET /api/jobs/{job_id}/video`. API docs: `/docs`. Asset preparation: `POST /api/jobs/{job_id}/prepare`; asset preview: `GET /api/jobs/{job_id}/assets`; subtitle download: `GET /api/jobs/{job_id}/captions.srt`.

The ten initial channels are two Arabic and eight English concepts. Jobs move through planned, scripted, queued, rendering, review, and failed states. Publishing uses official APIs and requires each platform's developer-app approval, scopes and account authorization. TikTok Direct Post remains private until the app passes TikTok's audit. Instagram Reels requires an eligible professional account and publicly reachable media URL. Review content and rights before scheduling; scheduling records your explicit consent. Edge TTS requires an internet connection; local TTS requires a supported system voice. Rendered files are saved under `exports/`. Review all scripts and media rights before posting.
## Social publishing setup
The Publishing panel shows whether credentials are configured. Add tokens only to your local `.env` file; never paste them into chat or commit them to GitHub.
- TikTok: register an app in the TikTok developer portal, add Content Posting API, obtain the required posting scope and authorize the account. Direct posting may remain private until TikTok audits the app.
- Instagram: use the official Instagram API with Instagram Login, an eligible Professional account and the content-publishing permission. The rendered MP4 must be available at a public HTTPS URL when publishing a Reel.
- YouTube: enable YouTube Data API v3 in a Google Cloud project and use OAuth credentials with the `youtube.upload` scope. Store the refresh token and client credentials locally.
Scheduling is stored in the local SQLite database and is processed while StoryPulse is running. It is not a cloud scheduler and cannot run while the PC is off or the app is closed. Platform approvals, account age rules and terms still apply.

## Optional Gemini CEO agent
StoryPulse includes an opt-in Gemini orchestration CLI with planner, coder, writer, and independent QA roles. It is separate from the FreeLLMAPI gateway used for video scripts and topic planning.

### Local Windows setup
1. Install the project requirements: `pip install -r requirements.txt`.
2. Copy `.env.example` to `.env` if you have not already done so.
3. Add your Gemini API key to the local `.env` file as `GEMINI_API_KEY=...`. Keep the key private and never commit it.
4. Optionally set `GEMINI_MODEL=gemini-3.5-flash`.
5. Run `python -m app.ceo_agent` from the project folder.

The agent reads the task list from `tasks.json`, records task status, and uses a private `workspace/` folder for draft files. Its project reader is read-only, excludes secrets and private runtime folders, and its write tool cannot modify application source. Its verification tool accepts only the named compile, JavaScript syntax, and pytest profiles; arbitrary shell commands are not exposed. The agent cannot publish videos, authorize social accounts, or make purchases.

### Optional GitHub Actions run
The workflow `.github/workflows/ceo-automation.yml` runs only when manually started from the repository Actions tab. Add `GEMINI_API_KEY` as a repository Actions secret before starting it. You can optionally add a repository variable named `GEMINI_MODEL`. The workflow runs the normal checks first and stores task results and workspace drafts as a short-lived workflow artifact. It is intentionally not scheduled, so it does not make unattended model calls or consume API quota in the background.

Gemini API usage may be billable depending on the Google AI project, model, and current quota/pricing. Check the account's limits before enabling it. The CEO agent is a local/manual assistant, not a continuously running employee or a guarantee of autonomous production.

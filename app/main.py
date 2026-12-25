from __future__ import annotations
import os, sqlite3, uuid, json, re, asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from fastapi import BackgroundTasks
from fastapi.responses import FileResponse
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from app.pipeline import prepare_assets
from app.renderer import render_video, renderer_status, RENDER_LOCK
from app.trends import get_trends
from app.publishing import publish as publish_video, provider_status, tiktok_creator_info

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
DB_PATH = Path(os.getenv("DATABASE_PATH", "./data/storypulse.db"))
if not DB_PATH.is_absolute():
    DB_PATH = ROOT / DB_PATH
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
CHANNELS = [
    ("arabic-mysteries","حكايات وأسرار","Mysteries and historical storytelling","Arabic"),
    ("arabic-science","علوم مدهشة","Science, technology and fascinating facts","Arabic"),
    ("ai-future","Future Signals","AI and future technology","English"),
    ("space","Beyond the Stars","Space and astronomy","English"),
    ("history","Hidden History","Historical mysteries","English"),
    ("business","Build & Grow","Business and entrepreneurship","English"),
    ("psychology","Human Patterns","Psychology and human behavior","English"),
    ("wildlife","Wild Earth","Wildlife and nature","English"),
    ("discoveries","Curious World","Unusual discoveries and facts","English"),
    ("inventions","Tomorrow Lab","Inventions and futuristic concepts","English"),
]

def ai_requests_enabled() -> bool:
    return os.getenv("AI_ALLOW_REQUESTS", "false").lower() == "true"


def ai_configured() -> bool:
    return bool(os.getenv("GEMINI_API_KEY"))


def generate_ai_text(prompt: str, temperature: float = 0.7) -> tuple[str, str]:
    """Generate with Gemini; callers must first respect the AI request safety lock."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured.")
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(model=model, contents=prompt,
        config=types.GenerateContentConfig(temperature=temperature))
    result = (getattr(response, "text", None) or "").strip()
    if not result:
        raise RuntimeError("Gemini returned an empty response.")
    return result, model

def connect():
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    return db

def init_db():
    with connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS channels (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, niche TEXT NOT NULL,
            language TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1)""")
        db.execute("""CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY, channel_id TEXT NOT NULL, topic TEXT NOT NULL,
            episode INTEGER NOT NULL DEFAULT 1, target_seconds INTEGER NOT NULL DEFAULT 60,
            status TEXT NOT NULL DEFAULT 'planned', script TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            storyboard TEXT NOT NULL DEFAULT '[]', captions_srt TEXT NOT NULL DEFAULT '',
            render_path TEXT NOT NULL DEFAULT '', render_error TEXT NOT NULL DEFAULT '',
            render_resolution TEXT NOT NULL DEFAULT '', render_duration REAL NOT NULL DEFAULT 0)""")
        db.execute("""CREATE TABLE IF NOT EXISTS publications (
            id TEXT PRIMARY KEY, job_id TEXT NOT NULL, platform TEXT NOT NULL,
            status TEXT NOT NULL, platform_post_id TEXT NOT NULL DEFAULT '',
            error TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS publication_queue (
            id TEXT PRIMARY KEY, job_id TEXT NOT NULL, platforms_json TEXT NOT NULL,
            caption TEXT NOT NULL, privacy TEXT NOT NULL, public_video_url TEXT NOT NULL DEFAULT '',
            scheduled_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'scheduled',
            results_json TEXT NOT NULL DEFAULT '{}', error TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
        columns = {r["name"] for r in db.execute("PRAGMA table_info(jobs)")}
        if "storyboard" not in columns:
            db.execute("ALTER TABLE jobs ADD COLUMN storyboard TEXT NOT NULL DEFAULT '[]'")
        if "captions_srt" not in columns:
            db.execute("ALTER TABLE jobs ADD COLUMN captions_srt TEXT NOT NULL DEFAULT ''")
        for column, declaration in {
            "render_path": "TEXT NOT NULL DEFAULT ''",
            "render_error": "TEXT NOT NULL DEFAULT ''",
            "render_resolution": "TEXT NOT NULL DEFAULT ''",
            "render_duration": "REAL NOT NULL DEFAULT 0",
        }.items():
            if column not in columns:
                db.execute(f"ALTER TABLE jobs ADD COLUMN {column} {declaration}")
        for row in CHANNELS:
            db.execute("INSERT OR IGNORE INTO channels(id,name,niche,language) VALUES(?,?,?,?)", row)

init_db()
app = FastAPI(title="StoryPulse AI Studio", version="0.1.0")
from app.deployment_auth import DeploymentBasicAuthMiddleware
app.add_middleware(DeploymentBasicAuthMiddleware)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

class JobCreate(BaseModel):
    channel_id: str
    topic: str = Field(min_length=3, max_length=240)
    episode: int = Field(default=1, ge=1, le=5)
    target_seconds: int = Field(default=60, ge=60, le=900)

class JobUpdate(BaseModel):
    status: Optional[str] = None
    script: Optional[str] = None

class ChannelUpdate(BaseModel):
    enabled: bool


class PublishRequest(BaseModel):
    platforms: list[str] = Field(min_length=1, max_length=3)
    consent: bool
    caption: str = Field(default="", max_length=2200)
    privacy: str = "SELF_ONLY"
    public_video_url: str = ""

class SchedulePublishRequest(PublishRequest):
    scheduled_at: str

class BatchPlanRequest(BaseModel):
    target_seconds: int = Field(default=60, ge=60, le=900)

class ScriptRequest(BaseModel):
    channel_id: str
    topic: str = Field(min_length=3, max_length=240)
    episode: int = Field(default=1, ge=1, le=5)
    series_context: str = ""
    target_seconds: int = Field(default=60, ge=60, le=900)

@app.get("/", response_class=HTMLResponse)
def home():
    return (ROOT / "static" / "index.html").read_text(encoding="utf-8")

@app.get("/api/trends")
def trends():
    return get_trends()

@app.post("/api/batch/plan")
def plan_daily_batch(payload: BatchPlanRequest):
    if not ai_requests_enabled():
        raise HTTPException(403, "AI calls are disabled by the zero-cost safety lock. Enable AI_ALLOW_REQUESTS only after confirming your gateway route is free.")
    if not ai_configured():
        raise HTTPException(503, "Add GEMINI_API_KEY to the Render environment.")
    with connect() as db:
        channels = [dict(r) for r in db.execute("SELECT * FROM channels WHERE enabled=1 ORDER BY id")]
    if not channels:
        raise HTTPException(400, "Enable at least one channel before planning a batch.")
    trend_data = get_trends()
    arabic_trend_titles = [x["title"] for x in trend_data["arabic"]["items"][:30]]
    english_trend_titles = [x["title"] for x in trend_data["english"]["items"][:30]]
    try:
        prompt = f"""Create a one-day original short-form video slate for exactly these enabled channels.
For EACH channel create one five-episode mini-series, with five distinct episode topics in a logical sequence.
Keep each topic within that channel's niche and language. Use current trend signals only when genuinely relevant; never force an unrelated trend.
Return only valid JSON as an array of objects: {{\"channel_id\":\"exact supplied id\",\"series_title\":\"...\",\"episodes\":[\"...\",\"...\",\"...\",\"...\",\"...\"]}}.
There must be exactly ten objects and exactly five episode titles per object. No markdown.
Channels: {json.dumps(channels, ensure_ascii=False)}
Arabic-market trend signals (ONLY for Arabic channels): {json.dumps(arabic_trend_titles, ensure_ascii=False)}
Global-English trend signals (ONLY for English channels): {json.dumps(english_trend_titles, ensure_ascii=False)}
Never mix these trend pools. Use only the matching language pool for each channel.
"""
        raw, model = generate_ai_text(prompt, temperature=0.65)
        if raw.startswith(chr(96)*3): raw=raw.split("\n",1)[1].rsplit(chr(96)*3,1)[0].strip()
        plans=json.loads(raw)
        by_id={c["id"]:c for c in channels}
        if not isinstance(plans,list): raise ValueError("The model response was not a JSON list.")
        created=[]; now=datetime.now(timezone.utc).isoformat(); used=set()
        for plan in plans:
            channel_id=str(plan.get("channel_id",""))
            if channel_id not in by_id or channel_id in used: continue
            episodes=plan.get("episodes")
            if not isinstance(episodes,list) or len(episodes)!=5: continue
            series_title=str(plan.get("series_title","")).strip()[:180]
            if not series_title: continue
            used.add(channel_id)
            for episode_number,title in enumerate(episodes,start=1):
                topic=f"{series_title} — {str(title).strip()}"[:240]
                if len(topic)<3: continue
                job_id=str(uuid.uuid4())
                db.execute("INSERT INTO jobs(id,channel_id,topic,episode,target_seconds,status,created_at,updated_at) VALUES(?,?,?,?,?,'planned',?,?)",(job_id,channel_id,topic,episode_number,payload.target_seconds,now,now))
                created.append({"id":job_id,"channel_id":channel_id,"episode":episode_number,"topic":topic})
        expected_count = len(channels) * 5
        if len(created) != expected_count: raise HTTPException(502,f"Topic planner returned {len(created)} of {expected_count} valid episodes. No batch was accepted.")
        return {"created":len(created),"channels":len(by_id),"jobs":created,"trend_signals_used":{"arabic":len(arabic_trend_titles),"english":len(english_trend_titles)},"trend_source":trend_data["source"],"trend_feed_partial":trend_data["partial"]}
    except HTTPException: raise
    except Exception as exc: raise HTTPException(502,f"Batch planning failed: {type(exc).__name__}: {exc}")

@app.get("/api/preflight")
def preflight():
    render = renderer_status()
    return {
        "database": "connected",
        "ffmpeg": render.get("available", False),
        "ffmpeg_version": render.get("version", ""),
        "video_resolution": os.getenv("VIDEO_RESOLUTION", "1080p"),
        "tts_provider": os.getenv("TTS_PROVIDER", "edge"),
        "ai_configured": ai_configured(),
        "publishing_connected": any(provider_status().values()),
        "publishing_providers": provider_status(),
        "automatic_spending": False,
        "ai_requests_enabled": ai_requests_enabled(),
    }

@app.get("/api/health")
def health():
    with connect() as db:
        db.execute("SELECT 1")
    return {"status":"ok","database":"connected","app":"StoryPulse AI Studio"}

@app.get("/api/channels")
def list_channels():
    with connect() as db:
        return [dict(r) for r in db.execute("SELECT * FROM channels ORDER BY id")]

@app.get("/api/jobs")
def list_jobs():
    with connect() as db:
        return [dict(r) for r in db.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT 200")]

@app.get("/api/analytics")
def analytics():
    with connect() as db:
        totals = {r["status"]: r["count"] for r in db.execute("SELECT status, COUNT(*) AS count FROM jobs GROUP BY status")}
        by_channel = [dict(r) for r in db.execute("""SELECT c.id,c.name,c.language,c.enabled,COUNT(j.id) AS episodes,SUM(CASE WHEN j.status='completed' THEN 1 ELSE 0 END) AS completed,SUM(CASE WHEN j.status='review' THEN 1 ELSE 0 END) AS awaiting_review,SUM(CASE WHEN j.status='failed' THEN 1 ELSE 0 END) AS failed FROM channels c LEFT JOIN jobs j ON j.channel_id=c.id GROUP BY c.id ORDER BY c.id""")]
        total = db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        rendered = db.execute("SELECT COUNT(*) FROM jobs WHERE render_path != ''").fetchone()[0]
        scripted = db.execute("SELECT COUNT(*) FROM jobs WHERE TRIM(script) != ''").fetchone()[0]
    return {"total_episodes":total,"rendered_videos":rendered,"scripted_episodes":scripted,"statuses":totals,"channels":by_channel}

@app.patch("/api/channels/{channel_id}")
def update_channel(channel_id: str, payload: ChannelUpdate):
    with connect() as db:
        row = db.execute("SELECT * FROM channels WHERE id=?", (channel_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Channel not found")
        db.execute("UPDATE channels SET enabled=? WHERE id=?", (1 if payload.enabled else 0, channel_id))
        return dict(db.execute("SELECT * FROM channels WHERE id=?", (channel_id,)).fetchone())

@app.post("/api/jobs")
def create_job(payload: JobCreate):
    with connect() as db:
        if not db.execute("SELECT id FROM channels WHERE id=?", (payload.channel_id,)).fetchone():
            raise HTTPException(404, "Channel not found")
        job_id, now = str(uuid.uuid4()), datetime.now(timezone.utc).isoformat()
        db.execute("""INSERT INTO jobs(id,channel_id,topic,episode,target_seconds,status,created_at,updated_at)
                      VALUES(?,?,?,?,?,'planned',?,?)""",
                   (job_id,payload.channel_id,payload.topic,payload.episode,payload.target_seconds,now,now))
        return dict(db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())

@app.patch("/api/jobs/{job_id}")
def update_job(job_id: str, payload: JobUpdate):
    allowed = {"planned","scripted","queued","rendering","review","completed","paused","failed"}
    if payload.status is not None and payload.status not in allowed:
        raise HTTPException(400, "Unsupported status")
    with connect() as db:
        row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Job not found")
        status = payload.status if payload.status is not None else row["status"]
        script = payload.script if payload.script is not None else row["script"]
        db.execute("UPDATE jobs SET status=?,script=?,updated_at=? WHERE id=?",
                   (status,script,datetime.now(timezone.utc).isoformat(),job_id))
        return dict(db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())


@app.post("/api/jobs/{job_id}/prepare")
def prepare_job_assets(job_id: str):
    with connect() as db:
        row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Job not found")
        if not row["script"].strip():
            raise HTTPException(400, "Generate or save a script before preparing assets")
        try:
            assets = prepare_assets(row["script"], row["target_seconds"])
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        db.execute("UPDATE jobs SET storyboard=?,captions_srt=?,status='queued',updated_at=? WHERE id=?",
                   (json.dumps(assets["storyboard"], ensure_ascii=False), assets["srt"],
                    datetime.now(timezone.utc).isoformat(), job_id))
        return {"job_id": job_id, **assets}

@app.get("/api/jobs/{job_id}/assets")
def get_job_assets(job_id: str):
    with connect() as db:
        row = db.execute("SELECT id,storyboard,captions_srt FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Job not found")
        return {"job_id": job_id, "storyboard": json.loads(row["storyboard"]), "srt": row["captions_srt"]}


@app.get("/api/jobs/{job_id}/captions.srt")
def download_captions(job_id: str):
    with connect() as db:
        row = db.execute("SELECT captions_srt FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Job not found")
        if not row["captions_srt"]:
            raise HTTPException(404, "Captions have not been prepared")
        return PlainTextResponse(row["captions_srt"], media_type="application/x-subrip",
                                 headers={"Content-Disposition": f'attachment; filename="storypulse-{job_id}.srt"'})


def _render_job(job_id: str) -> None:
    try:
        with connect() as db:
            row = db.execute("SELECT j.*,c.name AS channel_name,c.language AS channel_language FROM jobs j JOIN channels c ON c.id=j.channel_id WHERE j.id=?", (job_id,)).fetchone()
            if not row:
                return
            if not row["storyboard"] or not row["captions_srt"]:
                assets = prepare_assets(row["script"], row["target_seconds"])
                storyboard = assets["storyboard"]
                captions = assets["captions"]
                db.execute("UPDATE jobs SET storyboard=?,captions_srt=? WHERE id=?",
                           (json.dumps(storyboard, ensure_ascii=False), assets["srt"], job_id))
            else:
                storyboard = json.loads(row["storyboard"])
                raw = prepare_assets(row["script"], row["target_seconds"])
                captions = raw["captions"]
        resolution = os.getenv("VIDEO_RESOLUTION", "1080p").lower()
        if resolution not in {"720p", "1080p"}:
            resolution = "1080p"
        output = ROOT / "exports" / job_id / f"storypulse-{job_id}.mp4"
        with RENDER_LOCK:
            result = render_video(row["script"], storyboard, captions, row["channel_name"],
                                  row["channel_language"], output, resolution, row["target_seconds"])
        with connect() as db:
            db.execute("UPDATE jobs SET status='review',render_path=?,render_error='',render_resolution=?,render_duration=?,updated_at=? WHERE id=?",
                       (result["video_path"], result["resolution"], result["duration_seconds"],
                        datetime.now(timezone.utc).isoformat(), job_id))
    except Exception as exc:
        with connect() as db:
            db.execute("UPDATE jobs SET status='failed',render_error=?,updated_at=? WHERE id=?",
                       (f"{type(exc).__name__}: {exc}"[:1800],
                        datetime.now(timezone.utc).isoformat(), job_id))

@app.post("/api/jobs/{job_id}/render", status_code=202)
def start_render(job_id: str, background_tasks: BackgroundTasks):
    status = renderer_status()
    if not status["available"]:
        raise HTTPException(503, "FFmpeg is not available. Reinstall requirements or configure FFMPEG_PATH.")
    with connect() as db:
        row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Job not found")
        if not row["script"].strip():
            raise HTTPException(400, "Generate or save a script before rendering")
        if row["status"] == "rendering":
            raise HTTPException(409, "This episode is already rendering")
        db.execute("UPDATE jobs SET status='rendering',render_error='',updated_at=? WHERE id=?",
                   (datetime.now(timezone.utc).isoformat(), job_id))
    background_tasks.add_task(_render_job, job_id)
    return {"job_id":job_id,"status":"rendering","message":"Render queued in the local background worker."}

@app.get("/api/jobs/{job_id}/render")
def render_status(job_id: str):
    with connect() as db:
        row = db.execute("SELECT id,status,render_path,render_error,render_resolution,render_duration FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Job not found")
        return dict(row)

@app.get("/api/jobs/{job_id}/video")
def download_video(job_id: str):
    with connect() as db:
        row = db.execute("SELECT render_path FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Job not found")
        if not row["render_path"]:
            raise HTTPException(404, "This episode has no rendered video yet")
        video = Path(row["render_path"]).resolve()
        export_root = (ROOT / "exports").resolve()
        if not video.is_relative_to(export_root) or not video.is_file():
            raise HTTPException(404, "Rendered video file is unavailable")
        return FileResponse(video, media_type="video/mp4", filename=video.name)


@app.get("/api/publishing/tiktok/creator-info")
def publishing_tiktok_creator_info():
    try:
        info = tiktok_creator_info()
        return {k: info.get(k) for k in ("creator_username", "creator_nickname", "privacy_level_options", "comment_disabled", "duet_disabled", "stitch_disabled", "max_video_post_duration_sec")}
    except Exception as exc:
        raise HTTPException(503, str(exc)[:1000])

@app.get("/api/publishing/status")
def publishing_status():
    with connect() as db:
        history = [dict(r) for r in db.execute("SELECT id,job_id,platform,status,platform_post_id,error,created_at FROM publications ORDER BY created_at DESC LIMIT 50")]
        scheduled = [dict(r) for r in db.execute("SELECT id,job_id,platforms_json,scheduled_at,status,error FROM publication_queue ORDER BY scheduled_at DESC LIMIT 50")]
    return {"providers": provider_status(), "history": history, "scheduled": scheduled}

@app.post("/api/jobs/{job_id}/publish")
def publish_job(job_id: str, payload: PublishRequest):
    if not payload.consent:
        raise HTTPException(400, "Explicit consent is required before publishing.")
    platforms = list(dict.fromkeys(payload.platforms))
    if not platforms or any(p not in {"tiktok", "instagram", "youtube"} for p in platforms):
        raise HTTPException(400, "Choose TikTok, Instagram, and/or YouTube.")
    with connect() as db:
        row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Episode not found")
        if row["status"] not in {"review", "completed"} or not row["render_path"]:
            raise HTTPException(400, "Only a rendered, reviewed episode can be published.")
        video_path = row["render_path"]
        caption = payload.caption.strip() or row["topic"]
    results = []
    for platform in platforms:
        pub_id, now = str(uuid.uuid4()), datetime.now(timezone.utc).isoformat()
        try:
            result = publish_video(platform, video_path, caption, payload.privacy, payload.public_video_url)
            with connect() as db:
                db.execute("INSERT INTO publications(id,job_id,platform,status,platform_post_id,error,created_at) VALUES(?,?,?,?,?,?,?)",
                           (pub_id, job_id, platform, result.get("status", "submitted"), result.get("post_id", ""), "", now))
            results.append({"platform": platform, **result})
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"[:1200]
            with connect() as db:
                db.execute("INSERT INTO publications(id,job_id,platform,status,error,created_at) VALUES(?,?,?,'failed',?,?)",
                           (pub_id, job_id, platform, message, now))
            results.append({"platform": platform, "status": "failed", "error": message})
    return {"job_id": job_id, "results": results}

@app.post("/api/jobs/{job_id}/schedule")
def schedule_job_publication(job_id: str, payload: SchedulePublishRequest):
    if not payload.consent:
        raise HTTPException(400, "Explicit consent is required to schedule publication.")
    platforms = list(dict.fromkeys(payload.platforms))
    if not platforms or any(p not in {"tiktok", "instagram", "youtube"} for p in platforms):
        raise HTTPException(400, "Choose at least one supported platform.")
    try:
        scheduled = datetime.fromisoformat(payload.scheduled_at.replace("Z", "+00:00"))
        if scheduled.tzinfo is None:
            raise ValueError("Timezone required")
        scheduled = scheduled.astimezone(timezone.utc)
    except ValueError:
        raise HTTPException(400, "scheduled_at must be an ISO timestamp including a timezone.")
    if (scheduled - datetime.now(timezone.utc)).total_seconds() < 60:
        raise HTTPException(400, "Choose a time at least one minute in the future.")
    with connect() as db:
        row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Episode not found")
        if row["status"] not in {"review", "completed"} or not row["render_path"]:
            raise HTTPException(400, "Only a rendered, reviewed episode can be scheduled.")
        queue_id, now = str(uuid.uuid4()), datetime.now(timezone.utc).isoformat()
        db.execute("INSERT INTO publication_queue(id,job_id,platforms_json,caption,privacy,public_video_url,scheduled_at,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,'scheduled',?,?)",
                   (queue_id, job_id, json.dumps(platforms), payload.caption.strip() or row["topic"], payload.privacy, payload.public_video_url, scheduled.isoformat(), now, now))
    return {"id": queue_id, "status": "scheduled", "scheduled_at": scheduled.isoformat(), "platforms": platforms}

@app.get("/api/publications")
def list_publications():
    with connect() as db:
        return {
            "history": [dict(r) for r in db.execute("SELECT * FROM publications ORDER BY created_at DESC LIMIT 100")],
            "queue": [dict(r) for r in db.execute("SELECT * FROM publication_queue ORDER BY scheduled_at DESC LIMIT 100")]
        }

async def _publication_scheduler():
    while True:
        try:
            now = datetime.now(timezone.utc).isoformat()
            with connect() as db:
                due = [dict(r) for r in db.execute("SELECT * FROM publication_queue WHERE status='scheduled' AND scheduled_at<=? ORDER BY scheduled_at LIMIT 5", (now,))]
                for item in due:
                    db.execute("UPDATE publication_queue SET status='processing',updated_at=? WHERE id=? AND status='scheduled'", (now, item["id"]))
            for item in due:
                results = []
                with connect() as db:
                    job = db.execute("SELECT render_path FROM jobs WHERE id=?", (item["job_id"],)).fetchone()
                if not job:
                    raise RuntimeError("Scheduled episode no longer exists")
                for platform in json.loads(item["platforms_json"]):
                    pub_id, created = str(uuid.uuid4()), datetime.now(timezone.utc).isoformat()
                    try:
                        result = await asyncio.to_thread(publish_video, platform, job["render_path"], item["caption"], item["privacy"], item["public_video_url"])
                        results.append({"platform": platform, **result})
                        with connect() as db:
                            db.execute("INSERT INTO publications(id,job_id,platform,status,platform_post_id,error,created_at) VALUES(?,?,?,?,?,?,?)",
                                       (pub_id, item["job_id"], platform, result.get("status", "submitted"), result.get("post_id", ""), "", created))
                    except Exception as exc:
                        message = str(exc)[:1200]
                        results.append({"platform": platform, "status": "failed", "error": message})
                        with connect() as db:
                            db.execute("INSERT INTO publications(id,job_id,platform,status,error,created_at) VALUES(?,?,?,'failed',?,?)",
                                       (pub_id, item["job_id"], platform, message, created))
                failures = [x for x in results if x.get("status") == "failed"]
                final_status = "partial" if failures and len(failures) < len(results) else "failed" if failures else "completed"
                with connect() as db:
                    db.execute("UPDATE publication_queue SET status=?,results_json=?,error=?,updated_at=? WHERE id=?",
                               (final_status, json.dumps(results), "; ".join(x["error"] for x in failures)[:1800], datetime.now(timezone.utc).isoformat(), item["id"]))
        except Exception:
            pass
        await asyncio.sleep(15)

@app.on_event("startup")
async def start_publication_scheduler():
    asyncio.create_task(_publication_scheduler())

@app.get("/api/settings/status")
def settings_status():
    return {"ai_configured":ai_configured(),
            "ai_provider":"Google Gemini",
            "model":os.getenv("GEMINI_MODEL","gemini-3.5-flash"),
            "model_set":bool(os.getenv("GEMINI_MODEL","gemini-3.5-flash")),
            "ai_requests_enabled":ai_requests_enabled(),
            "publishing":provider_status(),"rendering":renderer_status(),
            "resolution":os.getenv("VIDEO_RESOLUTION","1080p"),"tts_provider":os.getenv("TTS_PROVIDER","edge")}


@app.post("/api/jobs/{job_id}/generate-script")
def generate_job_script(job_id: str):
    with connect() as db:
        row = db.execute("SELECT j.*,c.name AS channel_name,c.niche,c.language FROM jobs j JOIN channels c ON c.id=j.channel_id WHERE j.id=?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Job not found")
    if not ai_requests_enabled():
        raise HTTPException(403, "AI calls are disabled by the zero-cost safety lock. Enable AI_ALLOW_REQUESTS only after confirming your gateway route is free.")
    if not ai_configured():
        raise HTTPException(503, "Add GEMINI_API_KEY to the Render environment.")
    try:
        minimum_words = max(150, int(row["target_seconds"]*2.6))
        prompt = f"""Write an original narrated short-form story script.
Channel: {row['channel_name']} | Niche: {row['niche']} | Language: {row['language']}
Topic: {row['topic']} | Episode: {row['episode']} of a five-part series.
Write at least {minimum_words} spoken words so narration lasts at least {row['target_seconds']} seconds.
Use a compelling opening, factual caution, coherent storytelling, and a natural next-episode tease.
Do not invent quotations or sources. Put concise [VISUAL] directions on separate lines. Return only the script."""
        script, model = generate_ai_text(prompt, temperature=0.7)
        if len(re.sub(r"\[VISUAL\][^\n]*","",script,flags=re.I).split()) < 130:
            raise ValueError("The model returned a script that is too short. Retry generation.")
        with connect() as db:
            db.execute("UPDATE jobs SET script=?,status='scripted',updated_at=? WHERE id=?",
                       (script,datetime.now(timezone.utc).isoformat(),job_id))
        return {"job_id":job_id,"status":"scripted","script":script}
    except Exception as exc:
        raise HTTPException(502,f"Script generation failed: {type(exc).__name__}: {exc}")

@app.post("/api/scripts/generate")
def generate_script(payload: ScriptRequest):
    with connect() as db:
        channel = db.execute("SELECT * FROM channels WHERE id=?", (payload.channel_id,)).fetchone()
    if not channel:
        raise HTTPException(404, "Channel not found")
    if not ai_requests_enabled():
        raise HTTPException(403, "AI calls are disabled by the zero-cost safety lock. Enable AI_ALLOW_REQUESTS only after confirming your gateway route is free.")
    if not ai_configured():
        raise HTTPException(503, "AI is not configured. Add GEMINI_API_KEY to the Render environment.")
    try:
        prompt = f"""Write an original episode script for a short-form storytelling video.
Channel: {channel['name']} | Niche: {channel['niche']} | Language: {channel['language']}
Topic: {payload.topic} | Episode: {payload.episode} of 5
Series context: {payload.series_context or 'Create a coherent five-episode arc.'}
At least {max(130, int(payload.target_seconds*2.6))} spoken words and target approximately {payload.target_seconds} seconds. Start with a strong hook; use a clear progression; be careful with factual claims; invent no quotes or sources. End with a natural next-episode tease. Return only the script with concise [VISUAL] cues on separate lines."""
        script, model = generate_ai_text(prompt, temperature=0.75)
        spoken = re.sub(r"\[VISUAL\][^\n]*", "", script, flags=re.IGNORECASE)
        if len(spoken.split()) < max(130, int(payload.target_seconds*2.6)):
            raise ValueError("The model returned a script shorter than the selected duration requires. Retry generation.")
        return {"script":script, "model":model, "channel_id":payload.channel_id}
    except Exception as exc:
        raise HTTPException(502, f"AI gateway request failed: {type(exc).__name__}: {exc}")


@app.get("/api/ceo/report")
def ceo_supervisor_report():
    """Read-only CEO briefing; optional Gemini enhancement respects the global AI lock."""
    with connect() as db:
        channels = [dict(r) for r in db.execute("SELECT id,name,language,enabled FROM channels ORDER BY language,name")]
        total = db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        scripted = db.execute("SELECT COUNT(*) FROM jobs WHERE TRIM(script) != ''").fetchone()[0]
        rendered = db.execute("SELECT COUNT(*) FROM jobs WHERE render_path != ''").fetchone()[0]
        statuses = {r["status"]: r["count"] for r in db.execute("SELECT status,COUNT(*) AS count FROM jobs GROUP BY status")}
    from app.ceo_supervisor import build_ceo_report
    pre = renderer_status()
    snapshot = {"channels": channels, "jobs": {"total": total, "scripted": scripted, "rendered": rendered, "statuses": statuses},
                "ai_requests_enabled": ai_requests_enabled(), "ffmpeg_available": pre.get("available", False),
                "publishing_connected": any(provider_status().values())}
    report = build_ceo_report(snapshot)
    report["ai_enhanced"] = False
    report["model"] = None
    if ai_requests_enabled() and ai_configured():
        try:
            prompt = ("You are the read-only CEO supervisor for a short-form media production studio. "
                      "Analyze this operational snapshot and return a concise executive briefing with "
                      "summary, top three priorities, risks, and next actions. Do not claim views, revenue, "
                      "virality, or successful publishing without evidence. Do not propose spending or "
                      "execute actions. Preserve the human-approval guardrails. Snapshot: " + json.dumps(report, ensure_ascii=False))
            briefing, model = generate_ai_text(prompt, temperature=0.25)
            report["executive_briefing"] = briefing
            report["ai_enhanced"] = True
            report["model"] = model
        except Exception as exc:
            report["ai_error"] = f"{type(exc).__name__}: {exc}"[:300]
    else:
        report["executive_briefing"] = report["summary"] + " " + " ".join(item["title"] + ": " + item["action"] for item in report["priorities"])
    return report

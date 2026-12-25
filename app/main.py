from __future__ import annotations
import os, sqlite3, uuid, json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from app.pipeline import prepare_assets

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
            storyboard TEXT NOT NULL DEFAULT '[]', captions_srt TEXT NOT NULL DEFAULT '')""")
        columns = {r["name"] for r in db.execute("PRAGMA table_info(jobs)")}
        if "storyboard" not in columns:
            db.execute("ALTER TABLE jobs ADD COLUMN storyboard TEXT NOT NULL DEFAULT '[]'")
        if "captions_srt" not in columns:
            db.execute("ALTER TABLE jobs ADD COLUMN captions_srt TEXT NOT NULL DEFAULT ''")
        for row in CHANNELS:
            db.execute("INSERT OR IGNORE INTO channels(id,name,niche,language) VALUES(?,?,?,?)", row)

init_db()
app = FastAPI(title="StoryPulse AI Studio", version="0.1.0")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

class JobCreate(BaseModel):
    channel_id: str
    topic: str = Field(min_length=3, max_length=240)
    episode: int = Field(default=1, ge=1, le=5)
    target_seconds: int = Field(default=60, ge=60, le=900)

class JobUpdate(BaseModel):
    status: Optional[str] = None
    script: Optional[str] = None

class ScriptRequest(BaseModel):
    channel_id: str
    topic: str = Field(min_length=3, max_length=240)
    episode: int = Field(default=1, ge=1, le=5)
    series_context: str = ""

@app.get("/", response_class=HTMLResponse)
def home():
    return (ROOT / "static" / "index.html").read_text(encoding="utf-8")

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

@app.get("/api/settings/status")
def settings_status():
    return {"ai_configured":bool(os.getenv("AI_API_KEY") and os.getenv("AI_MODEL")),
            "ai_base_url":os.getenv("AI_BASE_URL","http://localhost:3001/v1"),
            "model_set":bool(os.getenv("AI_MODEL")),
            "auto_spend":os.getenv("AUTO_SPEND","false").lower()=="true",
            "publishing":"not_connected","rendering":"not_configured"}

@app.post("/api/scripts/generate")
def generate_script(payload: ScriptRequest):
    with connect() as db:
        channel = db.execute("SELECT * FROM channels WHERE id=?", (payload.channel_id,)).fetchone()
    if not channel:
        raise HTTPException(404, "Channel not found")
    api_key, model = os.getenv("AI_API_KEY"), os.getenv("AI_MODEL")
    if not api_key or not model:
        raise HTTPException(503, "AI is not configured. Add your local gateway key and model ID to .env.")
    try:
        from openai import OpenAI
        client = OpenAI(base_url=os.getenv("AI_BASE_URL","http://localhost:3001/v1"), api_key=api_key)
        prompt = f"""Write an original episode script for a short-form storytelling video.
Channel: {channel['name']} | Niche: {channel['niche']} | Language: {channel['language']}
Topic: {payload.topic} | Episode: {payload.episode} of 5
Series context: {payload.series_context or 'Create a coherent five-episode arc.'}
At least 60 seconds narrated. Start with a strong hook; use a clear progression; be careful with factual claims; invent no quotes or sources. End with a natural next-episode tease. Return only the script with concise [VISUAL] cues."""
        result = client.chat.completions.create(model=model, messages=[{"role":"user","content":prompt}], temperature=0.75)
        return {"script":result.choices[0].message.content or "", "model":model, "channel_id":payload.channel_id}
    except Exception as exc:
        raise HTTPException(502, f"AI gateway request failed: {type(exc).__name__}: {exc}")

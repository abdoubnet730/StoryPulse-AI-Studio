from __future__ import annotations
import asyncio
import os
import threading
import re
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
EXPORTS = ROOT / "exports"
RENDER_LOCK = threading.Lock()

def ffmpeg_path() -> str:
    configured = os.getenv("FFMPEG_PATH", "").strip()
    if configured and Path(configured).exists():
        return configured
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()

def renderer_status() -> dict[str, Any]:
    try:
        path = ffmpeg_path()
        result = subprocess.run([path, "-version"], capture_output=True, text=True, timeout=10)
        return {"available": result.returncode == 0, "ffmpeg": path,
                "version": (result.stdout.splitlines() or [""])[0]}
    except Exception as exc:
        return {"available": False, "error": type(exc).__name__}

def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = []
    if os.name == "nt":
        candidates = [r"C:\Windows\Fonts\segoeuib.ttf" if bold else r"C:\Windows\Fonts\segoeui.ttf",
                      r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf"]
    else:
        candidates = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else
                      "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                      "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf" if bold else
                      "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"]
    for candidate in candidates:
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size=size)
    return ImageFont.load_default()

def _shape(text: str) -> str:
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
        return get_display(arabic_reshaper.reshape(text))
    except Exception:
        return text

def _wrap(draw: ImageDraw.ImageDraw, text: str, font: Any, max_width: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        if current and draw.textbbox((0, 0), trial, font=font)[2] > max_width:
            lines.append(current)
            current = word
        else:
            current = trial
    if current:
        lines.append(current)
    return lines or [""]

def _make_card(path: Path, headline: str, visual: str, channel_name: str,
               scene: int, width: int, height: int) -> None:
    palettes = [
        ((13, 24, 43), (38, 71, 103), (116, 224, 194)),
        ((26, 20, 49), (74, 45, 100), (167, 145, 255)),
        ((11, 35, 42), (29, 86, 88), (119, 228, 205)),
        ((40, 24, 24), (104, 54, 46), (255, 181, 119)),
    ]
    theme_index = {
        "حكايات وأسرار": 0, "علوم مدهشة": 1, "Future Signals": 1,
        "Beyond the Stars": 2, "Hidden History": 0, "Build & Grow": 3,
        "Human Patterns": 2, "Wild Earth": 1, "Curious World": 3,
        "Tomorrow Lab": 2,
    }.get(channel_name, sum(ord(char) for char in channel_name) % len(palettes))
    top, bottom, accent = palettes[theme_index]
    image = Image.new("RGB", (width, height))
    pixels = image.load()
    for y in range(height):
        ratio = y / max(1, height - 1)
        color = tuple(int(top[i] * (1 - ratio) + bottom[i] * ratio) for i in range(3))
        for x in range(width):
            pixels[x, y] = color
    draw = ImageDraw.Draw(image, "RGBA")
    draw.ellipse((int(width*.55), -int(height*.08), int(width*1.2), int(height*.52)),
                 fill=(*accent, 28))
    draw.ellipse((-int(width*.35), int(height*.64), int(width*.45), int(height*1.35)),
                 outline=(*accent, 70), width=max(2, width//240))
    margin = int(width * .085)
    draw.rounded_rectangle((margin, int(height*.065), width-margin, int(height*.13)),
                           radius=22, fill=(8, 15, 27, 110),
                           outline=(*accent, 120), width=2)
    label = _shape(f"STORYPULSE  /  {channel_name}  /  {scene:02d}")
    draw.text((margin+18, int(height*.082)), label, font=_font(max(16,width//44), True),
              fill=(226, 240, 248, 255))
    headline = _shape(headline)
    font_size = max(30, width // 16)
    font = _font(font_size, True)
    lines = _wrap(draw, headline, font, width - 2*margin)
    while len(lines) > 8 and font_size > 28:
        font_size -= 3
        font = _font(font_size, True)
        lines = _wrap(draw, headline, font, width - 2*margin)
    line_h = int(font_size * 1.42)
    total_h = len(lines) * line_h
    y = int(height*.36) - total_h//2
    for line in lines:
        box = draw.textbbox((0,0), line, font=font)
        draw.text(((width-(box[2]-box[0]))//2, y), line, font=font,
                  fill=(250, 252, 255, 255), stroke_width=1, stroke_fill=(10,15,25,90))
        y += line_h
    cue = _shape(visual)
    cue_font = _font(max(17,width//40), False)
    cue_lines = _wrap(draw, cue, cue_font, width-2*margin)
    cue_y = int(height*.72)
    for line in cue_lines[:3]:
        box = draw.textbbox((0,0), line, font=cue_font)
        draw.text(((width-(box[2]-box[0]))//2,cue_y),line,font=cue_font,fill=(216,228,241,235))
        cue_y += int(cue_font.size*1.45) if hasattr(cue_font,"size") else 30
    draw.rounded_rectangle((margin, int(height*.9), width-margin, int(height*.905)),
                           radius=4, fill=(*accent, 190))
    image.save(path, quality=92)

def _narration_text(script: str) -> str:
    text = re.sub(r"\[VISUAL\]\s*[^\n]*", " ", script, flags=re.IGNORECASE)
    text = re.sub(r"\[[^\]]+\]", " ", text)
    return re.sub(r"\s+", " ", text).strip()

def _create_voice(text: str, language: str, output: Path) -> str:
    provider = os.getenv("TTS_PROVIDER", "edge").lower()
    if provider == "local":
        try:
            import pyttsx3
            engine = pyttsx3.init()
            engine.setProperty("rate", int(os.getenv("TTS_RATE", "165")))
            engine.save_to_file(text, str(output.with_suffix(".wav")))
            engine.runAndWait()
            wav_path = output.with_suffix(".wav")
            if wav_path.exists() and wav_path.stat().st_size > 1000:
                return str(wav_path)
        except Exception as exc:
            raise RuntimeError(f"Local TTS failed: {type(exc).__name__}. Install a system speech engine or use TTS_PROVIDER=edge.") from exc
        raise RuntimeError("Local TTS did not create an audio file.")
    try:
        import edge_tts
        voice = os.getenv("TTS_VOICE_AR" if language.lower() == "arabic" else "TTS_VOICE_EN",
                          "ar-DZ-AminaNeural" if language.lower() == "arabic" else "en-US-AriaNeural")
        async def save() -> None:
            communicate = edge_tts.Communicate(text, voice)
            await communicate.save(str(output))
        asyncio.run(save())
        if not output.exists() or output.stat().st_size < 1000:
            raise RuntimeError("Speech service returned an empty audio file.")
        return str(output)
    except Exception as exc:
        raise RuntimeError(f"Online TTS failed: {type(exc).__name__}. Check internet or set TTS_PROVIDER=local.") from exc

def _duration_seconds(ffmpeg: str, audio: str) -> float:
    result = subprocess.run([ffmpeg, "-i", audio, "-f", "null", "-"],
                            capture_output=True, text=True, timeout=180)
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", result.stderr)
    if not match:
        raise RuntimeError("Could not read narration audio duration.")
    hours, minutes, seconds = match.groups()
    return int(hours)*3600 + int(minutes)*60 + float(seconds)

def _stamp(value: float) -> str:
    ms = max(0, round(value*1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"

def _sync_srt(captions: list[dict[str, Any]], duration: float) -> str:
    if not captions:
        return ""
    weights = [max(1, len(str(row["text"]).split())) for row in captions]
    total = sum(weights)
    cursor = 0.0
    lines = []
    for i, (row, weight) in enumerate(zip(captions, weights), start=1):
        end = duration if i == len(captions) else cursor + duration*weight/total
        lines.append(f"{i}\n{_stamp(cursor)} --> {_stamp(end)}\n{row['text']}")
        cursor = end
    return "\n\n".join(lines) + "\n"


def _caption_intervals(captions: list[dict[str, Any]], duration: float) -> list[tuple[float,float,str]]:
    weights = [max(1, len(str(row["text"]).split())) for row in captions]
    total = sum(weights) or 1
    cursor = 0.0
    intervals = []
    for index, (row, weight) in enumerate(zip(captions, weights)):
        end = duration if index == len(captions)-1 else cursor + duration*weight/total
        intervals.append((cursor, end, str(row["text"])))
        cursor = end
    return intervals

def _make_caption_overlay(path: Path, text: str, width: int, height: int) -> None:
    overlay = Image.new("RGBA", (width, height), (0,0,0,0))
    draw = ImageDraw.Draw(overlay, "RGBA")
    margin = int(width*.07)
    box_top = int(height*.79)
    draw.rounded_rectangle((margin,box_top,width-margin,int(height*.91)),
                           radius=24,fill=(5,9,16,218),outline=(130,220,208,180),width=2)
    font = _font(max(22,width//25), True)
    lines = _wrap(draw,_shape(text),font,width-2*margin-int(width*.08))[:2]
    line_h = max(28,int(width*.04))
    total = len(lines)*line_h
    y = box_top + (int(height*.12)-total)//2
    for line in lines:
        box = draw.textbbox((0,0),line,font=font)
        draw.text(((width-(box[2]-box[0]))//2,y),line,font=font,
                  fill=(255,255,255,255),stroke_width=1,stroke_fill=(0,0,0,200))
        y += line_h
    overlay.save(path)

def render_video(script: str, storyboard: list[dict[str, Any]], captions: list[dict[str, Any]],
                 channel_name: str, language: str, output: Path,
                 resolution: str = "720p", target_seconds: int = 60) -> dict[str, Any]:
    ffmpeg = ffmpeg_path()
    width, height = (1080, 1920) if resolution == "1080p" else (720, 1280)
    spoken = _narration_text(script)
    if len(spoken.split()) < 130:
        raise ValueError("This script is too short for a one-minute episode. Generate at least 130 spoken words before rendering.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="storypulse-") as temp:
        work = Path(temp)
        audio_path = work / "narration.mp3"
        audio = _create_voice(spoken, language, audio_path)
        duration = _duration_seconds(ffmpeg, audio)
        if duration < target_seconds - 2:
            raise ValueError(f"Narration is only {duration:.1f} seconds; the selected target is {target_seconds} seconds.")
        scenes = storyboard or [{"narration": spoken, "visual_direction": "Original story scene"}]
        scenes = scenes[:80]
        scene_weights = [max(1, len(str(s.get("narration","")).split())) for s in scenes]
        total_weight = sum(scene_weights)
        durations = [duration*w/total_weight for w in scene_weights]
        cards: list[Path] = []
        for index, scene in enumerate(scenes, start=1):
            card = work / f"scene-{index:03d}.jpg"
            _make_card(card, str(scene.get("narration") or channel_name),
                       str(scene.get("visual_direction") or "Story scene"),
                       channel_name, index, width, height)
            cards.append(card)
        inputs: list[str] = [ffmpeg, "-y"]
        for card, scene_duration in zip(cards, durations):
            inputs.extend(["-loop","1","-framerate","30","-t",f"{scene_duration:.3f}","-i",str(card)])
        inputs.extend(["-i",audio])
        intervals = _caption_intervals(captions, duration)
        caption_start_index = len(cards) + 1
        caption_paths = []
        for index, (start, end, caption_text) in enumerate(intervals):
            caption_path = work / f"caption-{index:03d}.png"
            _make_caption_overlay(caption_path, caption_text, width, height)
            caption_paths.append((caption_path, start, end))
            inputs.extend(["-loop","1","-framerate","30","-t",f"{max(.1,end-start):.3f}","-i",str(caption_path)])
        filters = []
        concat_labels = []
        for index in range(len(cards)):
            filters.append(f"[{index}:v]scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},fps=30,zoompan=z='min(zoom+0.00004,1.07)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={width}x{height}:fps=30,setsar=1,format=yuv420p[v{index}]")
            concat_labels.append(f"[v{index}]")
        filters.append("".join(concat_labels)+f"concat=n={len(cards)}:v=1:a=0[vout]")
        last_label = "vout"
        for index, (caption_path, start, end) in enumerate(caption_paths):
            next_label = f"cap{index}"
            input_index = caption_start_index + index
            enable = f"between(t\\,{start:.3f}\\,{end:.3f})"
            filters.append(f"[{last_label}][{input_index}:v]overlay=0:0:format=auto:enable='{enable}'[{next_label}]")
            last_label = next_label
        command = inputs + ["-filter_complex",";".join(filters),"-map",f"[{last_label}]",
                            "-map",f"{len(cards)}:a:0","-c:v","libx264","-preset","veryfast",
                            "-crf","23","-pix_fmt","yuv420p","-c:a","aac","-b:a","160k",
                            "-movflags","+faststart","-shortest",str(output)]
        result = subprocess.run(command, capture_output=True, text=True, timeout=max(600,int(duration*15)))
        if result.returncode != 0 or not output.exists() or output.stat().st_size < 100_000:
            detail = (result.stderr or result.stdout)[-1800:]
            raise RuntimeError("FFmpeg export failed: " + detail)
        srt = _sync_srt(captions, duration)
        srt_path = output.with_suffix(".srt")
        srt_path.write_text(srt, encoding="utf-8-sig")
        return {"video_path":str(output),"captions_path":str(srt_path),
                "duration_seconds":round(duration,2),"resolution":resolution,
                "width":width,"height":height,"bytes":output.stat().st_size,
                "audio_provider":os.getenv("TTS_PROVIDER","edge")}

import wave
from pathlib import Path

from app import renderer

def test_caption_timing_covers_full_narration():
    captions = [{"text":"First line"},{"text":"Second longer line"}]
    intervals = renderer._caption_intervals(captions, 62.5)
    assert intervals[0][0] == 0
    assert intervals[-1][1] == 62.5
    assert intervals[0][1] < intervals[1][1]

def test_caption_overlay_is_transparent_png(tmp_path):
    path = tmp_path / "caption.png"
    renderer._make_caption_overlay(path, "A readable subtitle", 720, 1280)
    from PIL import Image
    image = Image.open(path)
    assert image.size == (720,1280)
    assert image.mode == "RGBA"
    assert image.getbbox() is not None

def test_mp4_render_pipeline_with_local_silent_audio(tmp_path, monkeypatch):
    ffmpeg = renderer.ffmpeg_path()
    audio = tmp_path / "test.wav"
    with wave.open(str(audio), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(8000)
        output.writeframes(b"\x00\x00" * (8000 * 61))
    monkeypatch.setattr(renderer, "_create_voice", lambda text, language, output: str(audio))
    words = " ".join(["A surprising discovery changes the way we understand this story."] * 20)
    script = words + "\n[VISUAL] A cinematic archive room"
    storyboard = [
        {"narration":"A surprising discovery changes the way we understand this story.",
         "visual_direction":"A cinematic archive room"},
        {"narration":"The evidence reveals another important clue.",
         "visual_direction":"An illuminated historical document"},
    ]
    captions = [{"text":"A surprising discovery changes the way we understand this story."},
                {"text":"The evidence reveals another important clue."}]
    target = tmp_path / "finished.mp4"
    result = renderer.render_video(script, storyboard, captions, "Test Channel", "English", target, "720p")
    assert target.exists() and target.stat().st_size > 100_000
    assert result["width"] == 720 and result["height"] == 1280
    assert Path(result["captions_path"]).exists()
    # The final MP4 must retain the complete narration, not stop at the
    # shortest still-image input used for one scene or subtitle interval.
    probe = __import__("subprocess").run(
        [ffmpeg, "-i", str(target), "-f", "null", "-"],
        capture_output=True, text=True, timeout=180
    )
    import re
    match = re.search(r"Duration:\\s*(\\d+):(\\d+):(\\d+(?:\\.\\d+)?)", probe.stderr)
    assert match is not None
    actual_seconds = int(match.group(1))*3600 + int(match.group(2))*60 + float(match.group(3))
    assert actual_seconds >= 59


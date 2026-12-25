from __future__ import annotations
import re
from typing import Any

def prepare_assets(script: str, target_seconds: int) -> dict[str, Any]:
    visual_cues = re.findall(r"\[VISUAL\]\s*(.+)", script, flags=re.IGNORECASE)
    spoken = re.sub(r"\[VISUAL\]\s*[^\n]*", " ", script, flags=re.IGNORECASE)
    spoken = re.sub(r"\[[^\]]+\]", " ", spoken)
    spoken = re.sub(r"\s+", " ", spoken).strip()
    sentences = [s.strip() for s in re.split(r"(?<=[.!?؟])\s+", spoken) if s.strip()]
    words = re.findall(r"\S+", spoken)
    if not words:
        raise ValueError("The saved script has no narration text.")
    chunks: list[str] = []
    current: list[str] = []
    for word in words:
        candidate = " ".join(current + [word])
        if current and (len(current) >= 7 or len(candidate) > 42):
            chunks.append(" ".join(current))
            current = [word]
        else:
            current.append(word)
    if current:
        chunks.append(" ".join(current))
    cursor = 0.0
    caption_rows = []
    srt_rows = []
    for index, chunk in enumerate(chunks, start=1):
        duration = max(1.2, len(chunk.split()) * (60 / 145))
        start, end = cursor, cursor + duration
        caption_rows.append({"index": index, "start_seconds": round(start, 2),
                             "end_seconds": round(end, 2), "text": chunk})
        srt_rows.append(f"{index}\n{_stamp(start)} --> {_stamp(end)}\n{chunk}")
        cursor = end
    storyboard = []
    cue_list = visual_cues or ["Use a relevant, rights-cleared visual that illustrates the narration."]
    for index, sentence in enumerate(sentences or [spoken], start=1):
        storyboard.append({"scene": index, "narration": sentence,
                           "visual_direction": cue_list[min(index - 1, len(cue_list) - 1)]})
    estimated = round(len(words) * 60 / 145)
    warnings = []
    if estimated < 60:
        warnings.append(f"Estimated narration is {estimated}s; expand the script to reach at least 60s.")
    if not visual_cues:
        warnings.append("No [VISUAL] cues were found; generic visual directions were added.")
    return {"storyboard": storyboard, "captions": caption_rows,
            "srt": "\n\n".join(srt_rows) + "\n", "word_count": len(words),
            "estimated_narration_seconds": estimated, "target_seconds": target_seconds,
            "warnings": warnings}

def _stamp(seconds: float) -> str:
    total_ms = max(0, round(seconds * 1000))
    hours, remainder = divmod(total_ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02}:{minutes:02}:{secs:02},{millis:03}"

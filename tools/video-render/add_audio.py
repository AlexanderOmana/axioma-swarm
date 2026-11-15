#!/usr/bin/env python3
"""Añade voz en off (edge-tts) a un video de LUMIERE-VIDEO.

Uso:
    python add_audio.py <html> <video_in> <video_out.mp4>

Lee data-storyboard del HTML (escenas con text/sub/seconds), genera
un mp3 por escena con edge-tts, los retrasa a su timestamp y mezcla
todo en una pista de audio que se muxea con el video via ffmpeg.

Requiere: edge-tts (venv del proyecto) y ffmpeg estático en ~/bin.
"""

from __future__ import annotations

import argparse
import asyncio
import html as html_mod
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

FFMPEG = str(Path.home() / "bin" / "ffmpeg")
VOICE = "es-CO-SalomeNeural"  # voz femenina, acento neutro LatAm
VOICE_FALLBACK = "es-MX-JorgeNeural"

_DURATION_RE = re.compile(r"Duration: (\d+):(\d+):([\d.]+)")


def media_duration(path: Path) -> float:
    """Duración en segundos vía `ffmpeg -i` (no hay ffprobe estático)."""
    proc = subprocess.run(
        [FFMPEG, "-i", str(path)], capture_output=True, text=True
    )
    m = _DURATION_RE.search(proc.stderr)
    if not m:
        return 0.0
    h, mi, s = int(m.group(1)), int(m.group(2)), float(m.group(3))
    return h * 3600 + mi * 60 + s


def parse_storyboard(html_path: Path) -> list[dict]:
    text = html_path.read_text(encoding="utf-8")
    m = re.search(r"data-storyboard='([^']*)'", text)
    if not m:
        raise SystemExit("El HTML no tiene data-storyboard")
    raw = html_mod.unescape(m.group(1))
    return json.loads(raw)


async def tts(text: str, out_mp3: Path, voice: str) -> bool:
    import edge_tts

    try:
        await edge_tts.Communicate(text, voice).save(str(out_mp3))
        return out_mp3.exists() and out_mp3.stat().st_size > 500
    except Exception:
        try:
            await edge_tts.Communicate(text, VOICE_FALLBACK).save(str(out_mp3))
            return out_mp3.exists() and out_mp3.stat().st_size > 500
        except Exception as exc:
            print(f"  TTS falló para '{text[:40]}': {exc}", file=sys.stderr)
            return False


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("html")
    ap.add_argument("video_in")
    ap.add_argument("video_out")
    args = ap.parse_args()

    scenes = parse_storyboard(Path(args.html))
    tmp = Path(tempfile.mkdtemp(prefix="axioma-audio-"))
    clips: list[tuple[int, Path]] = []  # (start_ms, mp3)

    t = 0
    tasks = []
    metas = []
    for s in scenes:
        # Solo el campo `voice` es narración; text/sub son textos en pantalla.
        narration = (s.get("voice") or s.get("text", "")).strip()
        if not narration:
            t += int(float(s.get("seconds", 3)) * 1000)
            continue
        mp3 = tmp / f"scene_{len(metas):02d}.mp3"
        tasks.append(tts(narration, mp3, VOICE))
        metas.append((t, mp3, narration))
        t += int(float(s.get("seconds", 3)) * 1000) + 350  # +transición

    results = await asyncio.gather(*tasks)
    clips = []
    prev_end = 0
    for (scene_start, mp3, narration), ok in zip(metas, results):
        if not ok:
            continue
        dur_ms = int(media_duration(mp3) * 1000)
        # Nunca solapar: si el clip anterior se pasa del inicio de escena,
        # esta narración arranca justo después.
        start_ms = max(scene_start, prev_end + 150)
        clips.append((start_ms, mp3))
        prev_end = start_ms + dur_ms
    if not clips:
        raise SystemExit("Ninguna escena generó audio — se entrega sin voz")

    # ffmpeg: delay por escena + amix
    inputs = []
    for _, mp3 in clips:
        inputs += ["-i", str(mp3)]
    filters = []
    for i, (start_ms, _) in enumerate(clips):
        filters.append(f"[{i}:a]adelay={start_ms}|{start_ms}[a{i}]")
    mix_inputs = "".join(f"[a{i}]" for i in range(len(clips)))
    filters.append(f"{mix_inputs}amix=inputs={len(clips)}:normalize=0[aout]")
    audio_path = tmp / "voice.m4a"
    subprocess.run(
        [FFMPEG, "-y", *inputs, "-filter_complex", ";".join(filters),
         "-map", "[aout]", "-c:a", "aac", "-b:a", "128k", str(audio_path)],
        check=True, capture_output=True,
    )

    out = Path(args.video_out)
    subprocess.run(
        [FFMPEG, "-y", "-i", args.video_in, "-i", str(audio_path),
         "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
         "-movflags", "+faststart", "-shortest", str(out)],
        check=True, capture_output=True,
    )
    print(f"OK {out} (voz en off añadida, {len(clips)} escenas)")


if __name__ == "__main__":
    asyncio.run(main())

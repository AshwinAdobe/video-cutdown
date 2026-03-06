from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from models import Segment


def render_cutdown(
    source_path: str,
    segments: list[Segment],
    output_path: str | None = None,
) -> str:
    """Extract segments from the source video and concatenate them into a single output.

    Uses FFmpeg stream-copy for speed (no re-encoding), falling back to re-encode
    if stream-copy produces errors.

    Returns the path to the rendered output file.
    """
    if not segments:
        raise ValueError("No segments to render.")

    work_dir = Path(tempfile.mkdtemp(prefix="cutdown_"))
    clip_paths: list[Path] = []

    for i, seg in enumerate(segments):
        clip_path = work_dir / f"clip_{i:03d}.mp4"
        _extract_clip(source_path, seg.start, seg.end, str(clip_path))
        clip_paths.append(clip_path)

    if output_path is None:
        output_path = str(work_dir / "cutdown_final.mp4")

    if len(clip_paths) == 1:
        clip_paths[0].rename(output_path)
    else:
        _concatenate_clips(clip_paths, output_path)

    for p in clip_paths:
        if p.exists():
            p.unlink()

    return output_path


def _extract_clip(source: str, start: float, end: float, output: str) -> None:
    """Extract a single clip using FFmpeg with stream copy."""
    duration = end - start
    cmd = [
        "ffmpeg", "-y",
        "-ss", f"{start:.3f}",
        "-i", source,
        "-t", f"{duration:.3f}",
        "-c", "copy",
        "-avoid_negative_ts", "make_zero",
        output,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)

    if result.returncode != 0:
        cmd_reencode = [
            "ffmpeg", "-y",
            "-ss", f"{start:.3f}",
            "-i", source,
            "-t", f"{duration:.3f}",
            "-c:v", "libx264", "-preset", "fast", "-crf", "18",
            "-c:a", "aac", "-b:a", "192k",
            "-avoid_negative_ts", "make_zero",
            output,
        ]
        result = subprocess.run(cmd_reencode, capture_output=True, text=True, timeout=300)
        if result.returncode != 0:
            raise RuntimeError(f"FFmpeg clip extraction failed: {result.stderr[:500]}")


def _concatenate_clips(clip_paths: list[Path], output: str) -> None:
    """Concatenate clips using FFmpeg concat demuxer with re-encode for seamless joins."""
    concat_file = clip_paths[0].parent / "concat_list.txt"
    with open(concat_file, "w") as f:
        for p in clip_paths:
            f.write(f"file '{p}'\n")

    cmd = [
        "ffmpeg", "-y",
        "-f", "concat",
        "-safe", "0",
        "-i", str(concat_file),
        "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        output,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if result.returncode != 0:
        raise RuntimeError(f"FFmpeg concatenation failed: {result.stderr[:500]}")

    concat_file.unlink(missing_ok=True)


def get_video_duration(path: str) -> float | None:
    """Get the duration of a video file in seconds."""
    cmd = [
        "ffprobe",
        "-v", "quiet",
        "-print_format", "json",
        "-show_format",
        path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if result.returncode == 0:
        import json
        data = json.loads(result.stdout)
        return float(data.get("format", {}).get("duration", 0))
    return None

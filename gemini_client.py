"""Gemini client — handles video upload, analysis, and conversational queries.

Uses the Gemini Files API for video upload and Gemini 2.5 Flash for all analysis.
"""

from __future__ import annotations

import json
import os
import time
from typing import Callable

from google import genai
from google.genai import types

from models import BriefingResponse

_MODEL = "gemini-2.5-flash"


def make_client(api_key: str) -> genai.Client:
    return genai.Client(api_key=api_key)


def upload_video(
    client: genai.Client,
    video_path: str,
    filename: str | None = None,
    on_status: Callable[[str], None] | None = None,
) -> types.File:
    """Upload video via Gemini Files API, with dedup by display_name + size."""
    def status(msg: str) -> None:
        if on_status:
            on_status(msg)

    display_name = filename or os.path.basename(video_path)
    file_size = os.path.getsize(video_path)

    status("Checking for existing upload...")
    existing = _find_existing_file(client, display_name, file_size)
    if existing:
        status(f"Found existing upload '{display_name}', skipping re-upload.")
        return existing

    status("Uploading video to Gemini...")
    video_file = client.files.upload(
        file=video_path,
        config=types.UploadFileConfig(display_name=display_name),
    )

    status("Waiting for Gemini to process video...")
    while video_file.state == "PROCESSING":
        time.sleep(5)
        video_file = client.files.get(name=video_file.name)

    if video_file.state == "FAILED":
        raise RuntimeError(f"Gemini failed to process video: {video_file.error}")

    status("Video uploaded and processed.")
    return video_file


def generate_briefing(
    client: genai.Client,
    video_file: types.File,
    on_status: Callable[[str], None] | None = None,
) -> BriefingResponse:
    """Analyze the video and generate a LinkedIn-focused briefing."""

    def status(msg: str) -> None:
        if on_status:
            on_status(msg)

    status("Watching your video and planning LinkedIn content...")

    response = client.models.generate_content(
        model=_MODEL,
        contents=[
            types.Part.from_uri(file_uri=video_file.uri, mime_type=video_file.mime_type),
            _build_briefing_prompt(),
        ],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=_BRIEFING_SCHEMA,
        ),
    )

    try:
        data = json.loads(response.text)
        return BriefingResponse(**data)
    except (json.JSONDecodeError, Exception):
        return BriefingResponse(
            chapters=[],
            highlights=[],
            suggestions=[],
            summary=f"Video analyzed but structured parsing failed. "
                    f"Tell me what kind of LinkedIn post you'd like and I'll help build it. "
                    f"Raw: {str(response.text)[:300]}",
        )


def query_video(
    client: genai.Client,
    video_file: types.File,
    question: str,
) -> str:
    """Ask Gemini a specific question about the video."""
    response = client.models.generate_content(
        model=_MODEL,
        contents=[
            types.Part.from_uri(file_uri=video_file.uri, mime_type=video_file.mime_type),
            f"""Answer the following question about this video precisely.
Include specific timecodes (in seconds) whenever relevant.

Question: {question}""",
        ],
    )
    return response.text or ""


def cleanup(client: genai.Client, video_file: types.File) -> None:
    """Delete the uploaded video file from Gemini."""
    try:
        client.files.delete(name=video_file.name)
    except Exception:
        pass


def _find_existing_file(
    client: genai.Client,
    display_name: str,
    file_size: int,
) -> types.File | None:
    """Check if a file with matching display_name and size already exists."""
    try:
        for f in client.files.list():
            if f.state == "FAILED":
                continue
            if f.display_name == display_name and f.size_bytes and abs(f.size_bytes - file_size) < 1024:
                if f.state == "PROCESSING":
                    while f.state == "PROCESSING":
                        time.sleep(5)
                        f = client.files.get(name=f.name)
                    if f.state == "FAILED":
                        continue
                return f
    except Exception:
        pass
    return None


_BRIEFING_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "chapters": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start": {"type": "number"},
                    "end": {"type": "number"},
                    "label": {"type": "string"},
                },
                "required": ["start", "end", "label"],
            },
        },
        "highlights": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start": {"type": "number"},
                    "end": {"type": "number"},
                    "label": {"type": "string"},
                },
                "required": ["start", "end", "label"],
            },
        },
        "suggestions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "post_type": {"type": "string"},
                    "total_duration": {"type": "number"},
                    "segments": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "start": {"type": "number"},
                                "end": {"type": "number"},
                                "label": {"type": "string"},
                            },
                            "required": ["start", "end", "label"],
                        },
                    },
                },
                "required": ["name", "description", "post_type", "total_duration", "segments"],
            },
        },
    },
    "required": ["summary", "chapters", "highlights", "suggestions"],
}


def _build_briefing_prompt() -> str:
    return """You are a LinkedIn video marketing strategist. Watch this video carefully
and analyze it for LinkedIn content creation.

Provide:

1. CHAPTERS: Break the video into structural sections. Each needs precise start and end
   timecodes in SECONDS (numbers like 65.0, not "1:05") and a descriptive label.

2. HIGHLIGHTS: The most LinkedIn-worthy moments — thought leadership soundbites, product
   demos, impressive visuals, quotable statements, data points, or emotional beats that
   would stop someone mid-scroll. Precise timecodes in seconds.

3. SUGGESTIONS: Propose 2-3 LinkedIn-optimized cutdown approaches:
   - A "Scroll-Stopper" (15-30s) — hook-first, punchy, for ads. Set post_type to "ad".
   - A "Story Cut" (45-90s) — narrative arc for thought leadership. Set post_type to "organic".
   - A "Full Feature" (90-180s) — comprehensive version. Set post_type to "organic".
   For each, explain WHY those segments work for LinkedIn, and list the exact segments
   with timecodes. total_duration must equal the sum of segment durations.

4. SUMMARY: 2-3 sentences about the video, framed in terms of LinkedIn potential.

All timecodes must be SECONDS as numbers. Be precise — find clean cut points."""

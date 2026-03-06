from __future__ import annotations

import json
import os
import time
from typing import Callable

from twelvelabs import TwelveLabs

from models import BriefingResponse, Segment

_INDEX_PREFIX = "cutdown-session"


def _make_client(api_key: str) -> TwelveLabs:
    return TwelveLabs(api_key=api_key, timeout=300)


def _find_existing_session(
    client: TwelveLabs,
    filename: str,
    file_size: int,
    on_status: Callable[[str], None] | None = None,
) -> dict | None:
    """Check existing cutdown-session indexes for a matching video.

    Matches on filename and file size to avoid duplicate uploads.
    Returns session dict if found, None otherwise.
    """
    def status(msg: str) -> None:
        if on_status:
            on_status(msg)

    status("Checking for existing video in index...")
    try:
        for index in client.indexes.list():
            if not index.index_name or not index.index_name.startswith(_INDEX_PREFIX):
                continue
            for asset in client.indexes.indexed_assets.list(
                index.id, filename=filename, status="ready",
            ):
                meta = asset.system_metadata
                if meta and meta.size and abs(meta.size - file_size) < 1024:
                    status(f"Found existing indexed video in '{index.index_name}', skipping upload.")
                    return {
                        "index_id": index.id,
                        "asset_id": None,
                        "indexed_asset_id": asset.id,
                    }
    except Exception:
        pass
    return None


def create_session(
    api_key: str,
    video_path: str,
    filename: str | None = None,
    on_status: Callable[[str], None] | None = None,
) -> dict:
    """Upload a video, create an index, and wait for indexing to complete.

    If the same video (by filename + size) already exists in a cutdown-session
    index, reuses it instead of re-uploading.

    Returns a dict with index_id, asset_id, and indexed_asset_id.
    """
    client = _make_client(api_key)

    def status(msg: str) -> None:
        if on_status:
            on_status(msg)

    filename = filename or os.path.basename(video_path)
    file_size = os.path.getsize(video_path)

    existing = _find_existing_session(client, filename, file_size, on_status)
    if existing:
        return existing

    status("Creating index...")
    index = client.indexes.create(
        index_name=f"{_INDEX_PREFIX}-{int(time.time())}",
        models=[{"model_name": "pegasus1.2", "model_options": ["visual", "audio"]}],
    )
    if not index.id:
        raise RuntimeError("Failed to create index.")

    status("Uploading video...")
    asset = client.assets.create(
        method="direct",
        file=open(video_path, "rb"),
        filename=filename,
    )

    status("Indexing video (this may take a few minutes)...")
    indexed_asset = client.indexes.indexed_assets.create(
        index_id=index.id,
        asset_id=asset.id,
    )

    while True:
        indexed_asset = client.indexes.indexed_assets.retrieve(
            index_id=index.id,
            indexed_asset_id=indexed_asset.id,
        )
        if indexed_asset.status == "ready":
            break
        if indexed_asset.status == "failed":
            raise RuntimeError("Video indexing failed.")
        status(f"Indexing... (status: {indexed_asset.status})")
        time.sleep(5)

    status("Video indexed successfully.")
    return {
        "index_id": index.id,
        "asset_id": asset.id,
        "indexed_asset_id": indexed_asset.id,
    }


def generate_briefing(
    api_key: str,
    indexed_asset_id: str,
    on_status: Callable[[str], None] | None = None,
) -> BriefingResponse:
    """Generate the initial briefing: chapters, highlights, and cutdown suggestions.

    Uses a single analyze() call to extract everything — the /summarize
    endpoint has been deprecated.
    """
    client = _make_client(api_key)

    def status(msg: str) -> None:
        if on_status:
            on_status(msg)

    status("Analyzing video structure, highlights, and cutdown options...")
    schema = BriefingResponse.model_json_schema()
    analysis = client.analyze(
        video_id=indexed_asset_id,
        prompt=_build_briefing_prompt(schema),
    )

    try:
        data = json.loads(analysis.data)
        return BriefingResponse(**data)
    except (json.JSONDecodeError, Exception):
        return BriefingResponse(
            chapters=[],
            highlights=[],
            suggestions=[],
            summary=f"Video analyzed but structured parsing failed. "
                    f"Tell me what kind of cutdown you'd like and I'll help build it. "
                    f"Raw: {str(analysis.data)[:300]}",
        )


def query_video(
    api_key: str,
    indexed_asset_id: str,
    question: str,
) -> str:
    """Ask Twelve Labs Pegasus a specific question about the video.

    This is a focused tool — the orchestrator (Gemini) calls this only when it
    needs to look at the actual video for timecodes, visual details, or moments
    not covered by the initial briefing.
    """
    client = _make_client(api_key)

    result = client.analyze(
        video_id=indexed_asset_id,
        prompt=question,
    )

    return result.data or ""


def cleanup_session(api_key: str, index_id: str) -> None:
    """Delete the index to clean up resources."""
    try:
        client = _make_client(api_key)
        client.indexes.delete(index_id)
    except Exception:
        pass


def _build_briefing_prompt(schema: dict) -> str:
    return f"""You are a LinkedIn video marketing strategist. Analyze this video for
LinkedIn content creation.

Provide a JSON response with:

1. "chapters": Structural sections with start (seconds), end (seconds), label.
2. "highlights": Most LinkedIn-worthy moments — soundbites, demos, quotable statements,
   emotional peaks. Each with start, end, label.
3. "suggestions": 2-3 LinkedIn cutdown approaches:
   - "Scroll-Stopper" (15-30s, post_type="ad") — hook-first, punchy
   - "Story Cut" (45-90s, post_type="organic") — narrative arc
   - "Full Feature" (90-180s, post_type="organic") — comprehensive
   Each with name, description, post_type, total_duration, and segments array.
4. "summary": 2-3 sentences about LinkedIn potential.

All timecodes in SECONDS as numbers. total_duration = sum of segment durations.

Respond ONLY with valid JSON (no markdown, no backticks) matching this schema:
{json.dumps(schema, indent=2)}"""





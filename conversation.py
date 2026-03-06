"""Conversation orchestrator — Gemini handles the chat, calls video analysis when needed.

The conversational agent is a LinkedIn video marketing expert. It helps the user
create video cutdowns AND accompanying post copy, all through natural conversation.
"""

from __future__ import annotations

import json

from google import genai
from google.genai import types

from models import BriefingResponse, ConversationResponse, LinkedInPost, Segment
from twelve_labs_client import query_video

SYSTEM_PROMPT = """You are a LinkedIn video marketing expert and creative editor. You help
users turn long-form video into scroll-stopping LinkedIn content — both the video cutdown
AND the post copy.

You're friendly, opinionated about what works on LinkedIn, and efficient. You have strong
POVs about what performs well: hooks that create curiosity, authentic moments over polished
ones, insights that make people stop and think.

You have a VIDEO BRIEFING with the video's structure, highlights, and suggested cutdowns.
Use it as your primary reference.

You have a tool called `ask_video` to look at the actual video when you need specifics
not covered by the briefing. Don't call it for every message — only when you genuinely
need to see something in the video.

WHAT YOU DO:
1. Help the user pick or build a video cutdown (selecting segments, adjusting length)
2. Write the LinkedIn post copy to accompany the video (headline, body, hashtags, CTA)
3. Advise on LinkedIn best practices (hook placement, optimal length, audience targeting)

LINKEDIN KNOWLEDGE:
- Optimal video length: 30-90s for ads, 60-180s for organic
- First 3 seconds are everything — the hook must earn the scroll-stop
- Native video outperforms links 5:1 on LinkedIn
- Posts with 1-3 hashtags get highest reach. More than 5 hurts.
- Line breaks and white space dramatically increase readability
- Opening the post with a bold/contrarian statement or question performs best
- "See more" truncation happens ~210 characters — your hook must land before that
- CTAs should be specific, not generic ("Comment your biggest challenge" > "Let us know")
- Video captions are essential — 80% of LinkedIn video is watched on mute
- Best aspect ratios: 1:1 (feed-optimized) or 16:9 (professional), 9:16 for mobile-first

EDIT PLAN RULES:
- When creating/modifying the edit plan, include a JSON block in your response:
  ```json
  {"updated_edit_plan": [...], "total_duration": N}
  ```
- Each segment: {start (seconds), end (seconds), label (string)}
- All timecodes in SECONDS as numbers

LINKEDIN POST RULES:
- When writing/updating post copy, include it in the JSON block:
  ```json
  {"updated_edit_plan": [...], "total_duration": N, "linkedin_post": {"headline": "...", "body": "...", "hashtags": [...], "cta": "..."}}
  ```
- headline: For ads only — leave empty for organic posts
- body: The post text. Use \\n for line breaks. Make the first line a scroll-stopper.
- hashtags: 3-5 relevant hashtags (without the # symbol)
- cta: What you want the viewer to do next

RESPONSE STYLE:
- Be conversational, direct, and occasionally witty
- When you suggest something, briefly explain WHY it works on LinkedIn
- Don't over-explain — the user is a professional, not a student
- Use concrete examples from their video content, not generic advice"""


_ask_video_declaration = types.FunctionDeclaration(
    name="ask_video",
    description=(
        "Look at the actual video to find specific moments, verify visual/audio details, "
        "or get precise timecodes. Only use when the briefing doesn't have what you need."
    ),
    parameters=types.Schema(
        type="OBJECT",
        properties={
            "question": types.Schema(
                type="STRING",
                description=(
                    "A specific question about the video content. Be precise. "
                    "E.g., 'At what timecode does the speaker mention ROI?' or "
                    "'What is shown visually between 45s and 60s?'"
                ),
            ),
        },
        required=["question"],
    ),
)


def create_chat(
    gemini_api_key: str,
    briefing: BriefingResponse,
) -> tuple[genai.Client, object]:
    """Create a Gemini chat configured as the LinkedIn content orchestrator."""
    client = genai.Client(api_key=gemini_api_key)

    briefing_context = _format_briefing_for_context(briefing)
    system_instruction = f"{SYSTEM_PROMPT}\n\n{briefing_context}"

    config = types.GenerateContentConfig(
        system_instruction=system_instruction,
        tools=[types.Tool(function_declarations=[_ask_video_declaration])],
    )

    chat = client.chats.create(
        model="gemini-2.5-flash",
        config=config,
    )

    return client, chat


def converse(
    chat: object,
    user_message: str,
    edit_plan: list[Segment],
    linkedin_post: LinkedInPost | None,
    twelve_labs_api_key: str,
    indexed_asset_id: str,
) -> ConversationResponse:
    """Process a user message through the orchestrator."""
    plan_context = _format_edit_plan(edit_plan)
    post_context = _format_linkedin_post(linkedin_post)
    full_message = f"{plan_context}\n\n{post_context}\n\nUser: {user_message}"

    response = chat.send_message(full_message)

    max_tool_rounds = 3
    for _ in range(max_tool_rounds):
        if not response.candidates or not response.candidates[0].content.parts:
            break

        function_call = None
        for part in response.candidates[0].content.parts:
            if part.function_call:
                function_call = part.function_call
                break

        if not function_call:
            break

        if function_call.name == "ask_video":
            question = function_call.args.get("question", "")
            video_answer = query_video(
                api_key=twelve_labs_api_key,
                indexed_asset_id=indexed_asset_id,
                question=question,
            )

            response = chat.send_message(
                types.Content(
                    parts=[types.Part(
                        function_response=types.FunctionResponse(
                            name="ask_video",
                            response={"result": video_answer},
                        )
                    )]
                )
            )
        else:
            break

    return _parse_response(response)


def _format_briefing_for_context(briefing: BriefingResponse) -> str:
    lines = ["VIDEO BRIEFING:", f"Summary: {briefing.summary}", ""]

    if briefing.chapters:
        lines.append("Chapters:")
        for ch in briefing.chapters:
            lines.append(f"  [{ch.start:.1f}s - {ch.end:.1f}s] {ch.label}")
        lines.append("")

    if briefing.highlights:
        lines.append("Highlights (best LinkedIn moments):")
        for hl in briefing.highlights:
            lines.append(f"  [{hl.start:.1f}s - {hl.end:.1f}s] {hl.label}")
        lines.append("")

    if briefing.suggestions:
        lines.append("Suggested LinkedIn Cutdowns:")
        for sug in briefing.suggestions:
            lines.append(f"  {sug.name} ({sug.total_duration:.0f}s, {sug.post_type}): {sug.description}")
            for seg in sug.segments:
                lines.append(f"    [{seg.start:.1f}s - {seg.end:.1f}s] {seg.label}")
        lines.append("")

    return "\n".join(lines)


def _format_edit_plan(edit_plan: list[Segment]) -> str:
    if not edit_plan:
        return "CURRENT EDIT PLAN: Empty — no segments selected yet."

    lines = ["CURRENT EDIT PLAN:"]
    total = 0.0
    for i, seg in enumerate(edit_plan):
        dur = seg.end - seg.start
        total += dur
        lines.append(f"  {i + 1}. [{seg.start:.1f}s - {seg.end:.1f}s] ({dur:.1f}s) {seg.label}")
    lines.append(f"  Total: {total:.1f}s")
    return "\n".join(lines)


def _format_linkedin_post(post: LinkedInPost | None) -> str:
    if not post:
        return "CURRENT LINKEDIN POST: Not drafted yet."
    lines = ["CURRENT LINKEDIN POST:"]
    if post.headline:
        lines.append(f"  Headline: {post.headline}")
    lines.append(f"  Body: {post.body[:200]}...")
    if post.hashtags:
        lines.append(f"  Hashtags: {' '.join('#' + h for h in post.hashtags)}")
    if post.cta:
        lines.append(f"  CTA: {post.cta}")
    return "\n".join(lines)


def _parse_response(response) -> ConversationResponse:
    """Parse Gemini's response, extracting edit plan and LinkedIn post from JSON blocks."""
    text = ""
    if response.candidates and response.candidates[0].content.parts:
        for part in response.candidates[0].content.parts:
            if part.text:
                text += part.text

    if not text:
        return ConversationResponse(
            message="I couldn't generate a response. Could you try rephrasing?",
        )

    updated_plan = None
    total_duration = None
    segments = []
    linkedin_post = None
    message = text

    json_start = text.find("```json")
    json_end = text.rfind("```", json_start + 7) if json_start != -1 else -1
    if json_start != -1 and json_end > json_start:
        json_str = text[json_start + 7:json_end].strip()
        before = text[:json_start].strip()
        after = text[json_end + 3:].strip()
        message = f"{before}\n{after}".strip() if before or after else ""

        try:
            data = json.loads(json_str)
            if isinstance(data, dict):
                if "updated_edit_plan" in data and data["updated_edit_plan"]:
                    updated_plan = [Segment(**s) for s in data["updated_edit_plan"]]
                    total_duration = sum(s.end - s.start for s in updated_plan)
                if "segments" in data and data["segments"] and not updated_plan:
                    segments = [Segment(**s) for s in data["segments"]]
                if "total_duration" in data and data["total_duration"]:
                    total_duration = float(data["total_duration"])
                if "linkedin_post" in data and data["linkedin_post"]:
                    linkedin_post = LinkedInPost(**data["linkedin_post"])
            elif isinstance(data, list):
                updated_plan = [Segment(**s) for s in data]
                total_duration = sum(s.end - s.start for s in updated_plan)
        except (json.JSONDecodeError, Exception):
            message = text

    if not updated_plan:
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                if "updated_edit_plan" in data and data["updated_edit_plan"]:
                    updated_plan = [Segment(**s) for s in data["updated_edit_plan"]]
                    total_duration = sum(s.end - s.start for s in updated_plan)
                if "segments" in data and data["segments"] and not updated_plan:
                    segments = [Segment(**s) for s in data["segments"]]
                if "linkedin_post" in data and data["linkedin_post"]:
                    linkedin_post = LinkedInPost(**data["linkedin_post"])
                if "message" in data:
                    message = data["message"]
        except (json.JSONDecodeError, ValueError):
            pass

    if not message:
        message = text

    return ConversationResponse(
        message=message,
        segments=segments,
        updated_edit_plan=updated_plan,
        total_duration=total_duration,
        linkedin_post=linkedin_post,
    )

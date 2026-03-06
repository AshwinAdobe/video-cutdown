import json
import tempfile
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv
import os

from models import Segment, LinkedInPost, BriefingResponse, ConversationResponse
from twelve_labs_client import create_session, generate_briefing as tl_generate_briefing, cleanup_session
from conversation import create_chat, converse
from renderer import render_cutdown, get_video_duration

load_dotenv()

st.set_page_config(
    page_title="LinkedIn Video Creator",
    layout="wide",
    page_icon="in",
    initial_sidebar_state="collapsed",
)

# ── Styling ─────────────────────────────────────────────────────────────────────

st.markdown("""
<style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');

    .stApp { font-family: 'Inter', sans-serif; }

    .hero-title {
        font-size: 2.4rem;
        font-weight: 700;
        background: linear-gradient(135deg, #0077B5, #00A0DC);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
        margin-bottom: 0;
    }
    .hero-sub {
        font-size: 1.1rem;
        color: #666;
        margin-top: 4px;
    }

    .li-card {
        background: #f8f9fa;
        border: 1px solid #e0e0e0;
        border-radius: 12px;
        padding: 20px;
        margin: 12px 0;
    }
    .li-card-dark {
        background: #1B1F23;
        border: 1px solid #30363d;
        border-radius: 12px;
        padding: 20px;
        margin: 12px 0;
    }

    .post-preview {
        background: white;
        border: 1px solid #e0e0e0;
        border-radius: 8px;
        padding: 16px 20px;
        font-family: -apple-system, system-ui, sans-serif;
        color: #191919;
        max-width: 520px;
    }
    .post-preview .post-author {
        font-weight: 600;
        font-size: 0.95rem;
        color: #191919;
    }
    .post-preview .post-meta {
        font-size: 0.8rem;
        color: #666;
    }
    .post-preview .post-body {
        margin-top: 12px;
        font-size: 0.9rem;
        line-height: 1.5;
        white-space: pre-line;
        color: #191919;
    }
    .post-preview .post-hashtags {
        color: #0077B5;
        font-size: 0.85rem;
        margin-top: 8px;
    }
    .post-preview .post-cta {
        background: #0077B5;
        color: white;
        padding: 8px 20px;
        border-radius: 20px;
        display: inline-block;
        font-size: 0.85rem;
        font-weight: 600;
        margin-top: 12px;
    }

    .segment-pill {
        display: inline-block;
        background: #0077B5;
        color: white;
        padding: 4px 12px;
        border-radius: 16px;
        font-size: 0.78rem;
        font-family: monospace;
        margin: 2px;
    }
    .segment-label {
        display: inline-block;
        color: #888;
        font-size: 0.78rem;
        margin-left: 4px;
    }

    .duration-badge {
        background: #0077B5;
        color: white;
        padding: 4px 14px;
        border-radius: 16px;
        font-family: monospace;
        font-size: 0.85rem;
        font-weight: 600;
    }

    .stat-number {
        font-size: 1.8rem;
        font-weight: 700;
        color: #0077B5;
    }
    .stat-label {
        font-size: 0.8rem;
        color: #888;
        text-transform: uppercase;
        letter-spacing: 0.5px;
    }

    div[data-testid="stChatInput"] {
        border-top: 2px solid #0077B5;
    }
</style>
""", unsafe_allow_html=True)


# ── Session State ───────────────────────────────────────────────────────────────

def init_state():
    defaults = {
        "api_key": os.getenv("GEMINI_API_KEY", ""),
        "tl_api_key": os.getenv("TWELVE_LABS_API_KEY", ""),
        "phase": "welcome",
        "session_info": None,
        "video_path": None,
        "video_bytes": None,
        "video_duration": None,
        "video_filename": None,
        "briefing": None,
        "edit_plan": [],
        "linkedin_post": None,
        "chat_messages": [],
        "rendered_path": None,
        "gemini_chat": None,
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v


init_state()


# ── Helpers ─────────────────────────────────────────────────────────────────────

def fmt_time(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    return f"{m}:{s:02d}"


def add_chat(role: str, content: str, msg_type: str = "text"):
    st.session_state.chat_messages.append({"role": role, "content": content, "type": msg_type})


def render_post_preview(post: LinkedInPost) -> str:
    body_html = post.body.replace("\n", "<br>")
    hashtags_html = " ".join(f"#{h}" for h in post.hashtags) if post.hashtags else ""
    headline_html = f'<div style="font-weight:700;font-size:1rem;margin-bottom:8px;">{post.headline}</div>' if post.headline else ""
    cta_html = f'<div class="post-cta">{post.cta}</div>' if post.cta else ""

    return f"""<div class="post-preview">
        <div class="post-author">Your Name</div>
        <div class="post-meta">Just now</div>
        {headline_html}
        <div class="post-body">{body_html}</div>
        <div class="post-hashtags">{hashtags_html}</div>
        {cta_html}
    </div>"""


def render_edit_plan_inline(plan: list[Segment]) -> str:
    if not plan:
        return ""
    total = sum(s.end - s.start for s in plan)
    pills = "".join(
        f'<span class="segment-pill">{fmt_time(s.start)}-{fmt_time(s.end)}</span>'
        f'<span class="segment-label">{s.label}</span> '
        for s in plan
    )
    return f"""<div style="margin:8px 0;">
        <span class="duration-badge">{fmt_time(total)}</span>
        <span style="color:#888;font-size:0.8rem;margin-left:8px;">{len(plan)} segments</span>
        <div style="margin-top:8px;">{pills}</div>
    </div>"""


def format_briefing_chat(briefing: BriefingResponse) -> str:
    lines = []
    lines.append(f"I watched your video. Here's what I'm working with:\n")
    lines.append(f"*{briefing.summary}*\n")

    if briefing.highlights:
        lines.append("**Best moments for LinkedIn:**")
        for hl in briefing.highlights:
            lines.append(f"- **{fmt_time(hl.start)}-{fmt_time(hl.end)}** {hl.label}")
        lines.append("")

    if briefing.suggestions:
        lines.append("**I'd suggest these LinkedIn cuts:**\n")
        for i, sug in enumerate(briefing.suggestions, 1):
            badge = "AD" if sug.post_type == "ad" else "ORGANIC"
            lines.append(f"**{i}. {sug.name}** `{badge}` ({fmt_time(sug.total_duration)})")
            lines.append(f"   {sug.description}\n")

    lines.append("Which one catches your eye? Or tell me what you're going for — audience, goal, vibe — and I'll build something custom.")
    return "\n".join(lines)


def format_response_chat(resp: ConversationResponse) -> str:
    lines = [resp.message]

    if resp.segments and not resp.updated_edit_plan:
        lines.append("\n**Moments I found:**")
        for seg in resp.segments:
            lines.append(f"- **{fmt_time(seg.start)}-{fmt_time(seg.end)}** {seg.label}")

    if resp.updated_edit_plan:
        total = sum(s.end - s.start for s in resp.updated_edit_plan)
        lines.append(f"\n**Your cut** ({fmt_time(total)}):")
        for i, seg in enumerate(resp.updated_edit_plan, 1):
            dur = seg.end - seg.start
            lines.append(f"  {i}. **{fmt_time(seg.start)}-{fmt_time(seg.end)}** ({dur:.0f}s) — {seg.label}")

    return "\n".join(lines)


# ── Sidebar ─────────────────────────────────────────────────────────────────────

with st.sidebar:
    st.markdown('<p class="hero-title" style="font-size:1.4rem;">in</p>', unsafe_allow_html=True)
    st.caption("LinkedIn Video Creator")

    api_key = st.text_input("Gemini API Key", value=st.session_state.api_key, type="password")
    if api_key:
        st.session_state.api_key = api_key

    tl_key = st.text_input("Twelve Labs API Key", value=st.session_state.tl_api_key, type="password")
    if tl_key:
        st.session_state.tl_api_key = tl_key

    if st.session_state.phase not in ("welcome", "processing"):
        st.divider()

        if st.session_state.edit_plan:
            plan = st.session_state.edit_plan
            total = sum(s.end - s.start for s in plan)
            st.markdown(f'<span class="duration-badge">{fmt_time(total)}</span> **{len(plan)} clips**', unsafe_allow_html=True)

            for i, seg in enumerate(plan):
                st.caption(f"{i+1}. {fmt_time(seg.start)}-{fmt_time(seg.end)} {seg.label}")

            if st.button("Generate Video", type="primary", use_container_width=True):
                st.session_state.phase = "rendering"
                st.rerun()

        if st.session_state.linkedin_post:
            st.divider()
            st.markdown("**Post Copy**")
            st.caption(st.session_state.linkedin_post.body[:150] + "...")

        st.divider()
        if st.button("Start Over", use_container_width=True):
            if st.session_state.session_info and st.session_state.tl_api_key:
                cleanup_session(st.session_state.tl_api_key, st.session_state.session_info.get("index_id", ""))
            for key in list(st.session_state.keys()):
                del st.session_state[key]
            init_state()
            st.rerun()


# ── Phase: Welcome ──────────────────────────────────────────────────────────────

if st.session_state.phase == "welcome":
    col_spacer_l, col_center, col_spacer_r = st.columns([1, 2, 1])

    with col_center:
        st.markdown('<p class="hero-title">LinkedIn Video Creator</p>', unsafe_allow_html=True)
        st.markdown('<p class="hero-sub">Drop a video. Tell me your goal. Get a LinkedIn-ready cut + post copy.</p>', unsafe_allow_html=True)
        st.write("")

        if not st.session_state.api_key or not st.session_state.tl_api_key:
            st.info("Add your Gemini and Twelve Labs API keys in the sidebar to get started.")

        uploaded_file = st.file_uploader(
            "Upload your video",
            type=["mp4", "mov", "webm", "avi", "mkv"],
            help="MP4, MOV, WebM, AVI, MKV up to ~200MB",
            label_visibility="collapsed",
        )

        if uploaded_file:
            st.video(uploaded_file)

            col1, col2 = st.columns([3, 1])
            with col2:
                both_keys = st.session_state.api_key and st.session_state.tl_api_key
                go = st.button("Let's go", type="primary", use_container_width=True, disabled=not both_keys)

            if go and both_keys:
                with tempfile.NamedTemporaryFile(delete=False, suffix=Path(uploaded_file.name).suffix) as tmp:
                    tmp.write(uploaded_file.read())
                    st.session_state.video_path = tmp.name

                st.session_state.video_filename = uploaded_file.name
                st.session_state.video_bytes = open(st.session_state.video_path, "rb").read()
                st.session_state.video_duration = get_video_duration(st.session_state.video_path)
                st.session_state.phase = "processing"
                st.rerun()


# ── Phase: Processing ───────────────────────────────────────────────────────────

elif st.session_state.phase == "processing":
    col_spacer_l, col_center, col_spacer_r = st.columns([1, 2, 1])

    with col_center:
        st.markdown('<p class="hero-title">Watching your video...</p>', unsafe_allow_html=True)

        if st.session_state.video_bytes:
            st.video(st.session_state.video_bytes)

        status_text = st.empty()
        progress = st.progress(0)

        try:
            status_text.caption("Uploading to Twelve Labs...")
            progress.progress(0.15)

            session_info = create_session(
                api_key=st.session_state.tl_api_key,
                video_path=st.session_state.video_path,
                filename=st.session_state.video_filename,
                on_status=lambda msg: status_text.caption(msg),
            )
            st.session_state.session_info = session_info
            progress.progress(0.5)

            status_text.caption("Analyzing content for LinkedIn...")
            briefing = tl_generate_briefing(
                api_key=st.session_state.tl_api_key,
                indexed_asset_id=session_info["indexed_asset_id"],
                on_status=lambda msg: status_text.caption(msg),
            )
            st.session_state.briefing = briefing
            progress.progress(0.85)

            status_text.caption("Starting your creative session...")
            _, chat_session = create_chat(
                gemini_api_key=st.session_state.api_key,
                briefing=briefing,
            )
            st.session_state.gemini_chat = chat_session
            progress.progress(1.0)

            add_chat("assistant", format_briefing_chat(briefing))

            st.session_state.phase = "chat"
            st.rerun()

        except Exception as e:
            st.error(f"Something went wrong: {e}")
            if st.button("Try Again"):
                st.session_state.phase = "welcome"
                st.rerun()


# ── Phase: Chat ─────────────────────────────────────────────────────────────────

elif st.session_state.phase == "chat":
    col_left, col_right = st.columns([3, 2])

    with col_left:
        chat_container = st.container(height=620)

        with chat_container:
            for msg in st.session_state.chat_messages:
                with st.chat_message(msg["role"], avatar="in" if msg["role"] == "assistant" else None):
                    st.markdown(msg["content"])

        if user_input := st.chat_input("Tell me about your LinkedIn goal..."):
            add_chat("user", user_input)

            with chat_container:
                with st.chat_message("user"):
                    st.markdown(user_input)

                with st.chat_message("assistant", avatar="in"):
                    with st.spinner(""):
                        try:
                            if st.session_state.gemini_chat is None:
                                _, chat_session = create_chat(
                                    gemini_api_key=st.session_state.api_key,
                                    briefing=st.session_state.briefing,
                                )
                                st.session_state.gemini_chat = chat_session

                            response = converse(
                                chat=st.session_state.gemini_chat,
                                user_message=user_input,
                                edit_plan=st.session_state.edit_plan,
                                linkedin_post=st.session_state.linkedin_post,
                                twelve_labs_api_key=st.session_state.tl_api_key,
                                indexed_asset_id=st.session_state.session_info["indexed_asset_id"],
                            )

                            if response.updated_edit_plan is not None:
                                st.session_state.edit_plan = response.updated_edit_plan
                            if response.linkedin_post is not None:
                                st.session_state.linkedin_post = response.linkedin_post

                            response_text = format_response_chat(response)
                            st.markdown(response_text)
                            add_chat("assistant", response_text)

                        except Exception as e:
                            error_msg = f"Hit a snag: {e}"
                            st.error(error_msg)
                            add_chat("assistant", error_msg)

            st.rerun()

    with col_right:
        if st.session_state.video_bytes:
            st.video(st.session_state.video_bytes)
            if st.session_state.video_duration:
                st.caption(f"Source: {fmt_time(st.session_state.video_duration)}")

        if st.session_state.edit_plan:
            st.markdown("---")
            plan = st.session_state.edit_plan
            st.markdown(render_edit_plan_inline(plan), unsafe_allow_html=True)

            if st.button("Generate Video", type="primary", use_container_width=True, key="gen_main"):
                st.session_state.phase = "rendering"
                st.rerun()

        if st.session_state.linkedin_post:
            st.markdown("---")
            st.markdown("**Post Preview**")
            st.markdown(render_post_preview(st.session_state.linkedin_post), unsafe_allow_html=True)

            st.download_button(
                "Copy Post Text",
                data=_build_post_text(st.session_state.linkedin_post),
                file_name="linkedin-post.txt",
                mime="text/plain",
                use_container_width=True,
            )


# ── Phase: Rendering ────────────────────────────────────────────────────────────

elif st.session_state.phase == "rendering":
    col_spacer_l, col_center, col_spacer_r = st.columns([1, 2, 1])

    with col_center:
        st.markdown('<p class="hero-title">Creating your LinkedIn video...</p>', unsafe_allow_html=True)

        plan = st.session_state.edit_plan
        total = sum(s.end - s.start for s in plan)
        st.caption(f"Assembling {len(plan)} clips into a {fmt_time(total)} video")

        progress = st.progress(0)
        status = st.empty()

        try:
            status.caption("Extracting and joining clips...")
            progress.progress(0.3)

            output_path = render_cutdown(
                source_path=st.session_state.video_path,
                segments=plan,
            )

            progress.progress(1.0)
            st.session_state.rendered_path = output_path
            st.session_state.phase = "done"
            st.rerun()

        except Exception as e:
            st.error(f"Rendering failed: {e}")
            if st.button("Back to Chat"):
                st.session_state.phase = "chat"
                st.rerun()


# ── Phase: Done ─────────────────────────────────────────────────────────────────

elif st.session_state.phase == "done":
    st.markdown('<p class="hero-title">Your LinkedIn content is ready</p>', unsafe_allow_html=True)
    st.write("")

    col_video, col_post = st.columns([3, 2])

    with col_video:
        if st.session_state.rendered_path and Path(st.session_state.rendered_path).exists():
            with open(st.session_state.rendered_path, "rb") as f:
                cutdown_bytes = f.read()

            st.video(cutdown_bytes)

            plan = st.session_state.edit_plan
            total = sum(s.end - s.start for s in plan)

            c1, c2, c3 = st.columns(3)
            with c1:
                st.markdown(f'<div class="stat-number">{fmt_time(total)}</div><div class="stat-label">Duration</div>', unsafe_allow_html=True)
            with c2:
                st.markdown(f'<div class="stat-number">{len(plan)}</div><div class="stat-label">Clips</div>', unsafe_allow_html=True)
            with c3:
                ratio = "16:9"
                st.markdown(f'<div class="stat-number">{ratio}</div><div class="stat-label">Aspect</div>', unsafe_allow_html=True)

            st.download_button(
                "Download Video",
                data=cutdown_bytes,
                file_name="linkedin-video.mp4",
                mime="video/mp4",
                type="primary",
                use_container_width=True,
            )

    with col_post:
        if st.session_state.linkedin_post:
            st.markdown("**Your LinkedIn Post**")
            st.markdown(render_post_preview(st.session_state.linkedin_post), unsafe_allow_html=True)
            st.write("")

            post_text = _build_post_text(st.session_state.linkedin_post)
            st.download_button(
                "Download Post Copy",
                data=post_text,
                file_name="linkedin-post.txt",
                mime="text/plain",
                use_container_width=True,
            )
        else:
            st.info("No post copy was generated. You can go back and ask for one.")

    st.markdown("---")
    col_a, col_b = st.columns(2)
    with col_a:
        if st.button("Refine Further", use_container_width=True):
            st.session_state.phase = "chat"
            st.rerun()
    with col_b:
        if st.button("New Video", use_container_width=True):
            if st.session_state.session_info and st.session_state.tl_api_key:
                cleanup_session(st.session_state.tl_api_key, st.session_state.session_info.get("index_id", ""))
            for key in list(st.session_state.keys()):
                del st.session_state[key]
            init_state()
            st.rerun()


# ── Utilities ───────────────────────────────────────────────────────────────────

def _build_post_text(post: LinkedInPost) -> str:
    lines = []
    if post.headline:
        lines.append(post.headline)
        lines.append("")
    lines.append(post.body)
    if post.hashtags:
        lines.append("")
        lines.append(" ".join(f"#{h}" for h in post.hashtags))
    return "\n".join(lines)

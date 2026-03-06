# Video Cutdown Studio

Upload a long-form video, converse with AI about its content, and generate polished cutdowns — without touching a timeline.

## How it works

1. **Upload** — Drop a video file (MP4, MOV, WebM, AVI, MKV up to ~200MB)
2. **Briefing** — Pegasus 1.2 watches the video and presents its structure, strongest moments, and cutdown suggestions
3. **Converse** — Chat naturally to refine the edit plan ("make it 45 seconds", "lead with the outdoor scenes", "skip the intro")
4. **Generate** — One click renders the final cutdown using FFmpeg

## Setup

```bash
cd video-cutdown
pip install -r requirements.txt
```

Copy `.env.example` to `.env` and add your Twelve Labs API key:

```bash
cp .env.example .env
# Edit .env and set TWELVE_LABS_API_KEY
```

FFmpeg must be installed:

```bash
# macOS
brew install ffmpeg

# Ubuntu
sudo apt install ffmpeg
```

## Run

```bash
streamlit run app.py
```

## Tech Stack

- **Twelve Labs Pegasus 1.2** — video understanding, conversational analysis, timecoded moment extraction
- **Streamlit** — UI with chat interface, video player, and edit plan visualization
- **FFmpeg** — video clip extraction and concatenation
- **Pydantic** — structured data models for segments, edit plans, and API responses

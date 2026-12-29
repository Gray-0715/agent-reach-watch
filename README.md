# agent-reach-watch

<p align="center">
  <img src="docs/agent-reach-watch.webp" alt="Example 3x2 video contact sheet generated from Blender's open movie Sintel (CC BY)" width="780" />
</p>

**In plain English:** A read-only skill that lets AI coding agents read web/social links and actually *watch* videos by turning them into compact timestamped contact sheets and local speech transcripts.

> Built with AI agents. Example contact sheet above uses Blender Foundation's open movie *Sintel* (Creative Commons Attribution).

## Features

- **Timestamped Contact Sheets:** Packs deduplicated scene/keyframe captures into `3x3` grids so vision models scan an entire video in a few image reads instead of burning tokens on 100 raw frames.
- **Offline Speech Transcription:** Uses native captions first, then falls back to local `faster-whisper` (CPU `int8` or CUDA `float16`) with Silero VAD — no API keys required.
- **Multi-Model Friendly (`--compact`):** Works with vision models, tight-context models (16K), and text-only models (`--detail transcript`).
- **Safe Instagram Reel Helper:** Reads captions and transcripts without modifying or corrupting saved cookie files, with anonymous retry for public reels.
- **Read-Only by Design:** Never posts, comments, likes, or messages on your behalf.

## Tech Used

- Python 3.10+, `yt-dlp`, `ffmpeg`, `faster-whisper`
- Unified Agent Reach CLI + Markdown `SKILL.md` spec for AI coding agents

## Credits

- Built to extend [Panniantong/Agent-Reach](https://github.com/Panniantong/Agent-Reach)
- Video-watching engine adapted from [bradautomates/claude-video](https://github.com/bradautomates/claude-video) (MIT License)

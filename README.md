# Stream Clipper v3 (Pro Automated Clipping Pipeline)

Turn YouTube, Twitch, Kick live streams, VODs, or local video files into **professionally edited 9:16 vertical shorts** (TikTok, Reels, YouTube Shorts).

## What's New in v3
- **Editing Styles (`--style`)**:
  - `viral` (default): Smart punch-in zooms synced to hype/reaction peaks, subtle contrast/saturation pop, vignette, animated progress bar, timed hook banner (fades out after ~3.8s so it doesn't block the face), and broadcast audio compression + loudness mastering.
  - `cinematic`: Filmic color grade, smooth slow push-in, clean vignette, soft subtitles.
  - `chaos`: Stronger reaction punch-in zooms, high-saturation pop, vibrant pink/red accents.
  - `clean`: Crisp unedited broadcast look, minimal processing.
- **6 Pro Video Layouts (`--layout`)**:
  - `split`: Gaming 40/60 split (facecam top, gameplay bottom, accent divider, auto-blurs duplicate cam in gameplay).
  - `pip`: Full-screen 9:16 gameplay with a **rounded-corner floating facecam** + accent border.
  - `podcast_split`: Auto-detects 2 speakers (left & right) and stacks them 50/50 vertically.
  - `speaker_track`: Full 9:16 vertical crop that **smoothly tracks the active speaker** with zero black bars.
  - `crop`: Classic 4:5 centered frame over a **blurred ambient background** (or `black` via `--bg-style black`).
  - `fill`: Full-frame gameplay over blurred ambient background (when no facecam is present).
- **Upgraded Facecam & Gameplay Vision**:
  - Multi-aspect border detection (`16:9`, `4:3`, `1:1`, `3:4`) + temporal motion verification (ignores static HUD character portraits!).
  - Automatic per-clip scene-change re-verification (handles switching from "Just Chatting" to "In-Game").
  - **Action-Saliency Gameplay Reframe (`--focus action` / `auto`)**: Tracks inter-frame motion energy (masking out the facecam) to center on the actual gameplay action.
- **Multi-Band Hype Detection & Smart Bounds**:
  - FFT audio analysis: loudness + local bursts + high-frequency scream/laughter band (2–6 kHz) + spectral flux onset density.
  - **Chat Emote & Hype-Word Velocity**: Weights `KEKW`, `LUL`, `POG`, `CLIP IT`, `WTF`, `???`, and ALL-CAPS spam higher than normal chat.
  - **Valley-Aware Pre-Roll**: Places clip start in a quiet setup valley ~60% before the payoff peak, snaps to sentence pauses, and optionally **jump-cuts internal dead air** (`--trim-silence`).
- **5 Pro Caption Styles (`--caption-style`)**: `hormozi` (with keyword color emphasis), `karaoke`, `neon`, `boxed`, `minimal`, plus safe-zone placement and optional profanity censoring (`--censor`).
- **Multi-LLM + Performance**:
  - Supports **Gemini (`GEMINI_API_KEY`)**, **OpenAI (`OPENAI_API_KEY`)**, **Groq (`GROQ_API_KEY`)**, and **Cohere (`COHERE_API_KEY`)**.
  - **Parallel clip rendering**, **hardware encoder auto-detection** (`h264_nvenc`, `h264_videotoolbox`, `h264_qsv`, or `libx264`), auto-extracted **cover thumbnails** (`*_thumb.jpg`), and `manifest.json`.

## Quick Start (Local)
```bash
pip install -r requirements.txt
python clipper.py --mode selftest
python clipper.py --url "https://www.twitch.tv/videos/..." --mode vod --style viral --layout auto --caption-style hormozi
```

## GitHub Actions Setup
1. Push `clipper.py`, `stream_clipper/`, `requirements.txt`, `README.md`, and `.github/workflows/clipper.yml` to your repo.
2. Add any LLM key under *Settings -> Secrets and variables -> Actions*: `GEMINI_API_KEY`, `OPENAI_API_KEY`, `GROQ_API_KEY`, or `COHERE_API_KEY` (plus optional `YT_COOKIES`, `PROXY_URL`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`).
3. Run *Actions -> Stream Clipper -> Run workflow* (start with `mode = selftest` or `mode = preview`).

"""Configuration, presets, themes, and CLI/environment parsing for Stream Clipper v3."""
import argparse
import os

SR = 16000
PAD = 0.8
MIN_LIVE_SCORE = float(os.getenv("MIN_LIVE_SCORE", "0.22"))

NICHE_HINT = {
    "gaming": "gaming stream: clutch plays, rage, jump scares, fails, epic wins, funny reactions to the game or chat",
    "irl": "IRL stream: unexpected events, confrontations, funny interactions with strangers or chat, shocking moments",
    "podcast": "podcast: hot takes, strong opinions, funny stories, arguments, emotional or controversial statements, quotable lines",
}

NICHE_SIGNAL_WEIGHT = {"gaming": 0.50, "irl": 0.40, "podcast": 0.25}

QUALITY = {
    "standard": ("veryfast", 20),
    "high": ("medium", 17),
    "max": ("slow", 15),
}

# Editing styles control pacing, punch-in zooms, color grading, progress bar, and audio mastering
EDIT_STYLES = {
    "viral": {
        "zoom_punch": True,
        "zoom_strength": 0.15,
        "slow_push": 0.04,
        "color_grade": "contrast=1.06:saturation=1.12:brightness=0.01",
        "vignette": True,
        "sharpen": 0.45,
        "progress_bar": True,
        "progress_color": "0xFFE600",
        "divider_color": "0xFFE600",
        "hook_duration": 3.8,
        "compress_audio": True,
    },
    "cinematic": {
        "zoom_punch": False,
        "zoom_strength": 0.0,
        "slow_push": 0.06,
        "color_grade": "contrast=1.08:saturation=1.05:gamma=0.97",
        "vignette": True,
        "sharpen": 0.30,
        "progress_bar": False,
        "progress_color": "0xFFFFFF",
        "divider_color": "0xFFFFFF",
        "hook_duration": 4.0,
        "compress_audio": True,
    },
    "chaos": {
        "zoom_punch": True,
        "zoom_strength": 0.22,
        "slow_push": 0.05,
        "color_grade": "contrast=1.10:saturation=1.20:brightness=0.02",
        "vignette": True,
        "sharpen": 0.55,
        "progress_bar": True,
        "progress_color": "0xFF2E63",
        "divider_color": "0xFF2E63",
        "hook_duration": 3.5,
        "compress_audio": True,
    },
    "clean": {
        "zoom_punch": False,
        "zoom_strength": 0.0,
        "slow_push": 0.0,
        "color_grade": "",
        "vignette": False,
        "sharpen": 0.25,
        "progress_bar": False,
        "progress_color": "0xFFFFFF",
        "divider_color": "0xCCCCCC",
        "hook_duration": 4.0,
        "compress_audio": False,
    },
}

CAPTION_STYLES = ["hormozi", "karaoke", "neon", "boxed", "minimal"]
LAYOUT_CHOICES = ["auto", "split", "pip", "podcast_split", "speaker_track", "crop", "fill"]
BG_STYLES = ["blur", "black", "gradient"]


def truthy(v):
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def parse_args(argv=None):
    e = os.getenv
    ap = argparse.ArgumentParser(description="Stream Clipper v3 - Pro automated stream & video clipping")
    ap.add_argument("--url", default=e("IN_URL", ""))
    ap.add_argument("--mode", default=e("IN_MODE", "auto"), choices=["auto", "vod", "live", "selftest", "preview"])
    ap.add_argument("--niche", default=e("IN_NICHE", "gaming"), choices=list(NICHE_HINT))
    ap.add_argument("--num-clips", dest="num_clips", type=int, default=int(e("IN_NUM_CLIPS", "5") or 5))
    ap.add_argument("--clip-len", dest="clip_len", type=int, default=int(e("IN_CLIP_LEN", "45") or 45))
    ap.add_argument("--start", default=e("IN_START", ""))
    ap.add_argument("--end", default=e("IN_END", ""))
    ap.add_argument("--segment-minutes", dest="segment_minutes", type=float, default=float(e("IN_SEGMENT_MINUTES", "10") or 10))
    ap.add_argument("--live-max-minutes", dest="live_max_minutes", type=float, default=float(e("IN_LIVE_MAX_MINUTES", "330") or 330))

    # Editing, captions & layout options
    ap.add_argument("--style", default=e("IN_STYLE", "viral"), choices=list(EDIT_STYLES))
    ap.add_argument("--captions", default=e("IN_CAPTIONS", "true"))
    ap.add_argument("--caption-style", dest="caption_style", default=e("IN_CAPTION_STYLE", "hormozi"), choices=CAPTION_STYLES)
    ap.add_argument("--hook", default=e("IN_HOOK", "true"))
    ap.add_argument("--hook-duration", dest="hook_duration", default=e("IN_HOOK_DURATION", "auto"))
    ap.add_argument("--progress-bar", dest="progress_bar", default=e("IN_PROGRESS_BAR", "auto"))
    ap.add_argument("--trim-silence", dest="trim_silence", default=e("IN_TRIM_SILENCE", "auto"))
    ap.add_argument("--censor", default=e("IN_CENSOR", "false"))

    ap.add_argument("--resolution", default=e("IN_RESOLUTION", "1080"), choices=["1080", "1440"])
    ap.add_argument("--focus", default=e("IN_FOCUS", "auto"), choices=["auto", "action", "center", "face", "left", "right"])
    ap.add_argument("--layout", default=e("IN_LAYOUT", "auto"), choices=LAYOUT_CHOICES)
    ap.add_argument("--facecam", default=e("IN_FACECAM", "auto"),
                    choices=["auto", "none", "top-left", "top-right", "bottom-left", "bottom-right"])
    ap.add_argument("--cam-size", dest="cam_size", default=e("IN_CAM_SIZE", "25"))
    ap.add_argument("--cam-ratio", dest="cam_ratio", type=float, default=float(e("IN_CAM_RATIO", "0.40") or 0.40))
    ap.add_argument("--game-fit", dest="game_fit", default=e("IN_GAME_FIT", "fill"), choices=["fill", "wide"])
    ap.add_argument("--bg-style", dest="bg_style", default=e("IN_BG_STYLE", "blur"), choices=BG_STYLES)

    ap.add_argument("--quality", default=e("IN_QUALITY", "high"), choices=list(QUALITY))
    ap.add_argument("--hwaccel", default=e("IN_HWACCEL", "auto"), choices=["auto", "none", "nvenc", "videotoolbox", "qsv"])
    ap.add_argument("--snap", default=e("IN_SNAP", "true"))
    ap.add_argument("--language", default=e("IN_LANGUAGE", "auto"))
    ap.add_argument("--whisper-model", dest="whisper_model", default=e("IN_WHISPER_MODEL", "base"))
    ap.add_argument("--fps", default=e("IN_FPS", "auto"))
    ap.add_argument("--workers", type=int, default=int(e("IN_WORKERS", "0") or 0))
    ap.add_argument("--auto-continue", dest="auto_continue", default=e("IN_AUTO_CONTINUE", "true"))
    ap.add_argument("--chain-index", dest="chain_index", default=e("IN_CHAIN_INDEX", "0") or "0")
    ap.add_argument("--out", default=e("OUT_DIR", "output"))

    c = ap.parse_args(argv)
    c.captions = truthy(c.captions)
    c.hook = truthy(c.hook)
    c.censor = truthy(c.censor)
    c.auto_continue = truthy(c.auto_continue)
    c.snap = truthy(c.snap)
    return c

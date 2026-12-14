"""Clip delivery: local metadata, JSON manifest, GitHub Releases, and Telegram."""
import json
import os
import shutil
import subprocess
from pathlib import Path

from .media import log

RELEASE_TAG = f"clips-{os.getenv('GITHUB_RUN_ID', 'local')}"
_release_made = False


def gh_ready():
    return bool(shutil.which("gh") and os.getenv("GH_TOKEN") and os.getenv("GITHUB_REPOSITORY"))


def deliver(video, meta, thumb=None):
    global _release_made
    video = Path(video)
    txt = video.with_suffix(".txt")
    txt.write_text(meta, encoding="utf-8")

    files = [str(video), str(txt)]
    if thumb and Path(thumb).exists():
        files.append(str(thumb))

    if gh_ready():
        try:
            if not _release_made:
                subprocess.run(
                    ["gh", "release", "create", RELEASE_TAG,
                     "--title", f"Clips (run {os.getenv('GITHUB_RUN_ID', '')})",
                     "--notes", "Professionally edited clips from Stream Clipper v3"],
                    capture_output=True, text=True,
                )
                _release_made = True
            r = subprocess.run(["gh", "release", "upload", RELEASE_TAG, *files, "--clobber"],
                               capture_output=True, text=True)
            log("uploaded to release" if r.returncode == 0 else "release upload failed: " + r.stderr[-200:])
        except Exception as e:
            log("release upload error:", e)

    tok, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if tok and chat and video.exists() and video.stat().st_size < 49 * 1024 * 1024:
        try:
            import requests
            with open(video, "rb") as f:
                requests.post(
                    f"https://api.telegram.org/bot{tok}/sendVideo",
                    data={"chat_id": chat, "caption": meta[:900], "supports_streaming": "true"},
                    files={"video": f},
                    timeout=300,
                )
        except Exception as e:
            log("telegram error:", str(e)[:120])


def write_manifest(out_dir, entries):
    if not entries:
        return
    p = Path(out_dir) / "manifest.json"
    existing = []
    if p.exists():
        try:
            existing = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            existing = []
    existing.extend(entries)
    p.write_text(json.dumps(existing, indent=2, ensure_ascii=False), encoding="utf-8")

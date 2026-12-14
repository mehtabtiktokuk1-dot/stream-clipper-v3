"""Multi-band audio hype detection, chat emote velocity, valley-aware bounds, and silence jump-cuts."""
import math
import os
import re
import threading
import time

import numpy as np

from .config import SR
from .media import log

HYPE_CHAT_RE = re.compile(
    r"\b(kekw|lulw?|omegalul|poggers|pog|monkas|pepega|catjam|clip(\s*it)?|wtf|omg|bro|insane|crazy|clutch|gg|ez|w+|l+)\b|[!?]{2,}",
    re.IGNORECASE,
)

_whisper = None
_wlock = threading.Lock()


def robust_z(v):
    med = np.median(v)
    mad = np.median(np.abs(v - med)) * 1.4826 + 1e-6
    return (v - med) / mad


def smooth(v, w):
    w = max(1, int(w))
    if w == 1 or len(v) == 0:
        return v.copy()
    k = np.ones(w, dtype=np.float32) / w
    pad = w // 2
    vp = np.pad(v, (pad, w - 1 - pad), mode="edge")
    return np.convolve(vp, k, mode="valid")


def audio_signal(a16):
    """Per-second excitement (0..1) combining loudness, local bursts, vocal/scream bands, and spectral flux."""
    n = len(a16) // SR
    if n <= 0:
        return np.zeros(0, dtype=np.float32), np.zeros(0, dtype=np.float32)

    db = np.zeros(n, dtype=np.float32)
    zc = np.zeros(n, dtype=np.float32)
    hi_ratio = np.zeros(n, dtype=np.float32)
    flux = np.zeros(n, dtype=np.float32)

    # Hann window + frequency masks for 1-second chunks (rfft of 16000 samples -> 1 Hz/bin)
    win = np.hanning(SR).astype(np.float32)
    prev_mag = None
    step = 200

    for s in range(0, n, step):
        e = min(n, s + step)
        x = a16[s * SR:e * SR].astype(np.float32).reshape(e - s, SR) / 32768.0
        db[s:e] = 20.0 * np.log10(np.sqrt((x ** 2).mean(1)) + 1e-7)
        zc[s:e] = (np.diff(np.signbit(x), axis=1) != 0).sum(1) / SR

        spec = np.abs(np.fft.rfft(x * win, axis=1))
        total_e = spec[:, 50:7500].sum(1) + 1e-6
        hi_e = spec[:, 2000:6000].sum(1)
        hi_ratio[s:e] = hi_e / total_e

        # Spectral flux across consecutive seconds
        if prev_mag is not None:
            shifted = np.vstack([prev_mag[None, :], spec[:-1]])
        else:
            shifted = np.vstack([spec[0:1], spec[:-1]])
        diff = np.maximum(0.0, spec - shifted)
        flux[s:e] = diff.sum(1) / total_e
        prev_mag = spec[-1]

    loud = np.clip(robust_z(db) / 4.0, 0, 1)
    local = smooth(db, 61)
    burst = np.clip((db - local) / 11.0, 0, 1)
    zgate = np.clip(robust_z(zc) / 4.0, 0, 1) * (db > np.median(db))
    scream = np.clip(robust_z(hi_ratio) / 3.5, 0, 1) * (db > np.median(db) - 3.0)
    onset = np.clip(robust_z(flux) / 4.0, 0, 1) * (db > np.median(db) - 5.0)

    sig = 0.34 * loud + 0.30 * burst + 0.14 * zgate + 0.12 * scream + 0.10 * onset
    sig[db < -55] = 0
    return np.clip(sig, 0, 1), db


def chat_signal(chat_events, n):
    """Compute per-second chat excitement from (time_sec, weight) or raw timestamps."""
    if not chat_events or len(chat_events) < 10 or n <= 0:
        return None
    counts = np.zeros(n, dtype=np.float32)
    valid = 0
    for item in chat_events:
        if isinstance(item, (tuple, list)):
            t, w = float(item[0]), float(item[1])
        else:
            t, w = float(item), 1.0
        idx = int(t)
        if 0 <= idx < n:
            counts[idx] += w
            valid += 1
    if valid < 10:
        return None
    c = smooth(counts, 5)
    return np.clip(c / (np.percentile(c, 98) + 1e-6), 0, 1)


def score_chat_message(msg):
    """Weight a chat message higher when it contains emotes, hype words, caps, or exclamation bursts."""
    txt = str(msg.get("message") or "")
    w = 1.0
    if HYPE_CHAT_RE.search(txt):
        w += 1.4
    letters = [ch for ch in txt if ch.isalpha()]
    if len(letters) >= 4 and sum(ch.isupper() for ch in letters) / len(letters) > 0.7:
        w += 0.7
    return min(3.5, w)


def heat_signal(info, start, n):
    hm = (info or {}).get("heatmap")
    if not hm:
        return None
    arr = np.zeros(int((info.get("duration") or 0) + 2), dtype=np.float32)
    for b in hm:
        arr[int(b["start_time"]):int(math.ceil(b["end_time"]))] = b["value"]
    out = arr[int(start):int(start) + n]
    if len(out) < n:
        out = np.pad(out, (0, n - len(out)))
    return out if out.max() > 0 else None


def combine_signals(audio, chat, heat):
    parts, ws = [audio], [0.50]
    if chat is not None:
        parts.append(chat)
        ws.append(0.38)
    if heat is not None:
        parts.append(heat)
        ws.append(0.25)
    ws = np.array(ws) / sum(ws)
    return sum(w * p for w, p in zip(ws, parts))


def pick_peaks(sig, clip_len, count):
    n = len(sig)
    sm = smooth(sig, max(3, int(min(10, clip_len / 4))))
    res = []
    for _ in range(count):
        i = int(np.argmax(sm))
        if sm[i] <= 0.03:
            break
        res.append((i, float(sm[i])))
        sm[max(0, i - int(clip_len * 0.9)):min(n, i + int(clip_len * 0.9))] = -1
    return res


def valley_start(sig, peak_idx, clip_len, n):
    """Place clip start in a setup valley 52-68% of clip_len before the payoff peak."""
    ideal = peak_idx - 0.60 * clip_len
    lo = max(0.0, peak_idx - 0.75 * clip_len)
    hi = max(lo + 1.0, peak_idx - 0.42 * clip_len)
    lo_i, hi_i = int(lo), min(n - 1, int(hi))
    if hi_i > lo_i + 2:
        win = smooth(sig[lo_i:hi_i + 1], 3)
        # Prefer quiet setup valley near the ideal 60% pre-roll offset
        idx_grid = np.arange(lo_i, hi_i + 1, dtype=np.float32)
        cost = win + 0.18 * np.abs(idx_grid - ideal) / max(clip_len, 1.0)
        s0 = float(lo_i + int(np.argmin(cost)))
    else:
        s0 = max(0.0, ideal)
    return float(min(max(0.0, s0), max(0.0, n - clip_len)))


def fetch_vod_chat(url, start, end, limit=420):
    events = []

    def work():
        try:
            from chat_downloader import ChatDownloader
            chat = ChatDownloader().get_chat(url, start_time=int(start), end_time=int(end),
                                             message_groups=["messages"])
            for m in chat:
                t = m.get("time_in_seconds")
                if t is not None:
                    events.append((float(t) - start, score_chat_message(m)))
        except Exception as e:
            log("chat replay not available:", str(e)[:120])

    th = threading.Thread(target=work, daemon=True)
    th.start()
    th.join(limit)
    log(f"chat messages collected: {len(events)}")
    return list(events)


LIVE_CHAT = []


def start_live_chat(url):
    def work():
        try:
            from chat_downloader import ChatDownloader
            for m in ChatDownloader().get_chat(url, message_groups=["messages"]):
                LIVE_CHAT.append((time.time(), score_chat_message(m)))
        except Exception as e:
            log("live chat not available:", str(e)[:120])

    threading.Thread(target=work, daemon=True).start()


def get_whisper(name):
    global _whisper
    if _whisper is None:
        from faster_whisper import WhisperModel
        _whisper = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=os.cpu_count() or 2)
    return _whisper


def transcribe(a16, cfg):
    x = a16.astype(np.float32) / 32768.0
    with _wlock:
        model = get_whisper(cfg.whisper_model)
        segs, _ = model.transcribe(
            x,
            language=None if cfg.language in ("", "auto") else cfg.language,
            word_timestamps=True,
            vad_filter=True,
            beam_size=1,
            condition_on_previous_text=False,
        )
        words, text = [], []
        for s in segs:
            if getattr(s, "no_speech_prob", 0) > 0.6 and getattr(s, "avg_logprob", 0) < -1.0:
                continue
            text.append(s.text.strip())
            for w in (s.words or []):
                if w.word.strip():
                    words.append({"w": w.word.strip(), "s": float(w.start), "e": float(w.end)})
    return " ".join(text).strip(), words


def snap_bounds(words, pre, L, tol=3.5):
    """Snap clip start/end to natural sentence pauses and trim leading dead air."""
    if len(words) < 6:
        return pre, pre + L
    cuts = []
    for a, b in zip(words, words[1:]):
        gap = b["s"] - a["e"]
        if gap >= 0.35 or (a["w"][-1:] in ".?!" and gap >= 0.15):
            cuts.append((a["e"], b["s"]))
    if not cuts:
        return pre, pre + L
    ns = min(cuts, key=lambda c: abs(c[1] - pre))
    st = max(0.0, ns[1] - 0.12) if abs(ns[1] - pre) <= tol else pre
    ne = min(cuts, key=lambda c: abs(c[0] - (pre + L)))
    en = ne[0] + 0.30 if abs(ne[0] - (pre + L)) <= tol else pre + L
    if not (0.75 * L <= en - st <= 1.25 * L):
        return pre, pre + L
    return st, en


def compute_jump_cuts(words, dur, min_gap=0.80, keep_pad=0.18):
    """Find internal dead-air gaps > min_gap and return kept [(s, e)] segments + remapped words."""
    if not words or dur < 8.0:
        return [(0.0, dur)], words
    cuts = []
    # Trim leading dead air > 0.8s
    if words[0]["s"] > 0.85:
        cuts.append((0.0, max(0.0, words[0]["s"] - 0.20)))
    for a, b in zip(words, words[1:]):
        gap = b["s"] - a["e"]
        if gap > min_gap:
            cs, ce = a["e"] + keep_pad, b["s"] - keep_pad
            if ce - cs > 0.25:
                cuts.append((cs, ce))
    if not cuts:
        return [(0.0, dur)], words

    segs = []
    cur = 0.0
    for cs, ce in cuts:
        if cs > cur + 0.05:
            segs.append((cur, cs))
        cur = ce
    if dur > cur + 0.05:
        segs.append((cur, dur))
    if not segs or sum(e - s for s, e in segs) < min(6.0, dur * 0.5):
        return [(0.0, dur)], words

    # Remap word timestamps into concatenated timeline
    new_words = []
    for w in words:
        offset = 0.0
        for s, e in segs:
            if w["e"] <= s:
                break
            if w["s"] >= e:
                offset += (e - s)
                continue
            ns = offset + max(0.0, w["s"] - s)
            ne = offset + max(0.05, min(e, w["e"]) - s)
            new_words.append(dict(w, s=ns, e=ne))
            break
    return segs, new_words


def extract_peak_offsets(sig_slice, dur, max_peaks=3):
    """Return top 1..max_peaks relative timestamps (in seconds) for dynamic punch-in zooms."""
    if len(sig_slice) < 4:
        return []
    sm = smooth(sig_slice, 2)
    peaks = []
    work = sm.copy()
    for _ in range(max_peaks):
        i = int(np.argmax(work))
        if work[i] < 0.45:
            break
        t = float(i) + 0.4
        if 1.0 <= t <= max(1.5, dur - 1.0):
            peaks.append(t)
        work[max(0, i - 4):min(len(work), i + 5)] = -1
    return sorted(peaks)

"""Pro ASS caption engine: Hormozi, Karaoke, Neon, Boxed, Minimal, keyword emphasis, and timed hooks."""
import re
import subprocess
import textwrap

HYPE_WORDS = {
    "insane", "crazy", "impossible", "bro", "what", "wait", "watch", "never", "always",
    "clutch", "dead", "killed", "win", "won", "lose", "lost", "omg", "wtf", "stop",
    "crazy!", "insane!", "no", "way", "god", "holy", "hell", "money", "million", "viral",
}

PROFANITY_RE = re.compile(r"\b(fuck\w*|shit\w*|bitch\w*|asshole\w*|motherfuck\w*)\b", re.IGNORECASE)

_FONTS_CACHE = None


def _available_fonts():
    global _FONTS_CACHE
    if _FONTS_CACHE is not None:
        return _FONTS_CACHE
    try:
        out = subprocess.run(["fc-list", ":", "family"], capture_output=True, text=True, timeout=5).stdout
        _FONTS_CACHE = {line.strip().lower() for line in out.splitlines() if line.strip()}
    except Exception:
        _FONTS_CACHE = set()
    return _FONTS_CACHE


def pick_font(preferred):
    avail = _available_fonts()
    if not avail:
        return preferred[0]
    for f in preferred:
        if any(f.lower() in a for a in avail):
            return f
    return "DejaVu Sans"


def _cs(t):
    cs = int(round(max(0.0, t) * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _esc(s):
    return re.sub(r"[{}\\]", " ", s).replace("\n", " ")


def _censor_word(w):
    return PROFANITY_RE.sub(lambda m: m.group(0)[0] + "*" * (len(m.group(0)) - 1), w)


def group_words(words, max_words=3, max_chars=20, gap=0.50):
    groups, cur = [], []
    for w in words:
        if cur and (
            len(cur) >= max_words
            or sum(len(x["w"]) + 1 for x in cur) + len(w["w"]) > max_chars
            or w["s"] - cur[-1]["e"] > gap
            or cur[-1]["w"][-1:] in ".?!,"
        ):
            groups.append(cur)
            cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    return groups


def _caption_y(layout, cam_ratio=0.40):
    if layout == "split":
        return int(round(1920 * cam_ratio))
    if layout == "podcast_split":
        return 960
    if layout in ("pip", "fill", "speaker_track"):
        return 1390
    return 1495


def _hook_y(layout):
    if layout in ("split", "podcast_split", "pip", "fill", "speaker_track"):
        return 155
    return 215


def build_ass(
    words,
    hook,
    dur,
    captions=True,
    hook_on=True,
    layout="crop",
    caption_style="hormozi",
    cam_ratio=0.40,
    hook_duration=3.8,
    highlight_words=None,
    censor=False,
):
    cap_y = _caption_y(layout, cam_ratio)
    hook_y = _hook_y(layout)
    full_screen = layout in ("split", "podcast_split", "pip", "fill", "speaker_track")

    font_bold = pick_font(["Montserrat", "Anton", "Bebas Neue", "DejaVu Sans"])
    font_clean = pick_font(["DM Sans", "Montserrat", "DejaVu Sans"])
    font_neon = pick_font(["Bebas Neue", "Montserrat", "DejaVu Sans"])

    style_cfg = {
        "hormozi": dict(font=font_bold, size=82, prim="&H00FFFFFF", sec="&H0000E6FF", out="&H00000000", back="&H80000000", bstyle=1, bord=8, shad=4, upper=True),
        "karaoke": dict(font=font_bold, size=76, prim="&H00FFFFFF", sec="&H0000D7FF", out="&H00181818", back="&H80000000", bstyle=1, bord=6, shad=3, upper=True),
        "neon":    dict(font=font_neon, size=88, prim="&H00FFFFFF", sec="&H00FFE600", out="&H00FF33CC", back="&H00000000", bstyle=1, bord=6, shad=0, upper=True),
        "boxed":   dict(font=font_bold, size=72, prim="&H00FFFFFF", sec="&H0000E6FF", out="&H00121212", back="&H00121212", bstyle=3, bord=14, shad=0, upper=True),
        "minimal": dict(font=font_clean, size=64, prim="&H00F5F5F5", sec="&H00FFFFFF", out="&H00101010", back="&H70000000", bstyle=1, bord=4, shad=2, upper=False),
    }.get(caption_style, None)
    if style_cfg is None:
        style_cfg = dict(font=font_bold, size=82, prim="&H00FFFFFF", sec="&H0000E6FF", out="&H00000000", back="&H80000000", bstyle=1, bord=8, shad=4, upper=True)

    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{style_cfg['font']},{style_cfg['size']},{style_cfg['prim']},{style_cfg['sec']},{style_cfg['out']},{style_cfg['back']},-1,0,0,0,100,100,0,0,{style_cfg['bstyle']},{style_cfg['bord']},{style_cfg['shad']},5,50,50,0,1
Style: Glow,{style_cfg['font']},{style_cfg['size']},{style_cfg['out']},{style_cfg['out']},{style_cfg['out']},&H00000000,-1,0,0,0,100,100,0,0,1,12,0,5,50,50,0,1
Style: Hook,{font_bold},66,&H00000000,&H00000000,&H0000E6FF,&H0000E6FF,-1,0,0,0,100,100,0,0,3,16,0,5,55,55,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    if hook_on and hook:
        lines = textwrap.wrap(_esc(hook.upper()), width=18)[:3]
        size = 58 if max(len(l) for l in lines) > 14 else 66
        if full_screen:
            size = max(48, size - 8)
        hdur = dur if hook_duration is None else min(dur, float(hook_duration))
        fad = "\\fad(150,350)" if hdur < dur - 0.3 else "\\fad(180,0)"
        ev.append(
            f"Dialogue: 3,{_cs(0)},{_cs(hdur)},Hook,,0,0,0,,"
            f"{{\\an5\\pos(540,{hook_y})\\fs{size}{fad}\\fscx92\\fscy92\\t(0,140,\\fscx100\\fscy100)}}"
            + "\\N".join(lines)
        )

    hi_set = {w.lower().strip(".,!?") for w in (highlight_words or [])} | HYPE_WORDS

    if captions and words:
        proc = []
        for w in words:
            if w["s"] >= dur:
                continue
            txt = _esc(w["w"])
            if censor:
                txt = _censor_word(txt)
            if style_cfg["upper"]:
                txt = txt.upper()
            proc.append(dict(w, w=txt, e=min(w["e"], dur)))

        for g in group_words(proc, max_words=4 if caption_style == "minimal" else 3):
            for i, w in enumerate(g):
                s = w["s"]
                e = g[i + 1]["s"] if i + 1 < len(g) else min(w["e"] + 0.22, dur)
                if e <= s:
                    e = s + 0.12

                if caption_style == "minimal":
                    if i > 0:
                        continue
                    e = min(g[-1]["e"] + 0.20, dur)
                    line = " ".join(x["w"] for x in g)
                    ev.append(f"Dialogue: 2,{_cs(s)},{_cs(e)},Cap,,0,0,0,,{{\\an5\\pos(540,{cap_y})\\fad(60,60)}}{line}")
                    continue

                if caption_style == "neon":
                    plain = " ".join(x["w"] for x in g)
                    ev.append(f"Dialogue: 1,{_cs(s)},{_cs(e)},Glow,,0,0,0,,{{\\an5\\pos(540,{cap_y})\\blur5\\3a&H60&}}{plain}")

                parts = []
                for j, x in enumerate(g):
                    clean_tok = x["w"].lower().strip(".,!?")
                    is_hype = clean_tok in hi_set or "!" in x["w"]
                    if j == i:
                        col = "&H00365EFF&" if (is_hype and caption_style == "hormozi") else style_cfg["sec"]
                        scale = 118 if is_hype else 112
                        parts.append(f"{{\\1c{col}\\fscx{scale}\\fscy{scale}}}" + x["w"] + "{\\r}")
                    else:
                        parts.append(x["w"])
                txt = " ".join(parts)
                pop = "\\fscx86\\fscy86\\t(0,85,\\fscx100\\fscy100)" if i == 0 else ""
                ev.append(f"Dialogue: 2,{_cs(s)},{_cs(e)},Cap,,0,0,0,,{{\\an5\\pos(540,{cap_y}){pop}}}{txt}")

    return head + "\n".join(ev) + "\n"

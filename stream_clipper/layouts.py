"""Video layout planning, FFmpeg filtergraph builder, PiP masks, color grading, and rendering."""
import subprocess
from pathlib import Path

from .audio_hype import compute_jump_cuts
from .captions import build_ass
from .config import EDIT_STYLES, QUALITY, truthy
from .media import detect_hw_encoder, grab_frames, inp_args, log, src_dims
from .vision import (
    detect_gameplay_focus,
    detect_podcast_speakers,
    face_focus,
    find_cam,
    track_speaker_x,
)


def _ev(v):
    return max(2, int(v) // 2 * 2)


def _zoom_expr(dur, st, peak_times):
    terms = []
    push = float(st.get("slow_push") or 0.0)
    if push > 0:
        terms.append(f"{push:.3f}*min(1\\,t/{max(dur, 1.0):.2f})")
    if st.get("zoom_punch") and peak_times:
        zs = float(st.get("zoom_strength") or 0.14)
        for tp in peak_times[:3]:
            terms.append(f"{zs:.3f}*max(0\\,1-abs(t-{tp:.2f})/0.65)")
    if not terms:
        return None
    return "1+" + "+".join(terms)


def _piecewise_x_expr(keyframes, max_x):
    """Build a smooth piecewise-linear FFmpeg x(t) expression from [(t, norm_pos)]."""
    if not keyframes or max_x <= 1:
        return "0"
    if len(keyframes) == 1:
        return f"{keyframes[0][1] * max_x:.1f}"
    expr = f"{keyframes[-1][1] * max_x:.1f}"
    for (t0, p0), (t1, p1) in reversed(list(zip(keyframes, keyframes[1:]))):
        dt = max(0.01, t1 - t0)
        x0, x1 = p0 * max_x, p1 * max_x
        seg = f"({x0:.1f}+({x1 - x0:.1f})*(t-{t0:.2f})/{dt:.2f})"
        expr = f"if(lt(t\\,{t1:.2f})\\,{seg}\\,{expr})"
    return f"clip({expr}\\,0\\,{max_x:.1f})"


def _make_pip_assets(tmp, w, h, radius, border_px, border_rgb=(255, 230, 0)):
    """Generate rounded-corner alpha mask and border overlay PNGs for PiP webcam."""
    from PIL import Image, ImageDraw

    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=radius, fill=255)
    mask_path = Path(tmp) / "pip_mask.png"
    mask.save(mask_path)

    border = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(border).rounded_rectangle(
        [0, 0, w - 1, h - 1], radius=radius, outline=border_rgb + (245,), width=border_px
    )
    border_path = Path(tmp) / "pip_border.png"
    border.save(border_path)
    return mask_path, border_path


def split_geometry(vw, vh, cam, W, fit="fill", focus="auto", cam_ratio=0.40, action_x=0.5):
    """Gaming 40/60 split geometry in source pixels and output pixels."""
    OH = W * 16 // 9
    Pc = _ev(OH * cam_ratio)
    Pg = OH - Pc
    x0, y0, x1, y1 = cam["rect"][0] * vw, cam["rect"][1] * vh, cam["rect"][2] * vw, cam["rect"][3] * vh
    cw, ch = max(16.0, x1 - x0), max(16.0, y1 - y0)
    ac = W / Pc
    if cw / ch > ac:
        ccw, cch = ch * ac, ch
    else:
        ccw, cch = cw, cw / ac
    fx, fy = (cam["face"][0] * vw, cam["face"][1] * vh) if cam.get("face") else ((x0 + x1) / 2, (y0 + y1) / 2)
    ccx = min(max(fx - ccw / 2, x0), x1 - ccw)
    ccy = min(max(fy - cch * 0.45, y0), y1 - cch)

    ag = W / Pg
    gw, gh = min(vw, vh * ag), min(vh, vw / ag)
    cam_cx = (x0 + x1) / 2 / vw
    if focus == "left":
        gfocus = 0.0
    elif focus == "right":
        gfocus = 1.0
    elif focus == "center":
        gfocus = 0.5
    elif focus == "action":
        gfocus = action_x
    else:
        # Auto: blend motion saliency away from cam corner
        away = 0.85 if cam_cx < 0.4 else (0.15 if cam_cx > 0.6 else 0.5)
        gfocus = 0.55 * action_x + 0.45 * away

    gx, gy = (vw - gw) * gfocus, (vh - gh) / 2
    if fit == "wide":
        blur = True
    else:
        ix = max(0, min(x1, gx + gw) - max(x0, gx))
        iy = max(0, min(y1, gy + gh) - max(y0, gy))
        blur = (ix * iy) / max(cw * ch, 1.0) > 0.08
    return {
        "Pc": Pc,
        "Pg": Pg,
        "OH": OH,
        "cam": (_ev(ccw), _ev(cch), _ev(ccx), _ev(ccy)),
        "game": (_ev(gw), _ev(gh), _ev(gx), _ev(gy)),
        "blur": (_ev(x1 - x0 + 8), _ev(y1 - y0 + 8), _ev(max(0, x0 - 4)), _ev(max(0, y0 - 4))) if blur else None,
    }


def game_chain(g, W, P, mode, sharpen=0.35):
    pre, cur = "", "a"
    if g and g.get("blur"):
        bw, bh, bx, by = g["blur"]
        pre = (
            f"[a]split=2[g1][g2];"
            f"[g2]crop={bw}:{bh}:{bx}:{by},boxblur=luma_radius=24:luma_power=3:chroma_radius=12[bl];"
            f"[g1][bl]overlay={bx}:{by}[ab];"
        )
        cur = "ab"
    cas_f = f",cas={sharpen:.2f}" if sharpen > 0 else ""
    if mode == "wide":
        return pre + (
            f"[{cur}]split=2[ga][gb];"
            f"[ga]scale={W}:{P}:force_original_aspect_ratio=increase,crop={W}:{P},"
            f"boxblur=luma_radius=40:luma_power=2:chroma_radius=20,eq=brightness=-0.08[bgb];"
            f"[gb]scale={W}:-2:flags=lanczos,setsar=1{cas_f}[fgp];"
            f"[bgb][fgp]overlay=0:(H-h)/2[game];"
        )
    gw, gh, gx, gy = g["game"]
    return pre + f"[{cur}]crop={gw}:{gh}:{gx}:{gy},scale={W}:{P}:flags=lanczos,setsar=1{cas_f}[game];"


def plan_layout(src, ss, dur, cfg, tmp):
    vw, vh, sfps = src_dims(src)
    frames = grab_frames(src, ss, min(max(dur, 6.0), 25.0), 8, tmp, tag="plan_frames")
    layout = cfg.layout
    cam = None
    speakers = None

    if layout == "auto":
        if cfg.niche == "gaming":
            cam = find_cam(src, ss, dur, cfg, tmp, vw, vh, frames=frames) if cfg.facecam != "none" else None
            layout = "split" if cam is not None else "fill"
        elif cfg.niche == "podcast":
            speakers = detect_podcast_speakers(frames)
            layout = "podcast_split" if speakers else "speaker_track"
        else:
            speakers = detect_podcast_speakers(frames)
            layout = "podcast_split" if speakers else "speaker_track"
    elif layout in ("split", "pip"):
        if cfg.facecam != "none":
            cam = find_cam(src, ss, dur, cfg, tmp, vw, vh, frames=frames)
        if cam is None:
            log("no facecam found -> falling back to full-screen gameplay fill")
            layout = "fill"
    elif layout == "podcast_split":
        speakers = detect_podcast_speakers(frames)
        if not speakers:
            log("2 speakers not detected -> falling back to speaker_track")
            layout = "speaker_track"

    focus_x = 0.5
    track_kfs = None
    action_x = 0.5
    if layout == "crop":
        f = {"center": 0.5, "left": 0.0, "right": 1.0}.get(cfg.focus)
        focus_x = f if f is not None else face_focus(frames)
    elif layout == "speaker_track":
        track_kfs = track_speaker_x(frames, dur, vw, vh)
    elif layout in ("split", "pip", "fill"):
        if cfg.focus in ("auto", "action"):
            action_x = detect_gameplay_focus(frames, cam=cam)

    want = {"30": 30.0, "60": 60.0}.get(str(cfg.fps), 60.0 if cfg.niche == "gaming" else 30.0)
    fps = min(want, max(24.0, sfps))
    return {
        "vw": vw,
        "vh": vh,
        "layout": layout,
        "cam": cam,
        "speakers": speakers,
        "focus": focus_x,
        "track_kfs": track_kfs,
        "action_x": action_x,
        "fps": fps,
    }


def _color_and_polish(st, W, OH, dur, progress_on):
    parts = []
    if st.get("color_grade"):
        parts.append(f"eq={st['color_grade']}")
    if st.get("vignette"):
        parts.append("vignette=PI/5")
    if progress_on:
        bh = max(6, _ev(8 * (W / 1080.0)))
        pcol = st.get("progress_color", "0xFFE600")
        parts.append(f"drawbox=x=0:y={OH - bh}:w='trunc(iw*t/{max(dur, 0.5):.2f})':h={bh}:color={pcol}@0.92:t=fill")
    return ",".join(parts)


def render_clip(
    src,
    dur,
    words,
    hook,
    out,
    cfg,
    tmp,
    plan=None,
    captions=None,
    hook_on=None,
    peak_times=None,
    highlight_words=None,
):
    tmp = Path(tmp)
    tmp.mkdir(parents=True, exist_ok=True)
    captions = cfg.captions if captions is None else captions
    hook_on = cfg.hook if hook_on is None else hook_on
    ss = src["ss"]
    plan = plan or plan_layout(src, ss, dur, cfg, tmp)
    st = EDIT_STYLES.get(getattr(cfg, "style", "viral"), EDIT_STYLES["viral"])

    # Silence jump-cuts (optional: auto in podcast or explicit)
    trim_on = truthy(cfg.trim_silence) if str(getattr(cfg, "trim_silence", "auto")).lower() != "auto" else (cfg.niche == "podcast")
    jump_segs = [(0.0, dur)]
    if trim_on and words:
        jump_segs, words = compute_jump_cuts(words, dur)
    effective_dur = sum(e - s for s, e in jump_segs)

    W = 1440 if cfg.resolution == "1440" else 1080
    OH = W * 16 // 9
    H45 = W * 5 // 4
    Y45 = round(OH * 0.21875)
    k = W / 1080.0
    lay = plan["layout"]
    fps = plan["fps"]
    fit = getattr(cfg, "game_fit", "fill")
    cam_ratio = min(0.50, max(0.28, float(getattr(cfg, "cam_ratio", 0.40))))
    sharpen = float(st.get("sharpen", 0.35))

    if str(getattr(cfg, "hook_duration", "auto")).lower() == "full":
        hdur = None
    elif str(getattr(cfg, "hook_duration", "auto")).lower() == "auto":
        hdur = st.get("hook_duration", 3.8)
    else:
        hdur = float(cfg.hook_duration)

    ass_path = tmp / "sub.ass"
    ass_path.write_text(
        build_ass(
            words,
            hook,
            effective_dur,
            captions=captions,
            hook_on=hook_on,
            layout=lay,
            caption_style=getattr(cfg, "caption_style", "hormozi"),
            cam_ratio=cam_ratio,
            hook_duration=hdur,
            highlight_words=highlight_words,
            censor=getattr(cfg, "censor", False),
        ),
        encoding="utf-8",
    )

    progress_on = truthy(cfg.progress_bar) if str(getattr(cfg, "progress_bar", "auto")).lower() != "auto" else st.get("progress_bar", False)
    polish = _color_and_polish(st, W, OH, effective_dur, progress_on)
    asst = f"{polish + ',' if polish else ''}ass={ass_path.name},format=yuv420p[vout]"

    ains = 1 if len(src["inputs"]) > 1 else 0
    extra_inputs = []

    # Optional jump-cut pre-chain
    if len(jump_segs) > 1 or jump_segs[0][0] > 0.05 or jump_segs[0][1] < dur - 0.05:
        vparts, aparts, vlabels, alabels = [], [], [], []
        for idx, (js, je) in enumerate(jump_segs):
            vparts.append(f"[0:v:0]trim=start={js:.3f}:end={je:.3f},setpts=PTS-STARTPTS[vseg{idx}]")
            aparts.append(f"[{ains}:a:0]atrim=start={js:.3f}:end={je:.3f},asetpts=PTS-STARTPTS[aseg{idx}]")
            vlabels.append(f"[vseg{idx}]")
            alabels.append(f"[aseg{idx}]")
        nseg = len(jump_segs)
        pre_fg = (
            ";".join(vparts + aparts)
            + ";"
            + "".join(vlabels)
            + f"concat=n={nseg}:v=1:a=0[vbase];"
            + "".join(alabels)
            + f"concat=n={nseg}:v=0:a=1[abase];"
        )
        vin = "[vbase]"
        amap = "[abase]"
    else:
        pre_fg = ""
        vin = "[0:v:0]"
        amap = f"{ains}:a:0?"

    zexpr = _zoom_expr(effective_dur, st, peak_times or [])

    if lay == "split":
        g = split_geometry(plan["vw"], plan["vh"], plan["cam"], W, fit, cfg.focus, cam_ratio=cam_ratio, action_x=plan["action_x"])
        cw, ch, cx, cy = g["cam"]
        line = _ev(6 * k)
        dcol = st.get("divider_color", "0xFFE600")
        cam_f = f"[b]crop={cw}:{ch}:{cx}:{cy},scale={W}:{g['Pc']}:flags=lanczos,setsar=1,cas={min(0.6, sharpen + 0.1):.2f}"
        if zexpr and st.get("zoom_punch"):
            cam_f += (
                f",scale=w='trunc({W}*({zexpr})/2)*2':h='trunc({g['Pc']}*({zexpr})/2)*2':eval=frame:flags=lanczos,"
                f"crop={W}:{g['Pc']}:'(iw-{W})/2':'(ih-{g['Pc']})/2'"
            )
        fg = (
            pre_fg
            + f"{vin}fps={fps:g},split=2[a][b];"
            + cam_f + "[cam];"
            + game_chain(g, W, g["Pg"], fit, sharpen=sharpen)
            + f"[cam][game]vstack=inputs=2,drawbox=x=0:y={g['Pc'] - line // 2}:w={W}:h={line}:color={dcol}:t=fill,{asst}"
        )

    elif lay == "pip":
        g = split_geometry(plan["vw"], plan["vh"], plan["cam"], W, fit="wide", focus=cfg.focus, action_x=plan["action_x"])
        cam_r = plan["cam"]["rect"]
        vw, vh = plan["vw"], plan["vh"]
        cx0, cy0, cx1, cy1 = cam_r[0] * vw, cam_r[1] * vh, cam_r[2] * vw, cam_r[3] * vh
        cw, ch = _ev(cx1 - cx0), _ev(cy1 - cy0)
        pip_w = _ev(W * 0.34)
        pip_h = _ev(pip_w * ch / max(cw, 1))
        rad = _ev(24 * k)
        bpx = max(3, int(4 * k))
        mask_p, border_p = _make_pip_assets(tmp, pip_w, pip_h, rad, bpx)
        m_idx = len(src["inputs"]) + len(extra_inputs)
        extra_inputs.append({"url": str(mask_p), "headers": None, "loop": False})
        b_idx = len(src["inputs"]) + len(extra_inputs)
        extra_inputs.append({"url": str(border_p), "headers": None, "loop": False})

        px = _ev(W - pip_w - 28 * k) if ((cx0 + cx1) / 2 / vw) > 0.5 else _ev(28 * k)
        py = _ev(220 * k)
        fg = (
            pre_fg
            + f"{vin}fps={fps:g},split=2[a][b];"
            + game_chain(g, W, OH, "wide", sharpen=sharpen)
            + f"[b]crop={cw}:{ch}:{_ev(cx0)}:{_ev(cy0)},scale={pip_w}:{pip_h}:flags=lanczos,setsar=1,format=rgba[cam_rgb];"
            + f"[{m_idx}:v:0]format=gray[pmask];"
            + f"[cam_rgb][pmask]alphamerge[cam_round];"
            + f"[game][cam_round]overlay={px}:{py}:shortest=0[with_cam];"
            + f"[with_cam][{b_idx}:v:0]overlay={px}:{py}:shortest=0,{asst}"
        )

    elif lay == "podcast_split":
        vw, vh = plan["vw"], plan["vh"]
        Pt = _ev(OH * 0.5)
        Pb = OH - Pt
        ar = W / Pt
        cw = _ev(min(vw * 0.55, vh * ar))
        ch = _ev(min(vh, cw / ar))
        (lx, ly), (rx, ry) = plan["speakers"]
        x1 = _ev(min(max(0, lx * vw - cw / 2), vw - cw))
        y1 = _ev(min(max(0, ly * vh - ch * 0.42), vh - ch))
        x2 = _ev(min(max(0, rx * vw - cw / 2), vw - cw))
        y2 = _ev(min(max(0, ry * vh - ch * 0.42), vh - ch))
        line = _ev(6 * k)
        dcol = st.get("divider_color", "0xFFE600")
        fg = (
            pre_fg
            + f"{vin}fps={fps:g},split=2[s1][s2];"
            + f"[s1]crop={cw}:{ch}:{x1}:{y1},scale={W}:{Pt}:flags=lanczos,setsar=1,cas={sharpen:.2f}[top];"
            + f"[s2]crop={cw}:{ch}:{x2}:{y2},scale={W}:{Pb}:flags=lanczos,setsar=1,cas={sharpen:.2f}[bot];"
            + f"[top][bot]vstack=inputs=2,drawbox=x=0:y={Pt - line // 2}:w={W}:h={line}:color={dcol}:t=fill,{asst}"
        )

    elif lay == "speaker_track":
        vw, vh = plan["vw"], plan["vh"]
        cw = _ev(min(vw, vh * 9 / 16))
        ch = _ev(min(vh, cw * 16 / 9))
        max_x = max(0, vw - cw)
        xexpr = _piecewise_x_expr(plan.get("track_kfs"), max_x)
        cy = _ev((vh - ch) / 2)
        zpart = ""
        if zexpr:
            zpart = (
                f",scale=w='trunc({W}*({zexpr})/2)*2':h='trunc({OH}*({zexpr})/2)*2':eval=frame:flags=lanczos,"
                f"crop={W}:{OH}:'(iw-{W})/2':'(ih-{OH})/2'"
            )
        fg = (
            pre_fg
            + f"{vin}fps={fps:g},crop={cw}:{ch}:'{xexpr}':{cy},scale={W}:{OH}:flags=lanczos,setsar=1,cas={sharpen:.2f}"
            + zpart
            + "," + asst
        )

    elif lay == "fill":
        fg = pre_fg + f"{vin}fps={fps:g}[a];" + game_chain(None, W, OH, "wide", sharpen=sharpen) + f"[game]{asst}"

    else:  # crop (4:5 with blur / gradient / black background)
        bg = getattr(cfg, "bg_style", "blur")
        zpart = (
            f"scale=w='trunc({W}*({zexpr})/2)*2':h='trunc({H45}*({zexpr})/2)*2':eval=frame:flags=lanczos,"
            f"crop={W}:{H45}:'(iw-{W})/2':'(ih-{H45})/2',"
            if zexpr
            else f"scale={W}:{H45}:flags=lanczos,"
        )
        fg_crop = (
            f"crop=w='trunc(min(iw\\,ih*4/5)/2)*2':h='trunc(min(ih\\,iw*5/4)/2)*2':"
            f"x='(iw-ow)*{plan['focus']:.4f}':y='(ih-oh)/2',"
            + zpart
            + f"setsar=1,cas={sharpen:.2f}"
        )
        if bg == "blur":
            fg = (
                pre_fg
                + f"{vin}fps={fps:g},split=2[bgsrc][fgsrc];"
                + f"[bgsrc]scale={W}:{OH}:force_original_aspect_ratio=increase,crop={W}:{OH},"
                + f"boxblur=luma_radius=45:luma_power=2:chroma_radius=20,eq=brightness=-0.16[bg];"
                + f"[fgsrc]{fg_crop}[fg];"
                + f"[bg][fg]overlay=0:{Y45},{asst}"
            )
        else:
            fg = pre_fg + f"{vin}fps={fps:g},{fg_crop},pad={W}:{OH}:0:{Y45}:black,{asst}"

    # Audio mastering chain
    af_parts = ["highpass=f=75"]
    if st.get("compress_audio"):
        af_parts.append("acompressor=threshold=-16dB:ratio=3:attack=8:release=120:makeup=2dB")
    af_parts.append("loudnorm=I=-14:TP=-1.0:LRA=9")
    af_parts.append("afade=t=in:d=0.08")
    af_parts.append(f"afade=t=out:st={max(0.0, effective_dur - 0.18):.2f}:d=0.18")
    af = ",".join(af_parts)
    if pre_fg:
        fg = fg + f";[abase]{af}[aout]"
        amap = "[aout]" 

    preset, crf = QUALITY.get(cfg.quality, QUALITY["high"])
    vcodec = detect_hw_encoder(getattr(cfg, "hwaccel", "auto"))
    enc_args = ["-c:v", vcodec]
    if vcodec == "libx264":
        enc_args += ["-preset", preset, "-crf", str(crf), "-profile:v", "high"]
    elif vcodec == "h264_nvenc":
        enc_args += ["-preset", "p5", "-cq", str(crf)]
    else:
        enc_args += ["-b:v", "12M"]

    out = Path(out).resolve()
    cmd = ["ffmpeg", "-y", "-v", "error"]
    for i in src["inputs"]:
        cmd += inp_args(i, ss)
    for ei in extra_inputs:
        cmd += ["-i", ei["url"]]
    cmd += [
        "-t", f"{dur:.3f}",
        "-filter_complex", fg,
        "-map", "[vout]",
        "-map", amap,
        *([] if pre_fg else ["-af", af]),
        *enc_args,
        "-maxrate", "30M",
        "-bufsize", "60M",
        "-colorspace", "bt709",
        "-color_primaries", "bt709",
        "-color_trc", "bt709",
        "-c:a", "aac",
        "-b:a", "256k",
        "-ar", "48000",
        "-movflags", "+faststart",
        str(out),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=str(tmp), timeout=600)
    if r.returncode != 0:
        raise RuntimeError("render failed: " + r.stderr[-900:])

    # Extract peak-moment cover thumbnail
    thumb_t = min(max(0.5, (peak_times[0] if peak_times else effective_dur * 0.4)), max(0.5, effective_dur - 0.5))
    thumb = out.with_name(out.stem + "_thumb.jpg")
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-ss", f"{thumb_t:.2f}", "-i", str(out), "-frames:v", "1", "-q:v", "2", str(thumb)],
        capture_output=True,
        timeout=30,
    )
    return plan, effective_dur

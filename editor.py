"""Analyse der Clips (Szenen, Bewegung, Schärfe, Lautstärke, Sprache) und Schnitt der Reels mit ffmpeg."""
import json
import logging
import shutil
import subprocess
from pathlib import Path

import cv2
import numpy as np

import config

log = logging.getLogger(__name__)

W, H, FPS = 1080, 1920, 30
PROXY_H = 360          # Analyse-Auflösung (spart Rechenzeit auf dem kleinen Server)
PROXY_FPS = 10
WIN_SEC = 2.0          # Länge eines Kandidaten-Ausschnitts (kurz = schnelle Schnitte)
EDGE_SKIP = 0.6        # Anfang/Ende jedes Clips ignorieren (Brille an-/ausschalten)
MAX_CANDIDATES = 45
MAX_PER_CLIP = 12     # bei wenigen Clips automatisch mehr


def run(cmd, **kw):
    log.debug("RUN %s", " ".join(map(str, cmd)))
    res = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if res.returncode != 0:
        raise RuntimeError(f"Befehl fehlgeschlagen: {cmd[0]}\n{res.stderr[-2000:]}")
    return res.stdout


def probe(path):
    out = json.loads(run(["ffprobe", "-v", "error", "-show_streams", "-show_format",
                          "-of", "json", str(path)]))
    v = next((s for s in out["streams"] if s["codec_type"] == "video"), None)
    has_audio = any(s["codec_type"] == "audio" for s in out["streams"])
    dur = float(out["format"].get("duration") or (v or {}).get("duration") or 0)
    return {"duration": dur, "has_audio": has_audio,
            "width": int(v["width"]) if v else 0, "height": int(v["height"]) if v else 0}


# ---------------------------------------------------------------- Analyse

def make_proxy(src, dst):
    """Kleine Kopie für die Analyse (360p, 10 fps, ohne Ton)."""
    if not dst.exists():
        run(["ffmpeg", "-y", "-v", "error", "-i", str(src),
             "-vf", f"scale=-2:{PROXY_H},fps={PROXY_FPS}", "-an",
             "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", str(dst)])
    return dst


def extract_wav(src, dst):
    if not dst.exists():
        run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000",
             "-c:a", "pcm_s16le", str(dst)])
    return dst


def detect_scenes(proxy, duration):
    """Szenenwechsel mit PySceneDetect. Gibt Liste von (start, ende) in Sekunden zurück."""
    try:
        from scenedetect import ContentDetector, detect
        scenes = detect(str(proxy), ContentDetector(threshold=27.0, min_scene_len=PROXY_FPS))
        cuts = [(s.get_seconds(), e.get_seconds()) for s, e in scenes]
    except Exception as e:  # noqa: BLE001
        log.warning("Szenenerkennung fehlgeschlagen (%s) – nutze ganzen Clip", e)
        cuts = []
    return cuts or [(0.0, duration)]


def frame_metrics(proxy):
    """Pro Frame: Bewegung (Differenz zum Vorgänger) und Schärfe (Laplace-Varianz)."""
    cap = cv2.VideoCapture(str(proxy))
    motion, sharp, prev = [], [], None
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        g = cv2.resize(g, (g.shape[1] // 2, g.shape[0] // 2))
        sharp.append(cv2.Laplacian(g, cv2.CV_64F).var())
        motion.append(0.0 if prev is None else float(np.mean(cv2.absdiff(g, prev))))
        prev = g
    cap.release()
    return np.array(motion), np.array(sharp)


def audio_rms(wav):
    """Lautstärke pro 0,1 s."""
    import wave
    with wave.open(str(wav)) as w:
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)
        rate = w.getframerate()
    hop = rate // 10
    if len(data) < hop:
        return np.zeros(1)
    n = len(data) // hop
    return np.sqrt(np.mean(data[: n * hop].reshape(n, hop) ** 2, axis=1)) / 32768.0


_whisper = None


def transcribe(wav):
    """Wörter mit Zeitstempeln (faster-whisper, CPU). Leere Liste, wenn deaktiviert/fehlgeschlagen."""
    global _whisper
    if not config.WHISPER_ENABLED:
        return []
    try:
        from faster_whisper import WhisperModel
        if _whisper is None:
            _whisper = WhisperModel(config.WHISPER_MODEL, device="cpu", compute_type="int8")
        # WAV selbst einlesen (16 kHz mono) – umgeht den PyAV-Decoder von faster-whisper,
        # der mit neueren PyAV-Versionen abstürzt ("metadata_errors").
        import wave
        with wave.open(str(wav), "rb") as wf:
            audio = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        if audio.size < 16000:
            return []
        segments, _ = _whisper.transcribe(audio, language="de", word_timestamps=True,
                                          vad_filter=True, beam_size=1)
        words = []
        for seg in segments:
            for wd in seg.words or []:
                if wd.probability is not None and wd.probability < 0.35:
                    continue
                words.append({"start": float(wd.start), "end": float(wd.end), "word": wd.word.strip()})
        return words
    except Exception as e:  # noqa: BLE001
        log.warning("Whisper fehlgeschlagen: %s", e)
        return []


def _norm(x):
    x = np.asarray(x, dtype=float)
    if x.size == 0 or np.ptp(x) < 1e-9:
        return np.zeros_like(x)
    return (x - x.min()) / np.ptp(x)


def save_thumb(src, t, dst, width=384):
    run(["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", str(src), "-frames:v", "1",
         "-vf", f"scale={width}:-2", "-q:v", "4", str(dst)])
    return dst


def save_strip(src, start, end, dst, height=300):
    """Drei Standbilder (Anfang, Mitte, Ende) nebeneinander – so sieht die KI auch Bewegung/Action."""
    d = end - start
    ts = [start + d * 0.15, start + d * 0.5, start + d * 0.85]
    cmd = ["ffmpeg", "-y", "-v", "error"]
    for t in ts:
        cmd += ["-ss", f"{t:.2f}", "-i", str(src)]
    fc = ";".join(f"[{i}:v]scale=-2:{height},setsar=1[v{i}]" for i in range(3)) + ";[v0][v1][v2]hstack=inputs=3"
    try:
        run(cmd + ["-filter_complex", fc, "-frames:v", "1", "-q:v", "5", str(dst)])
    except Exception:
        return save_thumb(src, (start + end) / 2, dst)
    return dst


def analyze_clip(ci, src: Path, work: Path):
    """Zerlegt einen Clip in Kandidaten-Ausschnitte mit Bewertung."""
    info = probe(src)
    dur = info["duration"]
    stem = f"c{ci}"
    proxy = make_proxy(src, work / f"{stem}_proxy.mp4")
    motion, sharp = frame_metrics(proxy)
    rms, words = np.zeros(1), []
    if info["has_audio"]:
        wav = extract_wav(src, work / f"{stem}.wav")
        rms = audio_rms(wav)
        words = transcribe(wav)
    scenes = detect_scenes(proxy, dur)

    def window(ws, we, speech=False):
        fs, fe = int(ws * PROXY_FPS), max(int(ws * PROXY_FPS) + 1, int(we * PROXY_FPS))
        m = float(np.mean(motion[fs:fe])) if fs < len(motion) else 0.0
        sh = float(np.median(sharp[fs:fe])) if fs < len(sharp) else 0.0
        seg_rms = rms[int(ws * 10):max(int(ws * 10) + 1, int(we * 10))] if rms.size > 1 else np.zeros(1)
        # Spitzen zählen (Jubel, Schlag, Lachen) – nicht nur Durchschnitt
        a = float(0.5 * np.mean(seg_rms) + 0.5 * np.max(seg_rms)) if seg_rms.size else 0.0
        wtext = " ".join(w["word"] for w in words if ws <= (w["start"] + w["end"]) / 2 <= we)
        return {"clip": ci, "src": str(src), "start": round(ws, 2), "end": round(we, 2),
                "motion": m, "sharp": sh, "loud": a, "text": wtext, "speech": speech}

    windows = []
    for s, e in scenes:
        s, e = max(s, EDGE_SKIP), min(e, dur - EDGE_SKIP)
        if e - s < 1.2:
            continue
        n = max(1, round((e - s) / WIN_SEC))
        step = (e - s) / n
        for k in range(n):
            windows.append(window(s + k * step, s + (k + 1) * step))

    # Ganze Sätze als eigene Ausschnitte, damit Gesprochenes nicht mitten im Satz abgeschnitten wird
    phrase = []
    for w in words + [None]:
        if phrase and (w is None or w["start"] - phrase[-1]["end"] > 0.8 or w["end"] - phrase[0]["start"] > 8):
            ps, pe = max(EDGE_SKIP, phrase[0]["start"] - 0.15), min(dur - EDGE_SKIP, phrase[-1]["end"] + 0.3)
            if len(phrase) >= 3 and pe - ps >= 1.2:
                windows.append(window(ps, pe, speech=True))
            phrase = []
        if w is not None:
            phrase.append(w)
    return {"index": ci, "src": str(src), "info": info, "words": words, "windows": windows}


def score_windows(clips):
    allw = [w for c in clips for w in c["windows"]]
    if not allw:
        return []
    mot = _norm([w["motion"] for w in allw])
    # Zu viel Bewegung = Wackeln -> ab dem 85. Perzentil wieder abwerten
    mot = np.where(mot > 0.85, 0.85 - (mot - 0.85) * 2, mot)
    sh = _norm(np.log1p([w["sharp"] for w in allw]))
    ld = _norm([w["loud"] for w in allw])
    for w, m, s, l in zip(allw, mot, sh, ld):
        speech = 1.0 if len(w["text"].split()) >= 3 else 0.0
        w["score"] = round(float(0.25 * s + 0.25 * m + 0.2 * l + 0.3 * speech), 3)
    return allw


def pick_candidates(clips, work: Path):
    """Beste Ausschnitte auswählen (verteilt über alle Clips) und Vorschaubilder speichern."""
    allw = sorted(score_windows(clips), key=lambda w: w["score"], reverse=True)
    n_clips = max(1, len({w["clip"] for w in allw}))
    cap = max(MAX_PER_CLIP, MAX_CANDIDATES // n_clips + 2)
    per_clip, chosen = {}, []
    # bis zu 15 Plätze für ganze Sätze reservieren, damit Gesprochenes sicher dabei ist
    chosen = [w for w in allw if w.get("speech")][:15]
    for w in allw:
        if w.get("speech"):
            continue
        if len(chosen) >= MAX_CANDIDATES:
            break
        if per_clip.get(w["clip"], 0) >= cap:
            continue
        per_clip[w["clip"]] = per_clip.get(w["clip"], 0) + 1
        chosen.append(w)
        if len(chosen) >= MAX_CANDIDATES:
            break
    chosen.sort(key=lambda w: (w["clip"], w["start"]))
    thumbs = work / "thumbs"
    thumbs.mkdir(exist_ok=True)
    for i, w in enumerate(chosen):
        w["id"] = f"S{i + 1}"
        w["thumb"] = str(save_strip(w["src"], w["start"], w["end"], thumbs / f"{w['id']}.jpg"))
    return chosen


def analyze_folder(paths, work: Path):
    work.mkdir(parents=True, exist_ok=True)
    clips = []
    for i, p in enumerate(paths):
        try:
            log.info("Analysiere %s", p.name)
            clips.append(analyze_clip(i + 1, p, work))
        except Exception as e:  # noqa: BLE001
            log.warning("Clip %s übersprungen: %s", p.name, e)
    candidates = pick_candidates(clips, work)
    data = {"clips": clips, "candidates": candidates}
    (work / "analysis.json").write_text(json.dumps(data, ensure_ascii=False))
    return data


# ---------------------------------------------------------------- Untertitel (ASS)

def _ass_time(t):
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _ass_text(s):
    return s.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ").strip()


def build_ass(segments, clips, hook, cta, total, out: Path, has_logo: bool, story=None):
    accent = config.ACCENT_COLOR.upper()
    accent_bgr = f"&H00{accent[4:6]}{accent[2:4]}{accent[0:2]}" if len(accent) == 6 else "&H00FFFFFF"
    font = config.FONT_NAME
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,{font},62,&H00FFFFFF,&H00FFFFFF,&H00000000,&H78000000,-1,0,0,0,100,100,0,0,1,2.5,3,2,110,110,640,1
Style: Story,{font},62,&H00FFFFFF,&H00FFFFFF,&H00000000,&H78000000,-1,0,0,0,100,100,0,0,1,2.5,3,2,110,110,640,1
Style: Hook,{font},84,{accent_bgr},&H00FFFFFF,&H30000000,&H00000000,-1,0,0,0,100,100,2,0,3,20,0,8,100,100,330,1
Style: Cta,{font},64,&H00FFFFFF,&H00FFFFFF,&H00000000,&H78000000,-1,0,0,0,100,100,0,0,3,22,0,5,110,110,0,1
Style: Mark,{font},40,&H50FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,1,0,1,2,0,9,60,60,90,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    words_by_clip = {c["index"]: c["words"] for c in clips}
    # Untertitel: Wörter aus jedem Segment auf die Reel-Zeitachse legen, in 3er-Gruppen
    offset = 0.0
    hook_end = min(3.2, total)
    cta_start = max(hook_end, total - 3.0) if cta else total
    story = [t for t in (story or []) if t and t.strip()]
    speech_ranges = []
    for seg in segments:
        ws = [w for w in words_by_clip.get(seg["clip"], [])
              if seg["start"] <= (w["start"] + w["end"]) / 2 <= seg["end"]]
        if len(ws) >= 2:
            speech_ranges.append((offset + max(0.0, ws[0]["start"] - seg["start"]) - 0.2,
                                  offset + min(seg["end"], ws[-1]["end"]) - seg["start"] + 0.3))
        group = []
        for w in ws + [None]:
            flush = w is None or len(group) >= 3 or (group and w["start"] - group[-1]["end"] > 0.6)
            if flush and group:
                gs = offset + group[0]["start"] - seg["start"]
                ge = offset + min(group[-1]["end"], seg["end"]) - seg["start"]
                ge = max(ge, gs + 0.4)
                if gs < cta_start:
                    text = _ass_text(" ".join(g["word"] for g in group))
                    ev.append(f"Dialogue: 0,{_ass_time(gs)},{_ass_time(min(ge, cta_start))},Sub,,0,0,0,,{text}")
                group = []
            if w is not None:
                group.append(w)
        offset += seg["end"] - seg["start"]

    if story:
        # Erzähl-Texte nur dort, wo gerade niemand redet (sonst laufen die echten Untertitel)
        free, cur = [], 0.0
        for rs, re_ in sorted(speech_ranges):
            if rs - cur >= 1.0:
                free.append((cur, min(rs, cta_start)))
            cur = max(cur, re_)
        if cta_start - cur >= 1.0:
            free.append((cur, cta_start))
        free = [(x, y) for x, y in free if y - x >= 1.0]
        total_free = sum(y - x for x, y in free)
        story = story[:max(0, int(total_free // 1.6))]
        if story:
            per = total_free / len(story)
            lines = iter(story)
            for x, y in free:
                t = x
                while y - t >= 1.0:
                    line = next(lines, None)
                    if line is None:
                        break
                    e = min(y, t + per)
                    ev.append(f"Dialogue: 0,{_ass_time(t)},{_ass_time(e)},Story,,0,0,0,,"
                              f"{{\\fad(80,80)}}{_ass_text(line)}")
                    t = e
    if hook:
        # "Stempel"-Look: leicht schräg, ploppt rein
        ev.append(f"Dialogue: 1,{_ass_time(0)},{_ass_time(hook_end)},Hook,,0,0,0,,"
                  f"{{\\frz4\\fscx130\\fscy130\\t(0,180,\\fscx96\\fscy96)\\t(180,260,\\fscx100\\fscy100)"
                  f"\\fad(0,200)}}{_ass_text(hook).upper()}")
    if cta:
        ev.append(f"Dialogue: 1,{_ass_time(cta_start)},{_ass_time(total)},Cta,,0,0,0,,"
                  f"{{\\fscx85\\fscy85\\t(0,180,\\fscx100\\fscy100)\\fad(150,0)}}{_ass_text(cta)}")
    if not has_logo and config.WATERMARK_TEXT:
        ev.append(f"Dialogue: 0,{_ass_time(0)},{_ass_time(total)},Mark,,0,0,0,,{_ass_text(config.WATERMARK_TEXT)}")
    out.write_text(header + "\n".join(ev) + "\n", encoding="utf-8")
    return out


# ---------------------------------------------------------------- Schnitt

def cut_segment(seg, dst: Path):
    """Ein Segment auf 1080x1920 / 30 fps bringen (Bild füllend zugeschnitten), Ton vereinheitlichen."""
    info = probe(seg["src"])
    dur = seg["end"] - seg["start"]
    vf = (f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
          f"fps={FPS},setsar=1,format=yuv420p")
    cmd = ["ffmpeg", "-y", "-v", "error", "-ss", f"{seg['start']:.3f}", "-t", f"{dur:.3f}",
           "-i", seg["src"]]
    if not info["has_audio"]:
        cmd += ["-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
    cmd += ["-map", "0:v:0", "-map", "0:a:0" if info["has_audio"] else "1:a:0",
            "-vf", vf, "-af", "aresample=48000,aformat=channel_layouts=stereo",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
            "-c:a", "aac", "-b:a", "192k", "-shortest", str(dst)]
    run(cmd)
    return dst


def render_reel(segments, clips, hook, cta, out_path: Path, work: Path, story=None):
    tmp = work / f"tmp_{out_path.stem}"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    parts = [cut_segment(s, tmp / f"p{i:02d}.mp4") for i, s in enumerate(segments)]
    lst = tmp / "list.txt"
    lst.write_text("".join(f"file '{p.name}'\n" for p in parts))
    joined = tmp / "joined.mp4"
    run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst.name,
         "-c", "copy", joined.name], cwd=tmp)
    total = probe(joined)["duration"]

    logo = Path(config.LOGO_FILE)
    has_logo = logo.exists()
    build_ass(segments, clips, hook, cta, total, tmp / "subs.ass", has_logo, story)
    fontsdir = Path(config.FONT_DIR)
    ass = "ass=subs.ass" + (f":fontsdir='{fontsdir}'" if fontsdir.exists() else "")
    fade = f"fade=t=in:st=0:d=0.25,fade=t=out:st={max(0, total - 0.4):.2f}:d=0.4"
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", joined.name]
    if has_logo:
        cmd += ["-i", str(logo)]
        fc = (f"[1:v]scale=300:-1,format=rgba,colorchannelmixer=aa=0.92[lg];"
              f"[0:v][lg]overlay=W-w-50:70[v1];[v1]{ass},{fade}[v]")
    else:
        fc = f"[0:v]{ass},{fade}[v]"
    cmd += ["-filter_complex", fc, "-map", "[v]", "-map", "0:a",
            "-af", f"loudnorm=I=-14:TP=-1.5:LRA=11,afade=t=out:st={max(0, total - 0.4):.2f}:d=0.4",
            "-c:v", "libx264", "-preset", "medium", "-crf", "21", "-maxrate", "4500k", "-bufsize", "9000k",
            "-profile:v", "high", "-pix_fmt", "yuv420p", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-movflags", "+faststart",
            str(out_path.resolve())]
    run(cmd, cwd=tmp)
    shutil.rmtree(tmp, ignore_errors=True)
    return out_path


def _overlap(a, b):
    """True, wenn zwei Ausschnitte aus demselben Clip sich zu mehr als 40 % überschneiden."""
    if a["clip"] != b["clip"]:
        return False
    inter = min(a["end"], b["end"]) - max(a["start"], b["start"])
    return inter > 0.4 * min(a["end"] - a["start"], b["end"] - b["start"])


def segments_from_plan(plan, candidates, length=None):
    """Plan (Liste von Kandidaten-IDs) in echte Zeitbereiche übersetzen und auf 15–30 s bringen."""
    lo, hi = length or (config.REEL_MIN_SEC, config.REEL_MAX_SEC)
    by_id = {c["id"]: c for c in candidates}
    segs = []
    for sid in plan.get("segment_ids", []):
        c = by_id.get(sid)
        if c and not any(s["id"] == sid or _overlap(s, c) for s in segs):
            segs.append(dict(c))
    # zu kurz -> beste unbenutzte Ausschnitte ergänzen
    total = sum(s["end"] - s["start"] for s in segs)
    if total < lo:
        for c in sorted(candidates, key=lambda c: c.get("score", 0), reverse=True):
            if total >= lo:
                break
            if any(s["id"] == c["id"] or _overlap(s, c) for s in segs):
                continue
            segs.append(dict(c))
            total += c["end"] - c["start"]
    # zu lang -> hinten kürzen
    out, acc = [], 0.0
    for s in segs:
        d = s["end"] - s["start"]
        if acc + d > hi:
            rest = hi - acc
            if rest >= 1.0:
                s["end"] = round(s["start"] + rest, 2)
                out.append(s)
            break
        out.append(s)
        acc += d
    return out


def duration_of(segs):
    return sum(s["end"] - s["start"] for s in segs)


def shrink_if_needed(path: Path, limit=19_000_000):
    """Telegram-Bots dürfen Dateien nur bis 20 MB wieder herunterladen -> notfalls kleiner rechnen."""
    if path.stat().st_size <= limit:
        return path
    dur = probe(path)["duration"] or 30
    kbps = int(limit * 8 / dur / 1000 * 0.9) - 160
    tmp = path.with_suffix(".small.mp4")
    run(["ffmpeg", "-y", "-v", "error", "-i", str(path), "-c:v", "libx264", "-preset", "medium",
         "-b:v", f"{kbps}k", "-maxrate", f"{kbps}k", "-bufsize", f"{kbps * 2}k", "-pix_fmt", "yuv420p",
         "-c:a", "copy", "-movflags", "+faststart", str(tmp)])
    tmp.replace(path)
    return path

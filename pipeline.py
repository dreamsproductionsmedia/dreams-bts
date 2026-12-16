"""Ablauf für einen Ordner: herunterladen -> analysieren -> Claude-Plan -> Reels schneiden."""
import json
import logging
import shutil
import time
from pathlib import Path

import captions
import config
import db
import editor
import watcher

log = logging.getLogger(__name__)


def work_dir(folder_id) -> Path:
    return config.WORK_DIR / folder_id


def download_folder(folder_id, progress=lambda m: None):
    files = watcher.list_videos(folder_id)
    if not files:
        raise RuntimeError("Keine Videos im Ordner gefunden.")
    need = sum(int(f.get("size", 0)) for f in files) * 1.3 + 2e9
    config.WORK_DIR.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(config.WORK_DIR).free
    if free < need:
        raise RuntimeError(f"Zu wenig Speicher auf dem Server: frei {free / 1e9:.1f} GB, "
                           f"gebraucht ca. {need / 1e9:.1f} GB.")
    raw = work_dir(folder_id) / "raw"
    paths = []
    for i, f in enumerate(files, 1):
        progress(f"⬇️ Lade Clip {i}/{len(files)}: {f['name']}")
        paths.append(watcher.download(f, raw))
    return paths


def analyze(folder_id, paths, progress=lambda m: None):
    progress(f"🔍 Analysiere {len(paths)} Clips (Szenen, Bewegung, Ton, Sprache) …")
    return editor.analyze_folder(paths, work_dir(folder_id))


def load_analysis(folder_id):
    p = work_dir(folder_id) / "analysis.json"
    return json.loads(p.read_text()) if p.exists() else None


def build_reels(folder_id, folder_name, analysis, n, note="", progress=lambda m: None, wish="", length=None):
    """Erstellt n Reels und speichert sie in der DB. Gibt Liste der Reel-IDs zurück."""
    cands = analysis["candidates"]
    if not cands:
        raise RuntimeError("Keine brauchbaren Ausschnitte gefunden (Clips zu kurz/zu dunkel?).")
    progress("🧠 Claude wählt die besten Shots und schreibt die Caption …")
    plans = captions.plan_reels(folder_name, cands, n, note, wish, length)
    out_dir = work_dir(folder_id) / "reels"
    out_dir.mkdir(parents=True, exist_ok=True)
    ids = []
    for i, plan in enumerate(plans, 1):
        segs = editor.segments_from_plan(plan, cands, length)
        if not segs:
            continue
        progress(f"✂️ Schneide Reel {i}/{len(plans)} ({editor.duration_of(segs):.0f} s) …")
        out = out_dir / f"reel_{int(time.time())}_{i}.mp4"
        editor.render_reel(segs, analysis["clips"], plan.get("hook", ""), plan.get("cta", ""),
                           out, work_dir(folder_id), plan.get("story_lines") or [])
        plan["segment_ids"] = [s["id"] for s in segs]
        ids.append(db.add_reel(folder_id, i, out, plan, captions.full_caption(plan)))
    return ids


def cleanup_if_done(folder_id):
    """Rohvideos löschen, sobald alle Reels des Ordners entschieden sind."""
    if db.open_reels(folder_id):
        return False
    shutil.rmtree(work_dir(folder_id), ignore_errors=True)
    db.set_folder_status(folder_id, "done")
    log.info("Arbeitsordner %s gelöscht.", folder_id)
    return True


def cleanup_old(days=7):
    if not config.WORK_DIR.exists():
        return
    for d in config.WORK_DIR.iterdir():
        if d.is_dir() and time.time() - d.stat().st_mtime > days * 86400 and not db.open_reels(d.name):
            shutil.rmtree(d, ignore_errors=True)
            log.info("Alter Arbeitsordner %s gelöscht.", d.name)

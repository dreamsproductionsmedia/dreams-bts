"""Test ohne Telegram/Drive: python3 test_local.py /pfad/zum/ordner/mit/clips [Kundenname]
Fertige Reels landen in work/LOCALTEST/reels/."""
import logging
import sys
from pathlib import Path

import config
import db
import pipeline

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
folder = Path(sys.argv[1])
name = sys.argv[2] if len(sys.argv) > 2 else folder.name
paths = sorted(p for p in folder.iterdir() if p.suffix.lower() in config.VIDEO_EXTS)
db.init()
analysis = pipeline.analyze("LOCALTEST", paths, print)
for rid in pipeline.build_reels("LOCALTEST", name, analysis, config.REELS_PER_FOLDER, "", print):
    r = db.get_reel(rid)
    print(f"\n=== {r['path']} ===\n{r['caption']}")

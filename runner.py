"""Einmal-Durchlauf für GitHub Actions (statt Dauerbetrieb auf einem Server).

Ablauf pro Durchlauf:
  python runner.py light   -> Telegram-Nachrichten/Buttons abarbeiten, Drive prüfen, freigegebene Reels posten.
                              Schreibt needs_heavy=true/false nach $GITHUB_OUTPUT.
  python runner.py heavy   -> Ordner herunterladen, analysieren, Reels schneiden, zur Freigabe schicken.
Der Zustand (state.db) wird zwischen den Läufen verschlüsselt im Repository gespeichert (siehe Workflow).
"""
import json
import logging
import re
import os
import sys
import tempfile
import time
from pathlib import Path

import requests

import config
import db

logging.basicConfig(format="%(levelname)s %(name)s: %(message)s", level=logging.WARNING)
log = logging.getLogger("runner")
CHAT = config.TELEGRAM_CHAT_ID
API = f"https://api.telegram.org/bot{config.TELEGRAM_TOKEN}"
DELAY_HINT = "Ich melde mich in ein paar Minuten."


# ------------------------------------------------------------------ Telegram (HTTP)

def tg(method, files=None, http_timeout=60, **params):
    for k, v in list(params.items()):
        if isinstance(v, (dict, list)):
            params[k] = json.dumps(v, ensure_ascii=False)
    for attempt in range(4):
        try:
            if files:
                for f in files.values():
                    if hasattr(f, "seek"):
                        f.seek(0)
            r = requests.post(f"{API}/{method}", data=params, files=files, timeout=http_timeout)
            break
        except requests.exceptions.ConnectionError:
            # Telegram bricht ab und zu die Verbindung ab – kurz warten, nochmal versuchen
            if attempt == 3:
                raise
            time.sleep(3 * (attempt + 1))
    data = r.json()
    if not data.get("ok"):
        log.warning("Telegram %s: %s", method, data.get("description"))
    return data.get("result")


def send(text, buttons=None):
    p = {"chat_id": CHAT, "text": text[:4000]}
    if buttons:
        p["reply_markup"] = {"inline_keyboard": buttons}
    return tg("sendMessage", **p)


def folder_buttons(fid):
    return [[{"text": "✅ Automatisch", "callback_data": f"f:yes:{fid}"},
             {"text": "✍️ Mit Wunsch", "callback_data": f"f:wish:{fid}"}],
            [{"text": "❌ Nein", "callback_data": f"f:no:{fid}"}]]


WISH_HELP = ("Schreib mir jetzt in einer Nachricht, was für ein Video das ist und wie du es willst. "
             "Du kannst auch Länge und Anzahl angeben.\n\nBeispiel:\n"
             "„Boxkampf von Rustam. Fokus auf Einlaufen und Jubel, Hook mit seinem Namen, 20 Sekunden, 1 Reel“")


def parse_wish(text):
    """Sekunden und Anzahl Reels aus dem Wunschtext lesen (z. B. „20 Sekunden“, „2 Reels“, „1 Minute“)."""
    t = text.lower()
    secs = None
    m = re.search(r"(\d{1,3})\s*(?:s\b|sek|sec|sekunde)", t)
    if m:
        secs = int(m.group(1))
    else:
        m = re.search(r"(\d|eine?)\s*min", t)
        if m:
            secs = 60 * (1 if m.group(1).startswith("ein") else int(m.group(1)))
    if secs:
        secs = max(6, min(90, secs))
    count = None
    m = re.search(r"(\d|ein|eine|zwei|drei)\s*(?:reels?|videos?|versionen?)\b", t)
    if m:
        w = m.group(1)
        count = {"ein": 1, "eine": 1, "zwei": 2, "drei": 3}.get(w) or int(w)
        count = max(1, min(3, count))
    return secs, count


def wish_length(secs):
    return (max(5.0, secs - 1.5), secs + 1.0) if secs else None


def set_await(kind, ident):
    db.kv_set("edit_caption", "")
    db.kv_set("await", f"{kind}:{ident}" if kind else "")


def reel_buttons(rid):
    return [[{"text": "✅ Posten", "callback_data": f"r:post:{rid}"},
             {"text": "❌ Verwerfen", "callback_data": f"r:drop:{rid}"}],
            [{"text": "🔁 Neu schneiden", "callback_data": f"r:redo:{rid}"},
             {"text": "✏️ Caption ändern", "callback_data": f"r:cap:{rid}"}]]


def send_reel_preview(rid, prefix=""):
    r = db.get_reel(rid)
    plan = json.loads(r["plan"])
    if r["tg_file_id"]:
        tg("sendVideo", chat_id=CHAT, video=r["tg_file_id"],
           caption=f"{prefix}🎬 {plan.get('title', 'Reel')}"[:1000])
    else:
        with open(r["path"], "rb") as fh:
            res = tg("sendVideo", files={"video": fh}, http_timeout=600, chat_id=CHAT, supports_streaming=True,
                     width=1080, height=1920, caption=f"{prefix}🎬 {plan.get('title', 'Reel')}"[:1000])
        if res and res.get("video"):
            db.update_reel(rid, tg_file_id=res["video"]["file_id"])
    send(f"📝 Caption:\n\n{r['caption']}", reel_buttons(rid))


def download_reel(rid, dest: Path) -> Path:
    r = db.get_reel(rid)
    info = tg("getFile", file_id=r["tg_file_id"])
    if not info:
        raise RuntimeError("Video konnte nicht aus Telegram geladen werden (über 20 MB?).")
    url = f"https://api.telegram.org/file/bot{config.TELEGRAM_TOKEN}/{info['file_path']}"
    with requests.get(url, stream=True, timeout=300) as resp:
        resp.raise_for_status()
        with open(dest, "wb") as fh:
            for chunk in resp.iter_content(1 << 20):
                fh.write(chunk)
    return dest


# ------------------------------------------------------------------ Nachrichten & Buttons

def handle_updates():
    offset = int(db.kv_get("tg_offset", "0"))
    updates = tg("getUpdates", offset=offset, timeout=0,
                 allowed_updates=["message", "callback_query"]) or []
    seen = set()
    kinds = [("Klick " + u["callback_query"].get("data", "").split(":")[1]) if "callback_query" in u
             else "Nachricht" for u in updates]
    print(f"Telegram: {len(updates)} neue Ereignisse {kinds}" if updates else "Telegram: nichts Neues")
    for u in updates:
        # Mehrfach-Klicks auf denselben Button im selben Durchlauf nur einmal ausführen
        data = u.get("callback_query", {}).get("data")
        if data and data in seen:
            offset = u["update_id"] + 1
            continue
        if data:
            seen.add(data)
        offset = u["update_id"] + 1
        try:
            if "callback_query" in u:
                handle_button(u["callback_query"])
            elif "message" in u:
                handle_message(u["message"])
        except Exception as e:  # noqa: BLE001
            log.error("Update fehlgeschlagen: %s", type(e).__name__)
    if updates:
        db.kv_set("tg_offset", str(offset))


def handle_button(q):
    if q.get("from", {}).get("id") != CHAT and q.get("message", {}).get("chat", {}).get("id") != CHAT:
        return
    tg("answerCallbackQuery", callback_query_id=q["id"])
    msg = q.get("message", {})
    tg("editMessageReplyMarkup", chat_id=CHAT, message_id=msg.get("message_id"),
       reply_markup={"inline_keyboard": []})
    kind, action, ident = q["data"].split(":", 2)

    if kind == "f":
        folder = db.get_folder(ident)
        name = folder["name"] if folder else ident
        status = folder["status"] if folder else None
        if action in ("wish", "yes") and status in ("queued", "processing"):
            send(f"⏳ {name} ist schon in Arbeit – die Reels kommen gleich. "
                 f"Danach kannst du bei jedem Reel mit 🔁 Änderungen wünschen.")
            return
        if folder is None:
            db.upsert_folder(ident, name, 0)
        extra = " (zusätzlich zu den schon vorhandenen Reels)" if status in ("review", "done") else ""
        if action == "wish":
            set_await("wish", ident)
            send(f"✍️ {name}{extra}\n\n{WISH_HELP}")
        elif action == "yes":
            db.kv_set(f"wish:{ident}", "")
            db.set_folder_status(ident, "queued")
            send(f"👍 {name} kommt in die Warteschlange{extra}. {DELAY_HINT}")
        else:
            db.set_folder_status(ident, "skipped" if status not in ("review",) else status)
            send(f"👌 {name} wird übersprungen.")
        return

    rid = int(ident)
    r = db.get_reel(rid)
    if r is None or r["status"] != "review":
        st = {"posted": "schon gepostet", "discarded": "verworfen", "posting": "wird gerade gepostet",
              "redo": "wird gerade neu geschnitten"}.get(r["status"] if r else "", "nicht mehr offen")
        tip = (" Für eine neue Version: /ordner → beim Ordner auf „✍️ Mit Wunsch“."
               if r and r["status"] in ("posted", "discarded") else "")
        send(f"ℹ️ Dieses Reel ist {st}.{tip}")
        return
    if action == "post":
        db.update_reel(rid, status="posting")
        send(f"📤 Wird gepostet. {DELAY_HINT}")
    elif action == "drop":
        db.update_reel(rid, status="discarded")
        send("🗑️ Verworfen.")
        finish_folder_if_done(r["folder_id"])
    elif action in ("redo", "rwish"):
        set_await("rwish", rid)
        send("🔁 Was soll an der neuen Version anders sein? Schreib es mir in einer Nachricht.\n\n"
             "Beispiel: „Kürzer, 15 Sekunden, mehr Gerede drin, Jubel an den Anfang, Hook lustiger“\n\n"
             "Oder einfach überraschen lassen:",
             [[{"text": "🎲 Einfach neu, ohne Wunsch", "callback_data": f"r:rnow:{rid}"}]])
    elif action == "rnow":
        set_await("", "")
        db.update_reel(rid, status="redo")
        send(f"🔁 Ich schneide eine neue Version. {DELAY_HINT}")
    elif action == "cap":
        set_await("", "")
        db.kv_set("edit_caption", str(rid))
        send("✏️ Schick mir jetzt die neue Caption (inkl. Hashtags) als Nachricht.")


def handle_message(m):
    if m.get("chat", {}).get("id") != CHAT:
        return
    text = (m.get("text") or "").strip()
    if text.startswith("/"):
        cmd = text.split()[0].split("@")[0].lower()
        if cmd in ("/start", "/hilfe", "/help"):
            send("🎬 Dreams BTS Autopilot läuft (alle ~10 Min.).\n\n"
                 "/status – offene Reels anzeigen\n/ordner – vorhandene Ordner manuell bearbeiten\n"
                 "/check – Drive beim nächsten Durchlauf prüfen")
        elif cmd == "/status":
            cmd_status()
        elif cmd == "/ordner":
            cmd_ordner()
        elif cmd == "/check":
            send("🔍 Drive wird gerade geprüft …")
        return
    waiting = db.kv_get("await") or ""
    if waiting and text:
        kind, ident = waiting.split(":", 1)
        set_await("", "")
        secs, count = parse_wish(text)
        info = []
        if secs:
            info.append(f"{secs} Sek.")
        if kind == "wish":
            folder = db.get_folder(ident)
            name = folder["name"] if folder else ident
            db.kv_set(f"wish:{ident}", text)
            if count:
                info.append(f"{count} Reel(s)")
            db.set_folder_status(ident, "queued")
            send(f"👍 Verstanden{' (' + ', '.join(info) + ')' if info else ''}. "
                 f"{name} kommt mit deinem Wunsch in die Warteschlange. {DELAY_HINT}")
        else:
            r = db.get_reel(int(ident))
            if r is None or r["status"] != "review":
                send("Dieses Reel ist schon erledigt.")
                return
            db.kv_set(f"rwish:{ident}", text)
            db.update_reel(int(ident), status="redo")
            send(f"🔁 Verstanden{' (' + ', '.join(info) + ')' if info else ''}. "
                 f"Ich schneide eine neue Version nach deinem Wunsch. {DELAY_HINT}")
        return
    rid = db.kv_get("edit_caption")
    if rid and text:
        db.kv_set("edit_caption", "")
        db.update_reel(int(rid), caption=text)
        send(f"📝 Neue Caption gespeichert:\n\n{text}", reel_buttons(int(rid)))
    else:
        with db.conn() as c:
            asked = c.execute("SELECT id FROM folders WHERE status='asked'").fetchall()
        if len(asked) == 1 and text:
            # Freitext ohne Button = Wunsch für den einen offenen Ordner
            db.kv_set("await", f"wish:{asked[0]['id']}")
            return handle_message(m)
        send("Ich warte gerade auf nichts 🙂 Befehle: /status /ordner")


def cmd_status():
    with db.conn() as c:
        rows = c.execute("SELECT r.id, r.status, f.name FROM reels r LEFT JOIN folders f ON f.id=r.folder_id "
                         "WHERE r.status IN ('review','posting','redo') ORDER BY r.id").fetchall()
        queued = c.execute("SELECT name FROM folders WHERE status IN ('queued','processing')").fetchall()
    lines = [f"⏳ In Arbeit: {', '.join(q['name'] for q in queued)}"] if queued else []
    if not rows:
        send("\n".join(lines + ["Keine offenen Reels."]))
        return
    send("\n".join(lines + ["Offene Reels:"] + [f"#{r['id']} – {r['name']} ({r['status']})" for r in rows]))
    for r in rows:
        if r["status"] == "review":
            send_reel_preview(r["id"])


def cmd_ordner():
    import watcher
    folders = watcher.list_customer_folders()
    if not folders:
        send("Keine Unterordner gefunden.")
        return
    for f in folders[:20]:
        if db.get_folder(f["id"]) is None:
            db.upsert_folder(f["id"], f["name"], 0)
            db.set_folder_status(f["id"], "skipped")
        st = db.get_folder(f["id"])["status"]
        send(f"📁 {f['name']} (Status: {st})", folder_buttons(f["id"]))


# ------------------------------------------------------------------ Drive

def check_drive():
    import watcher
    try:
        folders = watcher.list_customer_folders()
    except Exception as e:  # noqa: BLE001
        log.error("Drive-Prüfung fehlgeschlagen: %s", type(e).__name__)
        if time.time() - float(db.kv_get("last_drive_error", "0")) > 6 * 3600:
            db.kv_set("last_drive_error", str(time.time()))
            send(f"⚠️ Kann Google Drive nicht lesen:\n{e}")
        return
    if db.kv_get("initialized") is None:
        db.mark_existing_as_skipped(folders)
        db.kv_set("initialized", "1")
        names = ", ".join(f["name"] for f in folders) or "keine"
        send(f"👋 Bin startklar! Ich schaue alle ~10 Minuten in deinen Ordner „{config.DRIVE_FOLDER_NAME}“.\n"
             f"Vorhandene Ordner ({names}) frage ich nicht automatisch ab – mit /ordner kannst du sie "
             f"trotzdem bearbeiten lassen.")
        return
    for f in folders:
        known = db.get_folder(f["id"])
        if known and known["status"] != "new":
            continue
        videos = watcher.list_videos(f["id"])
        row = db.upsert_folder(f["id"], f["name"], len(videos))
        stable = time.time() - row["last_change"] >= config.CHECK_INTERVAL_MIN * 60 * 0.9
        if not videos or not stable:
            continue
        size = sum(int(v.get("size", 0)) for v in videos) / 1e9
        db.set_folder_status(f["id"], "asked")
        send(f"📁 Neuer Ordner „{f['name']}“ ({len(videos)} Clips, {size:.1f} GB) – bearbeiten?",
             folder_buttons(f["id"]))


def finish_folder_if_done(fid):
    if not db.open_reels(fid):
        db.set_folder_status(fid, "done")


# ------------------------------------------------------------------ Posten (leicht)

def post_pending():
    import poster
    with db.conn() as c:
        rows = c.execute("SELECT id, folder_id, caption FROM reels WHERE status='posting'").fetchall()
    for r in rows:
        with tempfile.TemporaryDirectory() as td:
            try:
                path = download_reel(r["id"], Path(td) / "reel.mp4")
                results = poster.post_everywhere(str(path), r["caption"])
            except Exception as e:  # noqa: BLE001
                results = {"Fehler": f"❌ {e}"}
        ok = any(v.startswith("✅") for v in results.values())
        text = "\n".join(f"{k}: {v}" for k, v in results.items())
        if ok:
            db.update_reel(r["id"], status="posted", result=text)
            send(f"Ergebnis:\n{text}")
            finish_folder_if_done(r["folder_id"])
        else:
            db.update_reel(r["id"], status="review", result=text)
            send(f"Ergebnis:\n{text}\n\nDas Reel ist noch da – du kannst es nochmal versuchen.",
                 reel_buttons(r["id"]))


# ------------------------------------------------------------------ Schneiden (schwer)

def needs_heavy():
    with db.conn() as c:
        f = c.execute("SELECT COUNT(*) n FROM folders WHERE status IN ('queued','processing')").fetchone()["n"]
        r = c.execute("SELECT COUNT(*) n FROM reels WHERE status='redo'").fetchone()["n"]
    return f + r > 0


def _deliver(fid, ids, prefix_fn):
    import editor
    for i, rid in enumerate(ids, 1):
        editor.shrink_if_needed(Path(db.get_reel(rid)["path"]))
        send_reel_preview(rid, prefix_fn(i, len(ids)))
    db.set_folder_status(fid, "review")


def process_heavy(deadline):
    import pipeline
    with db.conn() as c:
        folders = c.execute("SELECT * FROM folders WHERE status IN ('queued','processing')").fetchall()
        redos = c.execute("SELECT * FROM reels WHERE status='redo'").fetchall()
    analyses = {}

    def get_analysis(fid):
        if fid not in analyses:
            paths = pipeline.download_folder(fid)
            analyses[fid] = pipeline.analyze(fid, paths)
        return analyses[fid]

    for f in folders:
        if time.time() > deadline:
            break
        db.set_folder_status(f["id"], "processing")
        try:
            send(f"✂️ {f['name']}: lade Clips und schneide … (dauert ca. 5–20 Min.)")
            wish = db.kv_get(f"wish:{f['id']}") or ""
            secs, count = parse_wish(wish) if wish else (None, None)
            ids = pipeline.build_reels(f["id"], f["name"], get_analysis(f["id"]), count or config.REELS_PER_FOLDER,
                                       wish=wish, length=wish_length(secs))
            send(f"✅ {f['name']}: {len(ids)} Reel(s) fertig – bitte prüfen:")
            _deliver(f["id"], ids, lambda i, n: f"{i}/{n} ")
        except Exception as e:  # noqa: BLE001
            log.error("Ordner fehlgeschlagen: %s", type(e).__name__)
            db.set_folder_status(f["id"], "error")
            send(f"❌ {f['name']}: Fehler beim Bearbeiten:\n{str(e)[:3000]}",
                 [[{"text": "🔁 Nochmal versuchen", "callback_data": f"f:yes:{f['id']}"}]])

    for r in redos:
        if time.time() > deadline:
            break
        folder = db.get_folder(r["folder_id"])
        name = folder["name"] if folder else r["folder_id"]
        old = json.loads(r["plan"])
        note = ("Mach eine deutlich andere Version als vorher: andere Ausschnitte (vorher genutzt: "
                + ", ".join(old.get("segment_ids", [])) + f"), anderer Hook als „{old.get('hook', '')}“.")
        fwish = db.kv_get(f"wish:{r['folder_id']}") or ""
        rwish = db.kv_get(f"rwish:{r['id']}") or ""
        wish = "\n".join(w for w in (fwish, ("Änderungswunsch für diese neue Version: " + rwish) if rwish else "") if w)
        secs, _ = parse_wish(rwish) if rwish else (None, None)
        if not secs and fwish:
            secs, _ = parse_wish(fwish)
        try:
            ids = pipeline.build_reels(r["folder_id"], name, get_analysis(r["folder_id"]), 1, note,
                                       wish=wish, length=wish_length(secs))
            db.update_reel(r["id"], status="discarded")
            _deliver(r["folder_id"], ids, lambda i, n: "Neue Version: ")
        except Exception as e:  # noqa: BLE001
            log.error("Neu schneiden fehlgeschlagen: %s", type(e).__name__)
            db.update_reel(r["id"], status="review")
            send(f"❌ Neu schneiden fehlgeschlagen:\n{str(e)[:3000]}", reel_buttons(r["id"]))


# ------------------------------------------------------------------ Start

def write_output(key, value):
    out = os.getenv("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as fh:
            fh.write(f"{key}={value}\n")
    print(f"{key}={value}")


def main():
    phase = sys.argv[1] if len(sys.argv) > 1 else "light"
    missing = [k for k in ("TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID") if not getattr(config, k)]
    if missing:
        raise SystemExit(f"Fehlt: {', '.join(missing)}")
    db.init()
    if phase == "light":
        handle_updates()
        check_drive()
        post_pending()
        # Lebenszeichen, damit GitHub den Zeitplan nicht nach 60 Tagen pausiert
        if time.time() - float(db.kv_get("heartbeat", "0")) > 7 * 86400:
            db.kv_set("heartbeat", str(time.time()))
        write_output("needs_heavy", "true" if needs_heavy() else "false")
    else:
        process_heavy(deadline=time.time() + 90 * 60)
        handle_updates()


if __name__ == "__main__":
    main()

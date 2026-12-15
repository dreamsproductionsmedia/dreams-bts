"""Telegram-Bot: Hauptprogramm. Überwacht Drive, fragt nach, schickt Reels zur Freigabe und postet."""
import asyncio
import json
import logging
import time

from telegram import InlineKeyboardButton as Btn
from telegram import InlineKeyboardMarkup as Kb
from telegram import Update
from telegram.ext import (Application, ApplicationBuilder, CallbackQueryHandler, CommandHandler,
                          ContextTypes, MessageHandler, filters)

import config
import db
import pipeline
import poster
import watcher

logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("bot")

WORK_LOCK = asyncio.Lock()   # immer nur ein Ordner gleichzeitig (kleiner Server)
CHAT = config.TELEGRAM_CHAT_ID


def only_owner(fn):
    async def wrapper(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if update.effective_chat is None or update.effective_chat.id != CHAT:
            return
        return await fn(update, ctx)
    return wrapper


def folder_buttons(fid):
    return Kb([[Btn("✅ Bearbeiten", callback_data=f"f:yes:{fid}"),
                Btn("❌ Nein", callback_data=f"f:no:{fid}")]])


def reel_buttons(rid):
    return Kb([[Btn("✅ Posten", callback_data=f"r:post:{rid}"),
                Btn("❌ Verwerfen", callback_data=f"r:drop:{rid}")],
               [Btn("🔁 Neu schneiden", callback_data=f"r:redo:{rid}"),
                Btn("✏️ Caption ändern", callback_data=f"r:cap:{rid}")]])


# ------------------------------------------------------------------ Drive prüfen

async def check_drive(ctx: ContextTypes.DEFAULT_TYPE):
    try:
        folders = await asyncio.to_thread(watcher.list_customer_folders)
    except Exception as e:  # noqa: BLE001
        log.error("Drive-Prüfung fehlgeschlagen: %s", e)
        if time.time() - float(db.kv_get("last_drive_error", "0")) > 6 * 3600:
            db.kv_set("last_drive_error", str(time.time()))
            await ctx.bot.send_message(CHAT, f"⚠️ Kann Google Drive nicht lesen:\n{e}")
        return

    if db.kv_get("initialized") is None:
        db.mark_existing_as_skipped(folders)
        db.kv_set("initialized", "1")
        names = ", ".join(f["name"] for f in folders) or "keine"
        await ctx.bot.send_message(
            CHAT, f"👋 Bin startklar! Ich beobachte jetzt deinen Ordner „{config.DRIVE_FOLDER_NAME}“.\n"
                  f"Vorhandene Ordner ({names}) frage ich nicht automatisch ab – "
                  f"mit /ordner kannst du jeden davon trotzdem bearbeiten lassen.")
        return

    for f in folders:
        known = db.get_folder(f["id"])
        if known and known["status"] != "new":
            continue
        videos = await asyncio.to_thread(watcher.list_videos, f["id"])
        row = db.upsert_folder(f["id"], f["name"], len(videos))
        # Erst fragen, wenn seit der letzten Prüfung nichts mehr dazugekommen ist (Upload fertig)
        stable = time.time() - row["last_change"] >= config.CHECK_INTERVAL_MIN * 60 * 0.9
        if len(videos) == 0 or not stable:
            continue
        size = sum(int(v.get("size", 0)) for v in videos) / 1e9
        db.set_folder_status(f["id"], "asked")
        await ctx.bot.send_message(
            CHAT, f"📁 Neuer Ordner „{f['name']}“ ({len(videos)} Clips, {size:.1f} GB) – bearbeiten?",
            reply_markup=folder_buttons(f["id"]))


async def maintenance(ctx: ContextTypes.DEFAULT_TYPE):
    await asyncio.to_thread(poster.ig_refresh_token)
    await asyncio.to_thread(pipeline.cleanup_old)


# ------------------------------------------------------------------ Verarbeitung

async def send_reel(bot, rid, title_prefix=""):
    r = db.get_reel(rid)
    plan = json.loads(r["plan"])
    with open(r["path"], "rb") as fh:
        await bot.send_video(CHAT, fh, supports_streaming=True, width=1080, height=1920,
                             caption=f"{title_prefix}🎬 {plan.get('title', 'Reel')}"[:1000])
    await bot.send_message(CHAT, f"📝 Caption:\n\n{r['caption']}", reply_markup=reel_buttons(rid))


async def process_folder(app: Application, fid, name):
    bot = app.bot
    loop = asyncio.get_running_loop()
    status = await bot.send_message(CHAT, f"⏳ {name}: in der Warteschlange …")

    def progress(msg):
        asyncio.run_coroutine_threadsafe(
            status.edit_text(f"{name}: {msg}"), loop)

    async with WORK_LOCK:
        try:
            db.set_folder_status(fid, "accepted")
            paths = await asyncio.to_thread(pipeline.download_folder, fid, progress)
            analysis = await asyncio.to_thread(pipeline.analyze, fid, paths, progress)
            ids = await asyncio.to_thread(pipeline.build_reels, fid, name, analysis,
                                          config.REELS_PER_FOLDER, "", progress)
            await status.edit_text(f"✅ {name}: {len(ids)} Reel(s) fertig – bitte prüfen:")
            for i, rid in enumerate(ids, 1):
                await send_reel(bot, rid, f"{i}/{len(ids)} ")
        except Exception as e:  # noqa: BLE001
            log.exception("Fehler bei %s", name)
            db.set_folder_status(fid, "error")
            await bot.send_message(CHAT, f"❌ {name}: Fehler beim Bearbeiten:\n{str(e)[:3000]}",
                                   reply_markup=Kb([[Btn("🔁 Nochmal versuchen", callback_data=f"f:yes:{fid}")]]))


async def redo_reel(app: Application, rid):
    r = db.get_reel(rid)
    fid = r["folder_id"]
    folder = db.get_folder(fid)
    name = folder["name"] if folder else fid
    old = json.loads(r["plan"])
    note = ("Mach eine deutlich andere Version als vorher: andere Ausschnitte (vorher genutzt: "
            + ", ".join(old.get("segment_ids", [])) + f"), anderer Hook als „{old.get('hook', '')}“.")
    async with WORK_LOCK:
        try:
            analysis = pipeline.load_analysis(fid)
            if analysis is None:   # Rohdaten schon gelöscht -> neu laden
                paths = await asyncio.to_thread(pipeline.download_folder, fid)
                analysis = await asyncio.to_thread(pipeline.analyze, fid, paths)
            ids = await asyncio.to_thread(pipeline.build_reels, fid, name, analysis, 1, note)
            db.update_reel(rid, status="discarded")
            for nid in ids:
                await send_reel(app.bot, nid, "Neue Version: ")
        except Exception as e:  # noqa: BLE001
            log.exception("Neu schneiden fehlgeschlagen")
            await app.bot.send_message(CHAT, f"❌ Neu schneiden fehlgeschlagen:\n{str(e)[:3000]}",
                                       reply_markup=reel_buttons(rid))


async def publish_reel(app: Application, rid):
    r = db.get_reel(rid)
    msg = await app.bot.send_message(CHAT, "📤 Poste auf Instagram + TikTok … (kann ein paar Minuten dauern)")
    results = await asyncio.to_thread(poster.post_everywhere, r["path"], r["caption"])
    ok = any(v.startswith("✅") for v in results.values())
    db.update_reel(rid, status="posted" if ok else "error", result=str(results))
    text = "\n".join(f"{k}: {v}" for k, v in results.items())
    if ok:
        await msg.edit_text(f"Ergebnis:\n{text}")
        pipeline.cleanup_if_done(r["folder_id"])
    else:
        await msg.edit_text(f"Ergebnis:\n{text}\n\nDas Reel ist noch da – du kannst es nochmal versuchen.",
                            reply_markup=reel_buttons(rid))
        db.update_reel(rid, status="review")


# ------------------------------------------------------------------ Buttons

@only_owner
async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    kind, action, ident = q.data.split(":", 2)
    app = ctx.application

    if kind == "f":
        folder = db.get_folder(ident)
        name = folder["name"] if folder else ident
        if action == "yes":
            await q.edit_message_reply_markup(None)
            app.create_task(process_folder(app, ident, name))
        else:
            db.set_folder_status(ident, "skipped")
            await q.edit_message_text(f"👌 {name} wird übersprungen.")
        return

    rid = int(ident)
    r = db.get_reel(rid)
    if r is None or r["status"] != "review":
        await q.edit_message_reply_markup(None)
        return
    if action == "post":
        await q.edit_message_reply_markup(None)
        app.create_task(publish_reel(app, rid))
    elif action == "drop":
        db.update_reel(rid, status="discarded")
        await q.edit_message_text(f"🗑️ Verworfen.\n\n{r['caption']}")
        pipeline.cleanup_if_done(r["folder_id"])
    elif action == "redo":
        await q.edit_message_text(f"🔁 Schneide eine neue Version …\n\n{r['caption']}")
        app.create_task(redo_reel(app, rid))
    elif action == "cap":
        ctx.bot_data["edit_caption"] = rid
        await q.message.reply_text("✏️ Schick mir jetzt die neue Caption (inkl. Hashtags) als Nachricht.")


@only_owner
async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    rid = ctx.bot_data.pop("edit_caption", None)
    if rid is None:
        await update.message.reply_text("Ich warte gerade auf nichts 🙂 Befehle: /status /check /ordner")
        return
    db.update_reel(rid, caption=update.message.text)
    await update.message.reply_text(f"📝 Neue Caption gespeichert:\n\n{update.message.text}",
                                    reply_markup=reel_buttons(rid))


# ------------------------------------------------------------------ Befehle

@only_owner
async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🎬 Dreams BTS Autopilot läuft.\n\n"
        "/check – Drive jetzt prüfen\n"
        "/ordner – vorhandene Ordner manuell bearbeiten\n"
        "/status – offene Reels anzeigen\n"
        "/tiktok_login – TikTok verbinden")


@only_owner
async def cmd_check(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🔍 Prüfe Drive …")
    await check_drive(ctx)


@only_owner
async def cmd_ordner(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    folders = await asyncio.to_thread(watcher.list_customer_folders)
    if not folders:
        await update.message.reply_text("Keine Unterordner gefunden.")
        return
    for f in folders[:20]:
        if db.get_folder(f["id"]) is None:
            db.upsert_folder(f["id"], f["name"], 0)
            db.set_folder_status(f["id"], "skipped")
        st = db.get_folder(f["id"])["status"]
        await update.message.reply_text(f"📁 {f['name']} (Status: {st})", reply_markup=folder_buttons(f["id"]))


@only_owner
async def cmd_status(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    with db.conn() as c:
        rows = c.execute("SELECT r.id, f.name, r.status FROM reels r LEFT JOIN folders f ON f.id=r.folder_id "
                         "WHERE r.status='review' ORDER BY r.id").fetchall()
    busy = "⏳ Arbeite gerade an einem Ordner." if WORK_LOCK.locked() else "💤 Gerade nichts zu tun."
    if not rows:
        await update.message.reply_text(f"{busy}\nKeine offenen Reels.")
        return
    await update.message.reply_text(busy + "\nOffene Reels:\n" + "\n".join(f"#{r['id']} – {r['name']}" for r in rows))
    for r in rows:
        await send_reel(ctx.bot, r["id"])


@only_owner
async def cmd_tiktok_login(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not (config.TIKTOK_CLIENT_KEY and config.TIKTOK_REDIRECT_URI):
        await update.message.reply_text("TIKTOK_CLIENT_KEY / TIKTOK_REDIRECT_URI fehlen in config.env.")
        return
    await update.message.reply_text(
        "1. Öffne diesen Link und melde dich mit dem TikTok-Konto an:\n"
        f"{poster.tiktok_auth_url()}\n\n"
        "2. Danach landest du auf deiner Weiterleitungs-Seite. Kopier die KOMPLETTE Adresse aus der "
        "Adresszeile und schick sie mir so:\n/tiktok_code <Adresse>")


@only_owner
async def cmd_tiktok_code(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    from urllib.parse import parse_qs, unquote, urlparse
    arg = " ".join(ctx.args).strip()
    code = parse_qs(urlparse(arg).query).get("code", [arg])[0]
    try:
        await asyncio.to_thread(poster.tiktok_exchange_code, unquote(code))
        await update.message.reply_text("✅ TikTok ist verbunden!")
    except Exception as e:  # noqa: BLE001
        await update.message.reply_text(f"❌ TikTok-Login fehlgeschlagen: {e}")


def main():
    missing = [k for k in ("TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID") if not getattr(config, k)]
    if missing:
        raise SystemExit(f"Fehlt in config.env: {', '.join(missing)}")
    db.init()
    app = (ApplicationBuilder().token(config.TELEGRAM_TOKEN)
           .read_timeout(60).write_timeout(300).media_write_timeout(300).build())
    app.add_handler(CommandHandler(["start", "hilfe", "help"], cmd_start))
    app.add_handler(CommandHandler("check", cmd_check))
    app.add_handler(CommandHandler("ordner", cmd_ordner))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("tiktok_login", cmd_tiktok_login))
    app.add_handler(CommandHandler("tiktok_code", cmd_tiktok_code))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.job_queue.run_repeating(check_drive, interval=config.CHECK_INTERVAL_MIN * 60, first=10)
    app.job_queue.run_repeating(maintenance, interval=6 * 3600, first=60)
    log.info("Bot läuft.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()

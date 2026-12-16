"""Posten auf Instagram (Instagram API mit Instagram-Login) und TikTok (Content Posting API)."""
import logging
import math
import os
import time

import requests

import config
import db

log = logging.getLogger(__name__)
TIMEOUT = 60


class PostError(Exception):
    pass


# ======================================================================= Instagram

def _ig_token():
    return db.kv_get("ig_access_token") or config.IG_ACCESS_TOKEN


def _ig_host():
    """Instagram-Login-Tokens (IG...) -> graph.instagram.com, Meta/Business-Tokens (EAA...) -> graph.facebook.com."""
    tok = _ig_token() or ""
    return "graph.instagram.com" if tok.startswith("IG") else "graph.facebook.com"


def ig_refresh_token(force=False):
    """Langzeit-Token (60 Tage) verlängern – wird automatisch einmal pro Woche aufgerufen.
    Systemnutzer-Tokens (EAA...) laufen nie ab und brauchen das nicht."""
    tok = _ig_token()
    if not tok or _ig_host() != "graph.instagram.com":
        return bool(tok)
    last = float(db.kv_get("ig_token_refreshed", "0"))
    if not force and time.time() - last < 7 * 86400:
        return True
    r = requests.get("https://graph.instagram.com/refresh_access_token",
                     params={"grant_type": "ig_refresh_token", "access_token": tok}, timeout=TIMEOUT)
    if r.ok and "access_token" in r.json():
        db.kv_set("ig_access_token", r.json()["access_token"])
        db.kv_set("ig_token_refreshed", str(time.time()))
        log.info("Instagram-Token verlängert.")
        return True
    log.warning("Instagram-Token konnte nicht verlängert werden: %s", r.text[:300])
    return False


def _ig_user_id():
    if config.IG_USER_ID:
        return config.IG_USER_ID
    r = requests.get(f"https://{_ig_host()}/{config.IG_API_VERSION}/me",
                     params={"fields": "user_id,username", "access_token": _ig_token()}, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()["user_id"]


def post_instagram(video_path, caption):
    tok = _ig_token()
    if not tok:
        raise PostError("Instagram ist nicht eingerichtet (IG_ACCESS_TOKEN fehlt).")
    base = f"https://{_ig_host()}/{config.IG_API_VERSION}"
    uid = _ig_user_id()
    # 1) Container anlegen (Upload direkt vom Server, kein öffentlicher Link nötig)
    r = requests.post(f"{base}/{uid}/media", timeout=TIMEOUT, data={
        "media_type": "REELS", "upload_type": "resumable", "caption": caption,
        "share_to_feed": "true", "access_token": tok})
    if not r.ok:
        raise PostError(f"Instagram Container: {r.text[:400]}")
    container = r.json()["id"]
    upload_uri = r.json().get("uri") or \
        f"https://rupload.facebook.com/ig-api-upload/{config.IG_API_VERSION}/{container}"
    # 2) Video hochladen
    size = os.path.getsize(video_path)
    with open(video_path, "rb") as f:
        r = requests.post(upload_uri, data=f, timeout=600, headers={
            "Authorization": f"OAuth {tok}", "offset": "0", "file_size": str(size)})
    if not r.ok:
        raise PostError(f"Instagram Upload: {r.text[:400]}")
    # 3) Warten, bis Instagram das Video verarbeitet hat
    for _ in range(60):
        time.sleep(10)
        s = requests.get(f"{base}/{container}", timeout=TIMEOUT,
                         params={"fields": "status_code,status", "access_token": tok}).json()
        code = s.get("status_code")
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise PostError(f"Instagram Verarbeitung: {s}")
    else:
        raise PostError("Instagram: Verarbeitung dauert zu lange (10 Min.).")
    # 4) Veröffentlichen
    r = requests.post(f"{base}/{uid}/media_publish", timeout=TIMEOUT,
                      data={"creation_id": container, "access_token": tok})
    if not r.ok:
        raise PostError(f"Instagram Veröffentlichen: {r.text[:400]}")
    media_id = r.json()["id"]
    link = requests.get(f"{base}/{media_id}", timeout=TIMEOUT,
                        params={"fields": "permalink", "access_token": tok}).json().get("permalink")
    return link or f"Instagram-Media-ID {media_id}"


# ======================================================================= TikTok

TT_API = "https://open.tiktokapis.com/v2"


def tiktok_auth_url(state="dreams"):
    from urllib.parse import urlencode
    q = urlencode({"client_key": config.TIKTOK_CLIENT_KEY, "response_type": "code",
                   "scope": "user.info.basic,video.publish", "redirect_uri": config.TIKTOK_REDIRECT_URI,
                   "state": state})
    return f"https://www.tiktok.com/v2/auth/authorize/?{q}"


def _tt_save(data):
    if "access_token" not in data:
        raise PostError(f"TikTok-Login fehlgeschlagen: {data}")
    db.kv_set("tt_access_token", data["access_token"])
    db.kv_set("tt_refresh_token", data["refresh_token"])
    db.kv_set("tt_expires_at", str(time.time() + int(data.get("expires_in", 86400)) - 300))


def tiktok_exchange_code(code):
    r = requests.post(f"{TT_API}/oauth/token/", timeout=TIMEOUT, data={
        "client_key": config.TIKTOK_CLIENT_KEY, "client_secret": config.TIKTOK_CLIENT_SECRET,
        "code": code, "grant_type": "authorization_code", "redirect_uri": config.TIKTOK_REDIRECT_URI})
    _tt_save(r.json())


def _tt_token():
    tok = db.kv_get("tt_access_token")
    if not tok:
        raise PostError("TikTok ist nicht verbunden. Schick dem Bot /tiktok_login.")
    if time.time() > float(db.kv_get("tt_expires_at", "0")):
        r = requests.post(f"{TT_API}/oauth/token/", timeout=TIMEOUT, data={
            "client_key": config.TIKTOK_CLIENT_KEY, "client_secret": config.TIKTOK_CLIENT_SECRET,
            "grant_type": "refresh_token", "refresh_token": db.kv_get("tt_refresh_token")})
        _tt_save(r.json())
        tok = db.kv_get("tt_access_token")
    return tok


def post_tiktok(video_path, caption):
    tok = _tt_token()
    hdr = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json; charset=UTF-8"}
    # Erlaubte Sichtbarkeit abfragen (ungeprüfte Apps: nur SELF_ONLY)
    info = requests.post(f"{TT_API}/post/publish/creator_info/query/", headers=hdr, timeout=TIMEOUT).json()
    options = info.get("data", {}).get("privacy_level_options", [])
    privacy = config.TIKTOK_PRIVACY if config.TIKTOK_PRIVACY in options else (
        "SELF_ONLY" if "SELF_ONLY" in options else (options[0] if options else "SELF_ONLY"))

    size = os.path.getsize(video_path)
    chunk = size if size <= 64 * 1024 * 1024 else 10 * 1024 * 1024
    count = 1 if chunk == size else math.floor(size / chunk)
    r = requests.post(f"{TT_API}/post/publish/video/init/", headers=hdr, timeout=TIMEOUT, json={
        "post_info": {"title": caption[:2200], "privacy_level": privacy,
                      "disable_duet": False, "disable_comment": False, "disable_stitch": False},
        "source_info": {"source": "FILE_UPLOAD", "video_size": size,
                        "chunk_size": chunk, "total_chunk_count": count}})
    data = r.json()
    if data.get("error", {}).get("code") not in (None, "ok"):
        raise PostError(f"TikTok Init: {data['error']}")
    publish_id, upload_url = data["data"]["publish_id"], data["data"]["upload_url"]

    with open(video_path, "rb") as f:
        for i in range(count):
            start = i * chunk
            end = size - 1 if i == count - 1 else start + chunk - 1   # letzter Teil nimmt den Rest
            f.seek(start)
            body = f.read(end - start + 1)
            u = requests.put(upload_url, data=body, timeout=600, headers={
                "Content-Type": "video/mp4", "Content-Length": str(len(body)),
                "Content-Range": f"bytes {start}-{end}/{size}"})
            if u.status_code not in (200, 201, 206):
                raise PostError(f"TikTok Upload Teil {i + 1}: {u.status_code} {u.text[:300]}")

    for _ in range(60):
        time.sleep(10)
        s = requests.post(f"{TT_API}/post/publish/status/fetch/", headers=hdr, timeout=TIMEOUT,
                          json={"publish_id": publish_id}).json().get("data", {})
        st = s.get("status")
        if st == "PUBLISH_COMPLETE":
            return f"TikTok gepostet ({'privat' if privacy == 'SELF_ONLY' else privacy})"
        if st == "FAILED":
            raise PostError(f"TikTok: {s.get('fail_reason')}")
    return "TikTok: Upload fertig, Veröffentlichung läuft noch (in der App prüfen)."


# ======================================================================= Beide

def post_everywhere(video_path, caption):
    """Postet auf beiden Plattformen; ein Fehler auf einer Plattform stoppt die andere nicht."""
    results = {}
    for name, fn, enabled in (
        ("Instagram", post_instagram, bool(_ig_token())),
        ("TikTok", post_tiktok, bool(db.kv_get("tt_access_token"))),
    ):
        if not enabled:
            results[name] = "nicht eingerichtet – übersprungen"
            continue
        try:
            results[name] = "✅ " + fn(video_path, caption)
        except Exception as e:  # noqa: BLE001
            log.exception("%s fehlgeschlagen", name)
            results[name] = "❌ " + _redact(str(e))
    return results


def _redact(text):
    """Zugangsschlüssel nie in Telegram anzeigen."""
    import re
    text = re.sub(r"\b(EAA|IG|act\.)[A-Za-z0-9_\-\u00ad]{20,}", "[Schlüssel ausgeblendet]", text)
    try:
        toks = (_ig_token(), db.kv_get("tt_access_token"))
    except Exception:  # noqa: BLE001
        toks = (config.IG_ACCESS_TOKEN,)
    for tok in toks:
        if tok:
            text = text.replace(tok, "[Schlüssel ausgeblendet]")
    if "Malformed access token" in text or '"code":190' in text:
        text += ("\n\n👉 Der Instagram-Schlüssel (IG_ACCESS_TOKEN) ist ungültig oder abgelaufen. "
                 "Bitte neu erstellen und in GitHub unter Settings → Secrets ersetzen.")
    return text

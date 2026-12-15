"""Kleine SQLite-Datenbank: bekannte Ordner, Jobs, Reels, Tokens."""
import json
import sqlite3
import time
from contextlib import contextmanager

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS folders (
    id TEXT PRIMARY KEY,
    name TEXT,
    file_count INTEGER DEFAULT 0,
    last_change REAL,
    status TEXT DEFAULT 'new'   -- new, asked, accepted, skipped, done, error
);
CREATE TABLE IF NOT EXISTS reels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    folder_id TEXT,
    idx INTEGER,
    path TEXT,
    plan TEXT,
    caption TEXT,
    status TEXT DEFAULT 'review', -- review, posted, discarded, error
    result TEXT,
    created REAL
);
CREATE TABLE IF NOT EXISTS kv (
    k TEXT PRIMARY KEY,
    v TEXT
);
"""


@contextmanager
def conn():
    c = sqlite3.connect(config.DB_FILE)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init():
    with conn() as c:
        c.executescript(SCHEMA)
        cols = [r["name"] for r in c.execute("PRAGMA table_info(reels)")]
        if "tg_file_id" not in cols:
            c.execute("ALTER TABLE reels ADD COLUMN tg_file_id TEXT")


# ---------- Ordner ----------
def get_folder(fid):
    with conn() as c:
        return c.execute("SELECT * FROM folders WHERE id=?", (fid,)).fetchone()


def upsert_folder(fid, name, file_count):
    """Gibt den Ordner zurück; merkt sich, wann sich die Dateianzahl zuletzt geändert hat."""
    now = time.time()
    with conn() as c:
        row = c.execute("SELECT * FROM folders WHERE id=?", (fid,)).fetchone()
        if row is None:
            c.execute("INSERT INTO folders (id,name,file_count,last_change) VALUES (?,?,?,?)",
                      (fid, name, file_count, now))
        elif row["file_count"] != file_count or row["name"] != name:
            c.execute("UPDATE folders SET name=?, file_count=?, last_change=? WHERE id=?",
                      (name, file_count, now, fid))
        return c.execute("SELECT * FROM folders WHERE id=?", (fid,)).fetchone()


def set_folder_status(fid, status):
    with conn() as c:
        c.execute("UPDATE folders SET status=? WHERE id=?", (status, fid))


def mark_existing_as_skipped(folders):
    """Beim allerersten Start: vorhandene Ordner nicht nachträglich abfragen."""
    for f in folders:
        upsert_folder(f["id"], f["name"], 0)
        set_folder_status(f["id"], "skipped")


# ---------- Reels ----------
def add_reel(folder_id, idx, path, plan, caption):
    with conn() as c:
        cur = c.execute(
            "INSERT INTO reels (folder_id,idx,path,plan,caption,created) VALUES (?,?,?,?,?,?)",
            (folder_id, idx, str(path), json.dumps(plan, ensure_ascii=False), caption, time.time()))
        return cur.lastrowid


def get_reel(rid):
    with conn() as c:
        return c.execute("SELECT * FROM reels WHERE id=?", (rid,)).fetchone()


def update_reel(rid, **fields):
    if not fields:
        return
    keys = ", ".join(f"{k}=?" for k in fields)
    with conn() as c:
        c.execute(f"UPDATE reels SET {keys} WHERE id=?", (*fields.values(), rid))


def open_reels(folder_id):
    with conn() as c:
        return c.execute("SELECT * FROM reels WHERE folder_id=? AND status IN ('review','posting','redo')",
                         (folder_id,)).fetchall()


# ---------- Key/Value (Tokens usw.) ----------
def kv_get(k, default=None):
    with conn() as c:
        row = c.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return row["v"] if row else default


def kv_set(k, v):
    with conn() as c:
        c.execute("INSERT INTO kv (k,v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))

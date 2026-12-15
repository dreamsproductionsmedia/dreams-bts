"""Prüfsumme über den Inhalt von state.db (nicht die Datei-Bytes), damit nur bei echten Änderungen gespeichert wird."""
import hashlib
import sqlite3
import sys

con = sqlite3.connect(sys.argv[1] if len(sys.argv) > 1 else "state.db")
h = hashlib.sha256()
for line in con.iterdump():
    h.update(line.encode())
print(h.hexdigest())

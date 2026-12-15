"""Google Drive: BTS-Ordner überwachen und Clips herunterladen (nur Lesezugriff)."""
import io
import logging
from pathlib import Path

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

import config

log = logging.getLogger(__name__)
SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
FOLDER_MIME = "application/vnd.google-apps.folder"

_service = None


def service():
    global _service
    if _service is None:
        creds = service_account.Credentials.from_service_account_file(
            config.GOOGLE_SERVICE_ACCOUNT_FILE, scopes=SCOPES)
        _service = build("drive", "v3", credentials=creds, cache_discovery=False)
    return _service


def _list(q, fields="files(id,name,mimeType,size,createdTime)"):
    out, token = [], None
    while True:
        res = service().files().list(
            q=q, fields=f"nextPageToken,{fields}", pageToken=token, pageSize=200,
            supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
        out += res.get("files", [])
        token = res.get("nextPageToken")
        if not token:
            return out


def root_folder_id():
    if config.DRIVE_FOLDER_ID:
        return config.DRIVE_FOLDER_ID
    name = config.DRIVE_FOLDER_NAME.replace("'", "\\'")
    hits = _list(f"name='{name}' and mimeType='{FOLDER_MIME}' and trashed=false")
    if not hits:
        raise RuntimeError(
            f"Ordner '{config.DRIVE_FOLDER_NAME}' nicht gefunden. Ist er für die "
            "Service-Account-E-Mail freigegeben?")
    return hits[0]["id"]


def list_customer_folders():
    """Alle Unterordner (= Kunden/Drehs) im BTS-Ordner."""
    return _list(f"'{root_folder_id()}' in parents and mimeType='{FOLDER_MIME}' and trashed=false")


def list_videos(folder_id):
    files = _list(f"'{folder_id}' in parents and trashed=false")
    vids = [f for f in files
            if f.get("mimeType", "").startswith("video/")
            or f["name"].lower().endswith(config.VIDEO_EXTS)]
    return sorted(vids, key=lambda f: (f.get("createdTime", ""), f["name"]))


def download(file, dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in file["name"])
    target = dest_dir / f"{file['id'][:8]}_{safe}"
    if target.exists() and target.stat().st_size == int(file.get("size", -1)):
        return target
    req = service().files().get_media(fileId=file["id"], supportsAllDrives=True)
    with open(target, "wb") as fh:
        dl = MediaIoBaseDownload(fh, req, chunksize=32 * 1024 * 1024)
        done = False
        while not done:
            _, done = dl.next_chunk(num_retries=3)
    log.info("Geladen: %s (%.0f MB)", file["name"], target.stat().st_size / 1e6)
    return target

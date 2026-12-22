import base64
import binascii
import re
import sqlite3
from datetime import datetime, timezone

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS immich (
  id TEXT PRIMARY KEY,
  name TEXT, name_key TEXT, checksum BLOB,
  local_ms INTEGER, utc_ms INTEGER,
  width INTEGER, height INTEGER, size INTEGER, duration_s REAL, type TEXT,
  trashed INTEGER, offline INTEGER, live_video_id TEXT, owner_id TEXT
);
CREATE INDEX IF NOT EXISTS immich_name ON immich(name_key);
CREATE INDEX IF NOT EXISTS immich_sum ON immich(checksum);
CREATE TABLE IF NOT EXISTS google (
  media_key TEXT PRIMARY KEY, data TEXT, year INTEGER
);
CREATE TABLE IF NOT EXISTS decisions (
  media_key TEXT PRIMARY KEY, year INTEGER, data TEXT
);
CREATE TABLE IF NOT EXISTS album_map (google_key TEXT PRIMARY KEY, immich_id TEXT);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
"""

_SUFFIX = re.compile(r" \(\d+\)(?=\.[^./]+$|$)")


def name_key(name):
    if not name:
        return ""
    return _SUFFIX.sub("", name.strip()).lower()


def connect(path=":memory:"):
    db = sqlite3.connect(path)
    try:
        _prepare(db)
    except BaseException:
        db.close()
        raise
    return db


def _prepare(db):
    if db.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
        # Older rows carry no owner: rebuild the index, keep album_map and decisions.
        db.executescript(f"""
            BEGIN;
            DROP TABLE IF EXISTS immich;
            {SCHEMA}
            DELETE FROM meta WHERE k='immich_indexed_at';
            PRAGMA user_version = {SCHEMA_VERSION};
            COMMIT;
        """)
    else:
        db.executescript(SCHEMA)


def _parse_iso_ms(value):
    if not value or not isinstance(value, str):
        return None
    s = value.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def _parse_naive_ms(value):
    """Wall-clock ms: the ISO string's clock fields read as if they were UTC."""
    if not value or not isinstance(value, str):
        return None
    s = value.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def parse_duration_s(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) / 1000.0  # Immich >= 4 returns integer milliseconds
    try:
        parts = [float(p) for p in str(value).split(":")]
    except ValueError:
        return None
    total = 0.0
    for p in parts:
        total = total * 60 + p
    return total


def decode_checksum(value):
    """Base64 (std or url-safe, padded or not) to bytes; None if not decodable."""
    if not value or not isinstance(value, str):
        return None
    s = value.strip().replace("-", "+").replace("_", "/")
    s += "=" * (-len(s) % 4)
    try:
        return base64.b64decode(s, validate=True)
    except (binascii.Error, ValueError):
        return None


def add_asset(db, a):
    exif = a.get("exifInfo") or {}
    local_raw = a.get("localDateTime") or exif.get("dateTimeOriginal")
    db.execute(
        "INSERT OR REPLACE INTO immich VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            a["id"],
            a.get("originalFileName"),
            name_key(a.get("originalFileName")),
            decode_checksum(a.get("checksum")),
            _parse_naive_ms(local_raw),
            _parse_iso_ms(a.get("fileCreatedAt")),
            exif.get("exifImageWidth"),
            exif.get("exifImageHeight"),
            exif.get("fileSizeInByte"),
            parse_duration_s(a.get("duration")),
            a.get("type"),
            1 if a.get("isTrashed") else 0,
            1 if a.get("isOffline") else 0,
            a.get("livePhotoVideoId"),
            a.get("ownerId"),
        ),
    )


def immich_count(db):
    return db.execute("SELECT COUNT(*) FROM immich").fetchone()[0]


def get_meta(db, key):
    row = db.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
    return row[0] if row else None


def set_meta(db, key, value):
    db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, value))


def index_owner(db):
    """Whose Immich assets the index holds, as written into plans."""
    return {"userId": get_meta(db, "immich_user_id"), "userName": get_meta(db, "immich_user_name")}

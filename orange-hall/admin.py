"""SQLite storage for interaction statistics and knowledge base overrides.

Privacy: only the question text, the matched catalog entry, a coarse source
label and the answer flag are written. Client addresses, audio and device
identifiers are never stored.
"""
import json
import os
import sqlite3
import threading
from datetime import date, datetime
from pathlib import Path

import kb

SCHEMA = """
CREATE TABLE IF NOT EXISTS interactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    query TEXT NOT NULL,
    matched_id TEXT,
    matched_type TEXT,
    answered INTEGER NOT NULL DEFAULT 0,
    source TEXT
);
CREATE INDEX IF NOT EXISTS interactions_ts ON interactions(ts);
CREATE TABLE IF NOT EXISTS kb_overrides (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    payload TEXT NOT NULL,
    updated_ts TEXT NOT NULL
);
"""

_LOCK = threading.Lock()
_PATH = None


def db_path():
    """Database file; ORANGE_HALL_DB overrides the default location."""
    configured = os.environ.get("ORANGE_HALL_DB")
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".local/share/orange-hall/interactions.db"


def _connect():
    if _PATH is None:
        raise sqlite3.OperationalError("database not initialised")
    connection = sqlite3.connect(str(_PATH), timeout=5.0)
    connection.row_factory = sqlite3.Row
    return connection


def init():
    """Create the database file and tables. Safe to call more than once."""
    global _PATH
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        connection = sqlite3.connect(str(path), timeout=5.0)
        try:
            connection.executescript(SCHEMA)
            connection.commit()
        finally:
            connection.close()
        _PATH = path


def _rows(sql, args=()):
    with _LOCK:
        connection = _connect()
        try:
            return connection.execute(sql, args).fetchall()
        finally:
            connection.close()


def _write(sql, args=()):
    with _LOCK:
        connection = _connect()
        try:
            connection.execute(sql, args)
            connection.commit()
        finally:
            connection.close()


def available():
    """True when the tables are readable."""
    try:
        _rows("SELECT 1 FROM interactions LIMIT 1")
        return True
    except sqlite3.Error:
        return False


def log_query(query, matched_id="", matched_type="", answered=False, source="web"):
    """Record one question. Empty text is ignored."""
    text = " ".join(str(query or "").split())[:200]
    if not text:
        return
    _write("INSERT INTO interactions(ts, query, matched_id, matched_type, answered, source)"
           " VALUES(?, ?, ?, ?, ?, ?)",
           (datetime.now().isoformat(timespec="seconds"), text,
            str(matched_id or "")[:48], str(matched_type or "")[:12],
            1 if answered else 0, str(source or "web")[:16]))


def stats_overview():
    """Total, today, distinct and answered share of all interactions."""
    today = date.today().isoformat()
    row = _rows("SELECT COUNT(*) AS total,"
                " SUM(CASE WHEN ts >= ? THEN 1 ELSE 0 END) AS today,"
                " COUNT(DISTINCT lower(trim(query))) AS distinct_count,"
                " SUM(CASE WHEN answered <> 0 THEN 1 ELSE 0 END) AS hits"
                " FROM interactions", (today,))[0]
    total = int(row["total"] or 0)
    return {"total": total, "today": int(row["today"] or 0),
            "distinct": int(row["distinct_count"] or 0),
            "hit_rate": round((row["hits"] or 0) / total, 4) if total else 0.0}


def stats_top_queries(limit=10):
    """Most frequent normalised questions."""
    rows = _rows("SELECT lower(trim(query)) AS query, COUNT(*) AS count FROM interactions"
                 " WHERE trim(query) <> '' GROUP BY query ORDER BY count DESC, query LIMIT ?",
                 (max(1, int(limit)),))
    return [{"query": row["query"], "count": int(row["count"] or 0)} for row in rows]


def stats_hourly():
    """Question count for each hour of the day, 24 buckets."""
    hours = [0] * 24
    rows = _rows("SELECT substr(ts, 12, 2) AS hour, COUNT(*) AS count FROM interactions"
                 " GROUP BY hour")
    for row in rows:
        try:
            index = int(row["hour"])
        except (TypeError, ValueError):
            continue
        if 0 <= index < 24:
            hours[index] += int(row["count"] or 0)
    return hours


def stats_recent(limit=20):
    """Latest interactions, newest first."""
    rows = _rows("SELECT id, ts, query, matched_type, answered FROM interactions"
                 " ORDER BY id DESC LIMIT ?", (max(1, int(limit)),))
    return [{"id": row["id"], "ts": row["ts"], "query": row["query"],
             "matched_type": row["matched_type"] or "", "answered": bool(row["answered"])}
            for row in rows]


def load_overrides():
    """All stored overrides as kb.apply_overrides expects them."""
    overrides = []
    for row in _rows("SELECT id, type, payload FROM kb_overrides ORDER BY updated_ts, id"):
        try:
            payload = json.loads(row["payload"])
        except (TypeError, ValueError):
            continue
        if isinstance(payload, dict):
            overrides.append({"id": row["id"], "type": row["type"], "payload": payload})
    return overrides


def kb_upsert(item_id, kind, payload):
    """Insert or update one override. Raises ValueError on unusable input."""
    item_id = str(item_id or "").strip()[:48]
    clean = kb.clean_payload(kind, payload) if kind in kb.FIELDS else {}
    if not item_id or not clean:
        raise ValueError("invalid knowledge base entry")
    _write("INSERT INTO kb_overrides(id, type, payload, updated_ts) VALUES(?, ?, ?, ?)"
           " ON CONFLICT(id) DO UPDATE SET type=excluded.type, payload=excluded.payload,"
           " updated_ts=excluded.updated_ts",
           (item_id, kind, json.dumps(clean, ensure_ascii=False),
            datetime.now().isoformat(timespec="seconds")))


def kb_delete(item_id):
    """Drop one override; the entry falls back to its catalog value."""
    _write("DELETE FROM kb_overrides WHERE id = ?", (str(item_id or "").strip()[:48],))


def kb_list():
    """Merged catalog and overrides, as shown in the admin table."""
    return kb.items()

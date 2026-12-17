"""SQLite storage for interaction statistics and knowledge base overrides.

Tickets store submitted fields, a receipt digest and processing history.
Client addresses, audio and device identifiers are never stored.
"""
import json
import os
import sqlite3
import threading
from datetime import date, datetime
from pathlib import Path

import kb

SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
 id INTEGER PRIMARY KEY, digest TEXT UNIQUE NOT NULL, kind TEXT NOT NULL,
 fields TEXT NOT NULL, slot TEXT, state TEXT NOT NULL, history TEXT NOT NULL,
 student_no TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS reserved_slot ON tickets(slot)
 WHERE state NOT IN ('已取消','已驳回');
CREATE INDEX IF NOT EXISTS tickets_student_no ON tickets(student_no);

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
CREATE TABLE IF NOT EXISTS office_overrides (
    id TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    updated_ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS visits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    peak_count INTEGER NOT NULL DEFAULT 1,
    duration_sec INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS visits_ts ON visits(ts);
CREATE TABLE IF NOT EXISTS students (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_no TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    dorm TEXT NOT NULL DEFAULT '',
    college TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    embedding TEXT NOT NULL,
    updated_ts TEXT NOT NULL
);
"""

# Guided flow events. Kept apart from interactions so question statistics keep
# their shape: one row per step action, and nothing that identifies a client.
FLOW_SCHEMA = """
CREATE TABLE IF NOT EXISTS flow_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    flow_id TEXT NOT NULL,
    step INTEGER NOT NULL,
    action TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS flow_events_flow ON flow_events(flow_id, action);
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
            connection.executescript(FLOW_SCHEMA)
            cols = {row[1] for row in connection.execute("PRAGMA table_info(tickets)")}
            if "student_no" not in cols:
                connection.execute("ALTER TABLE tickets ADD COLUMN student_no TEXT NOT NULL DEFAULT ''")
            connection.execute("CREATE INDEX IF NOT EXISTS tickets_student_no ON tickets(student_no)")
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


def stats_unanswered(limit=10):
    """Top frequent unanswered questions for closed-loop KB maintenance."""
    rows = _rows(
        "SELECT lower(trim(query)) AS query, COUNT(*) AS count, MAX(ts) AS last_ts"
        " FROM interactions WHERE answered = 0 AND trim(query) <> ''"
        " GROUP BY query ORDER BY count DESC, last_ts DESC LIMIT ?",
        (max(1, int(limit)),),
    )
    return [{"query": row["query"], "count": int(row["count"] or 0), "last_ts": row["last_ts"] or ""}
            for row in rows]


def load_office_overrides():
    """All stored custom/updated building offices from SQLite."""
    out = []
    for row in _rows("SELECT id, payload FROM office_overrides ORDER BY updated_ts, id"):
        try:
            payload = json.loads(row["payload"])
        except (TypeError, ValueError):
            continue
        if isinstance(payload, dict):
            payload["id"] = row["id"]
            out.append(payload)
    return out


def office_upsert(entry):
    """Insert or update one building office entry."""
    clean = kb.clean_office(entry)
    if clean is None:
        raise ValueError("invalid office entry")
    _write(
        "INSERT INTO office_overrides(id, payload, updated_ts) VALUES(?, ?, ?)"
        " ON CONFLICT(id) DO UPDATE SET payload=excluded.payload, updated_ts=excluded.updated_ts",
        (clean["id"], json.dumps(clean, ensure_ascii=False), datetime.now().isoformat(timespec="seconds")),
    )
    return clean


def office_delete(office_id):
    """Delete one custom/override office entry."""
    _write("DELETE FROM office_overrides WHERE id = ?", (str(office_id or "").strip()[:24],))


def log_visit(peak_count, duration_sec):
    """Record one anonymous visitor dwell segment (no image, no identity)."""
    peak = max(1, min(32, int(peak_count or 1)))
    dur = max(0, min(86400, int(duration_sec or 0)))
    _write("INSERT INTO visits(ts, peak_count, duration_sec) VALUES(?, ?, ?)",
           (datetime.now().isoformat(timespec="seconds"), peak, dur))


def visit_stats():
    """Anonymous visitor count and average dwell time."""
    today = date.today().isoformat()
    row = _rows(
        "SELECT COUNT(*) AS total,"
        " SUM(CASE WHEN ts >= ? THEN 1 ELSE 0 END) AS today,"
        " SUM(CASE WHEN ts >= ? THEN peak_count ELSE 0 END) AS today_people,"
        " AVG(duration_sec) AS avg_dur FROM visits",
        (today, today),
    )[0]
    return {
        "total": int(row["total"] or 0),
        "today": int(row["today"] or 0),
        "today_people": int(row["today_people"] or 0),
        "avg_duration": int(round(row["avg_dur"] or 0)),
    }


def student_list(include_embedding=False):
    """Return enrolled demo students (embeddings omitted by default)."""
    rows = _rows("SELECT id, student_no, name, dorm, college, phone, embedding, updated_ts"
                 " FROM students ORDER BY id DESC")
    out = []
    for row in rows:
        item = {
            "id": row["id"],
            "student_no": row["student_no"],
            "name": row["name"],
            "dorm": row["dorm"],
            "college": row["college"],
            "phone": row["phone"],
            "updated_ts": row["updated_ts"],
        }
        if include_embedding:
            try:
                item["embedding"] = json.loads(row["embedding"])
            except (TypeError, ValueError):
                item["embedding"] = []
        out.append(item)
    return out


def student_upsert(data, embedding):
    """Insert or update one demo student with a face feature vector."""
    student_no = str(data.get("student_no") or "").strip()[:32]
    name = str(data.get("name") or "").strip()[:40]
    dorm = str(data.get("dorm") or "").strip()[:48]
    college = str(data.get("college") or "").strip()[:60]
    phone = str(data.get("phone") or "").strip()[:32]
    if not student_no or not name or not isinstance(embedding, list) or len(embedding) < 32:
        raise ValueError("学号、姓名与人脸特征不能为空")
    ts = datetime.now().isoformat(timespec="seconds")
    _write(
        "INSERT INTO students(student_no, name, dorm, college, phone, embedding, updated_ts)"
        " VALUES(?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(student_no) DO UPDATE SET name=excluded.name, dorm=excluded.dorm,"
        " college=excluded.college, phone=excluded.phone, embedding=excluded.embedding,"
        " updated_ts=excluded.updated_ts",
        (student_no, name, dorm, college, phone, json.dumps(embedding), ts),
    )
    row = _rows("SELECT id, student_no, name, dorm, college, phone, updated_ts"
                " FROM students WHERE student_no = ?", (student_no,))[0]
    return dict(row)


def student_update_info(student_id, data):
    """Update student metadata without changing the stored face embedding."""
    sid = int(student_id)
    student_no = str(data.get("student_no") or "").strip()[:32]
    name = str(data.get("name") or "").strip()[:40]
    dorm = str(data.get("dorm") or "").strip()[:48]
    college = str(data.get("college") or "").strip()[:60]
    phone = str(data.get("phone") or "").strip()[:32]
    if not student_no or not name:
        raise ValueError("学号和姓名不能为空")
    ts = datetime.now().isoformat(timespec="seconds")
    try:
        _write(
            "UPDATE students SET student_no=?, name=?, dorm=?, college=?, phone=?, updated_ts=?"
            " WHERE id=?",
            (student_no, name, dorm, college, phone, ts, sid),
        )
    except sqlite3.IntegrityError:
        raise ValueError("该学号已存在，请换一个学号")
    rows = _rows("SELECT id, student_no, name, dorm, college, phone, updated_ts"
                 " FROM students WHERE id = ?", (sid,))
    if not rows:
        raise ValueError("未找到该学生记录")
    return dict(rows[0])


def student_delete(student_id):
    """Remove one demo student record."""
    _write("DELETE FROM students WHERE id = ?", (int(student_id),))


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


def log_flow(flow_id, step, action):
    """Record one guided flow event.

    Privacy: only the flow id, the step number and the action are stored. No
    address, user agent, session id or device identifier is written, so two
    visits by the same person cannot be linked.
    """
    name = str(flow_id or "").strip()[:48]
    label = str(action or "").strip()[:16]
    if not name or not label:
        return
    try:
        position = int(step)
    except (TypeError, ValueError):
        return
    if position < 1:
        return
    _write("INSERT INTO flow_events(ts, flow_id, step, action) VALUES(?, ?, ?, ?)",
           (datetime.now().isoformat(timespec="seconds"), name, position, label))


def flow_stats(step_counts=None):
    """Per flow entries, finishes and per step arrivals.

    ``reached`` is how often a step was arrived at: the ``enter``, ``advance``
    and ``back`` events whose step is that step. Those three actions are
    reported after the step number moves, so event step n means "arrived at
    step n" - summing every event at or after n would flatten the funnel and
    could show more arrivals than entries. ``exit`` and ``finish`` are left out
    on purpose: they report leaving a step, and counting them would tally the
    same stay twice.

    Rows carry no session id, so this is still an approximation: a visitor who
    walks the flow twice is counted twice, and stepping back and forward again
    counts the step again. ``step_counts`` maps a flow id to its number of
    steps, so a flow with no events still reports its rungs.
    """
    total_steps = {}
    if isinstance(step_counts, dict):
        for key, value in step_counts.items():
            try:
                total_steps[str(key)] = max(0, int(value))
            except (TypeError, ValueError):
                continue
    enters, finishes, arrivals = {}, {}, {}
    for row in _rows("SELECT flow_id, action, step, COUNT(*) AS count FROM flow_events"
                     " GROUP BY flow_id, action, step"):
        flow_id = str(row["flow_id"] or "")
        action = str(row["action"] or "")
        try:
            position = int(row["step"] or 0)
        except (TypeError, ValueError):
            continue
        count = int(row["count"] or 0)
        total_steps[flow_id] = max(total_steps.get(flow_id, 0), position)
        if action == "enter":
            enters[flow_id] = enters.get(flow_id, 0) + count
        elif action == "finish":
            finishes[flow_id] = finishes.get(flow_id, 0) + count
        if action in ("enter", "advance", "back"):
            bucket = arrivals.setdefault(flow_id, {})
            bucket[position] = bucket.get(position, 0) + count
    flows = []
    for flow_id in sorted(total_steps):
        bucket = arrivals.get(flow_id, {})
        steps = [{"n": position, "reached": int(bucket.get(position, 0))}
                 for position in range(1, total_steps[flow_id] + 1)]
        entered = int(enters.get(flow_id, 0))
        finished = int(finishes.get(flow_id, 0))
        flows.append({"flow_id": flow_id, "enters": entered, "finishes": finished,
                      "finish_rate": round(finished / entered, 4) if entered else 0.0,
                      "steps": steps})
    return {"flows": flows}


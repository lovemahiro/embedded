"""Account registration, login sessions and roles for the admin console.

Standard library only. Passwords are stored as salted PBKDF2 digests and
session tokens are random values kept hashed in SQLite. The first registered
account becomes an active administrator; later sign-ups wait for review.
"""
from datetime import datetime, timedelta
import hashlib
import hmac
import re
import secrets
import sqlite3
import threading
import time

import admin

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'staff',
    status TEXT NOT NULL DEFAULT 'pending',
    created_ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    created_ts TEXT NOT NULL,
    expires_ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);
"""

USERNAME = re.compile(r"[A-Za-z0-9_\u4e00-\u9fff]{2,24}")
PASSWORD_MIN = 8
PASSWORD_MAX = 72
ITERATIONS = 240_000
SESSION_DAYS = 7
MAX_FAILS = 5
LOCK_SECONDS = 60

_LOCK = threading.Lock()
_FAILS = {}


class AuthError(ValueError):
    """A rejected account request; status is the HTTP status to answer with."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def init():
    """Create account tables. Requires admin.init() to have succeeded."""
    with admin._LOCK:
        connection = admin._connect()
        try:
            connection.executescript(SCHEMA)
            connection.commit()
        finally:
            connection.close()


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _clean_username(value):
    name = str(value or "").strip()
    if not USERNAME.fullmatch(name):
        raise AuthError("用户名需为 2–24 位中文、字母、数字或下划线")
    return name


def _check_password(value):
    password = value if isinstance(value, str) else ""
    if len(password) < PASSWORD_MIN:
        raise AuthError(f"密码至少 {PASSWORD_MIN} 位")
    if len(password) > PASSWORD_MAX:
        raise AuthError(f"密码不能超过 {PASSWORD_MAX} 位")
    return password


def _hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${digest.hex()}"


def _verify_password(password, stored):
    try:
        algorithm, rounds, salt_hex, digest_hex = str(stored).split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                     bytes.fromhex(salt_hex), int(rounds))
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def _public(row):
    return {"id": row["id"], "username": row["username"], "role": row["role"],
            "status": row["status"], "created_ts": row["created_ts"]}


def _token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _insert_session(connection, user_id):
    token = secrets.token_urlsafe(32)
    now = datetime.now()
    connection.execute(
        "INSERT INTO sessions(token_hash,user_id,created_ts,expires_ts) VALUES(?,?,?,?)",
        (_token_hash(token), user_id, now.isoformat(timespec="seconds"),
         (now + timedelta(days=SESSION_DAYS)).isoformat(timespec="seconds")))
    return token


def _throttle_key(username):
    return username.strip().lower()


def _check_throttle(username):
    key = _throttle_key(username)
    cutoff = time.monotonic() - LOCK_SECONDS
    with _LOCK:
        recent = [stamp for stamp in _FAILS.get(key, []) if stamp > cutoff]
        if recent:
            _FAILS[key] = recent
        else:
            _FAILS.pop(key, None)
        blocked = len(recent) >= MAX_FAILS
    if blocked:
        raise AuthError("尝试次数过多，请稍后再试", 429)


def _record_failure(username):
    key = _throttle_key(username)
    with _LOCK:
        _FAILS.setdefault(key, []).append(time.monotonic())


def _clear_failures(username):
    with _LOCK:
        _FAILS.pop(_throttle_key(username), None)


def has_users():
    """True when at least one account exists; False when storage is unavailable."""
    try:
        with _LOCK:
            connection = admin._connect()
            try:
                return connection.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None
            finally:
                connection.close()
    except sqlite3.Error:
        return False


def register(username, password):
    """Create an account. The first account is an active administrator.

    Returns a dict with the public user, a `first` flag and, for the first
    account, a session token so the new administrator is signed in at once.
    """
    name = _clean_username(username)
    password = _check_password(password)
    stored = _hash_password(password)
    now = _now()
    token = None
    with _LOCK:
        connection = admin._connect()
        try:
            connection.isolation_level = None
            connection.execute("BEGIN IMMEDIATE")
            first = connection.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"] == 0
            role, status = ("admin", "active") if first else ("staff", "pending")
            try:
                cursor = connection.execute(
                    "INSERT INTO users(username,password_hash,role,status,created_ts) VALUES(?,?,?,?,?)",
                    (name, stored, role, status, now))
            except sqlite3.IntegrityError:
                connection.execute("ROLLBACK")
                raise AuthError("该用户名已被注册", 409)
            user_id = cursor.lastrowid
            if first:
                token = _insert_session(connection, user_id)
            connection.execute("COMMIT")
        except AuthError:
            raise
        except Exception:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            connection.close()
    return {"user": {"id": user_id, "username": name, "role": role,
                     "status": status, "created_ts": now},
            "first": first, "token": token}


def login(username, password):
    """Verify credentials and open a session. Returns {"user", "token"}."""
    name = str(username or "").strip()
    secret = password if isinstance(password, str) else ""
    if not name or not secret:
        raise AuthError("请输入用户名和密码")
    _check_throttle(name)
    with _LOCK:
        connection = admin._connect()
        try:
            row = connection.execute("SELECT * FROM users WHERE username=?", (name,)).fetchone()
        finally:
            connection.close()
    if row is None or not _verify_password(secret, row["password_hash"]):
        _record_failure(name)
        raise AuthError("用户名或密码不正确", 401)
    if row["status"] == "pending":
        raise AuthError("账号正在等待管理员审核，通过后即可登录", 403)
    if row["status"] != "active":
        raise AuthError("账号已被停用，请联系管理员", 403)
    _clear_failures(name)
    with _LOCK:
        connection = admin._connect()
        try:
            connection.execute("DELETE FROM sessions WHERE expires_ts<?", (_now(),))
            token = _insert_session(connection, row["id"])
            connection.commit()
        finally:
            connection.close()
    return {"user": _public(row), "token": token}


def session_user(token):
    """Return the active account for a session token, else None."""
    if not token or len(token) > 256:
        return None
    try:
        with _LOCK:
            connection = admin._connect()
            try:
                row = connection.execute(
                    "SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id"
                    " WHERE s.token_hash=? AND s.expires_ts>?",
                    (_token_hash(token), _now())).fetchone()
            finally:
                connection.close()
    except sqlite3.Error:
        return None
    if row is None or row["status"] != "active":
        return None
    return _public(row)


def logout(token):
    """Revoke one session token. Unknown tokens are ignored."""
    if not token:
        return
    try:
        with _LOCK:
            connection = admin._connect()
            try:
                connection.execute("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token),))
                connection.commit()
            finally:
                connection.close()
    except sqlite3.Error:
        pass


def list_users():
    with _LOCK:
        connection = admin._connect()
        try:
            rows = connection.execute("SELECT * FROM users ORDER BY id").fetchall()
        finally:
            connection.close()
    return [_public(row) for row in rows]


def update_user(user_id, action, actor_id=None):
    """Apply a review action (approve / disable / enable) to one account."""
    with _LOCK:
        connection = admin._connect()
        try:
            row = connection.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if row is None:
                raise AuthError("账号不存在", 404)
            if action == "approve":
                if row["status"] != "pending":
                    raise AuthError("该账号当前无需审核")
                new_status = "active"
            elif action == "disable":
                if actor_id is not None and row["id"] == actor_id:
                    raise AuthError("不能停用自己的账号")
                if row["status"] == "disabled":
                    raise AuthError("该账号已经停用")
                if row["role"] == "admin" and row["status"] == "active":
                    admins = connection.execute(
                        "SELECT COUNT(*) AS n FROM users WHERE role='admin' AND status='active'"
                    ).fetchone()["n"]
                    if admins <= 1:
                        raise AuthError("至少保留一个可用的管理员")
                new_status = "disabled"
            elif action == "enable":
                if row["status"] != "disabled":
                    raise AuthError("该账号当前无需启用")
                new_status = "active"
            else:
                raise AuthError("不支持的操作")
            connection.execute("UPDATE users SET status=? WHERE id=?", (new_status, row["id"]))
            if new_status != "active":
                connection.execute("DELETE FROM sessions WHERE user_id=?", (row["id"],))
            connection.commit()
            updated = connection.execute("SELECT * FROM users WHERE id=?", (row["id"],)).fetchone()
            return _public(updated)
        finally:
            connection.close()

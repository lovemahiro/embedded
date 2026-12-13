"""Orange Hall local server for a trusted classroom network. Python 3.10+."""
import argparse
from functools import lru_cache
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import parse_qs, unquote, urlsplit
import admin
import kb
import speech
import board_mic

PUBLIC = Path(__file__).resolve().parent/"public"
PRESENCE = Path(os.environ.get("ORANGE_HALL_PRESENCE")
                or Path.home()/".local/share/orange-hall"/"presence.json")
TYPES = {".html":"text/html; charset=utf-8", ".css":"text/css; charset=utf-8",
         ".js":"text/javascript; charset=utf-8", ".svg":"image/svg+xml",
         ".json":"application/json; charset=utf-8"}
FILES = {"/"+p.name:(TYPES[p.suffix],p.read_bytes()) for p in PUBLIC.iterdir()
         if p.suffix in TYPES and p.is_file() and not p.is_symlink()}
DATA = json.loads(FILES["/hall.json"][1])
catalog = json.dumps(DATA, ensure_ascii=False).replace("<",r"\u003c").encode()
mime, page = FILES["/index.html"]
FILES["/"] = FILES["/index.html"] = (mime, page.replace(b'id="catalog">{}', b'id="catalog">'+catalog))
PHRASES = speech.phrases(DATA)
engines = {}
tts_lock, asr_lock = Lock(), Lock()

# Search index and question statistics. A missing database must not stop the desk.
try:
    admin.init()
except Exception as ex:
    print("database", type(ex).__name__, "unavailable", flush=True)
kb.build(DATA)
try:
    kb.apply_overrides(admin.load_overrides())
except Exception as ex:
    print("overrides", type(ex).__name__, "unavailable", flush=True)


def setup():
    for name, factory in [("asr", speech.Recognizer), ("tts", speech.Voice)]:
        try:
            engines[name] = factory()
        except Exception as ex:
            print(name, type(ex).__name__, "unavailable", flush=True)


@lru_cache(maxsize=12)
def render(key):
    return engines["tts"].encode(PHRASES[key])


def presence_state():
    """Read the sensor document. A missing or broken file means "nobody yet"."""
    absent = {"available":False, "count":0, "state":"idle", "updated":0}
    try:
        value = json.loads(PRESENCE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return absent
    return value if isinstance(value, dict) else absent


def presence_available():
    """True only while the sensor runs and its camera delivers frames."""
    return presence_state().get("available") is True


class Handler(BaseHTTPRequestHandler):
    timeout = 12
    # Keep query strings, client addresses and voice requests out of logs.
    def log_message(self, *args):
        pass

    def reply(self, status, mime="text/plain", data=b""):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Permissions-Policy", "camera=(), microphone=(self)")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def send_json(self, val):
        self.reply(200, "application/json", json.dumps(val,ensure_ascii=False).encode())

    def read_json(self, limit=8192):
        """Decode a JSON object body. None when the body is unusable."""
        try:
            size = int(self.headers.get("Content-Length","0"))
        except ValueError:
            return None
        if not 0 <= size <= limit:
            return None
        body = self.rfile.read(size)
        if len(body) != size:
            return None
        if not body:
            return {}
        try:
            value = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None
        return value if isinstance(value, dict) else None

    def authorized(self):
        """ADMIN_TOKEN is optional; when set, X-Admin-Token must match it."""
        token = os.environ.get("ADMIN_TOKEN")
        if not token:
            return True
        given = self.headers.get("X-Admin-Token") or ""
        return hmac.compare_digest(given.encode("utf-8"), token.encode("utf-8"))

    def search_query(self, query, source="web", log=False):
        """Answer one retrieval request and optionally record it."""
        text = " ".join(str(query or "").split())[:200]
        if not text:
            return self.send_json({"query":"","results":[]})
        results = kb.search(text)
        if log:
            top = results[0] if results else {}
            try:
                admin.log_query(text, top.get("id",""), top.get("type",""),
                                bool(results), source)
            except Exception:
                pass  # Statistics never block an answer.
        return self.send_json({"query":text, "results":results})

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in FILES:
            return self.reply(200, *FILES[path])
        if path == "/health":
            return self.send_json({"places":len(DATA["places"]),"faq":len(DATA["faq"]),
                                   "asr":"asr" in engines,"tts":"tts" in engines,
                                   "kb":kb.count(),"db":admin.available(),
                                   "presence":presence_available()})
        if path == "/presence":
            # Read-only passthrough: the sensor writes atomically, so no lock here.
            return self.send_json(presence_state())
        if path == "/catalog":
            return self.send_json(kb.catalog())
        if path == "/search":
            query = (parse_qs(urlsplit(self.path).query).get("q") or [""])[0]
            return self.search_query(query)
        if path == "/admin/api/stats":
            if not self.authorized():
                return self.reply(403)
            try:
                return self.send_json({"overview":admin.stats_overview(),
                                       "top":admin.stats_top_queries(10),
                                       "hourly":admin.stats_hourly(),
                                       "recent":admin.stats_recent(20)})
            except Exception:
                return self.reply(503)
        if path == "/admin/api/kb":
            if not self.authorized():
                return self.reply(403)
            try:
                return self.send_json({"items":admin.kb_list()})
            except Exception:
                return self.reply(503)
        if path.startswith("/voice/") and path[7:] in PHRASES:
            if "tts" not in engines or not tts_lock.acquire(timeout=5):
                return self.reply(503)
            try:
                wav = render(path[7:])
            except Exception:
                return self.reply(503)
            finally:
                tts_lock.release()
            return self.reply(200, "audio/wav", wav)
        self.reply(404)

    def do_POST(self):
        path = urlsplit(self.path).path
        if path in ("/board-mic/start","/board-mic/stop","/board-mic/cancel"):
            return board_mic.handle(self, engines, asr_lock)
        if path == "/search":
            payload = self.read_json(4096)
            if payload is None:
                return self.reply(400)
            return self.search_query(payload.get("q",""),
                                     str(payload.get("source") or "web"), True)
        if path == "/admin/api/kb":
            if not self.authorized():
                return self.reply(403)
            payload = self.read_json(4096)
            if payload is None:
                return self.reply(400)
            item_id = str(payload.get("id") or "").strip()[:48]
            kind = str(payload.get("type") or "").strip()
            fields = payload.get("payload")
            if not item_id or kind not in kb.FIELDS or not isinstance(fields, dict):
                return self.reply(400)
            clean = kb.clean_payload(kind, fields)
            if not clean.get("name" if kind == "place" else "title"):
                return self.reply(400)
            try:
                admin.kb_upsert(item_id, kind, clean)
                kb.apply_overrides(admin.load_overrides())
            except Exception:
                return self.reply(503)
            return self.send_json({"ok":True})
        if path != "/listen":
            return self.reply(404)
        port = self.server.server_port
        local = {f"http://localhost:{port}",f"http://127.0.0.1:{port}"}
        if self.client_address[0] != "127.0.0.1" or self.headers.get("Origin") not in local:
            return self.reply(403)
        try:
            size = int(self.headers.get("Content-Length","0"))
        except ValueError:
            size = 0
        if self.headers.get("Content-Type") != "audio/pcm" or not 0<size<=288000 or size%2:
            return self.reply(400)
        pcm = self.rfile.read(size)
        if len(pcm)!=size:
            return self.reply(400)
        if "asr" not in engines or not asr_lock.acquire(False):
            return self.reply(503)
        try:
            text = engines["asr"].decode(pcm)
        except Exception:
            return self.reply(503)
        finally:
            asr_lock.release()
        self.send_json({"text":text})

    def do_DELETE(self):
        prefix = "/admin/api/kb/"
        path = urlsplit(self.path).path
        if not path.startswith(prefix):
            return self.reply(404)
        if not self.authorized():
            return self.reply(403)
        item_id = unquote(path[len(prefix):])[:48]
        if not item_id or "/" in item_id:
            return self.reply(404)
        try:
            admin.kb_delete(item_id)
            kb.apply_overrides(admin.load_overrides())
        except Exception:
            return self.reply(503)
        return self.send_json({"ok":True})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--bind",default="127.0.0.1")
    parser.add_argument("--port",type=int,default=8088)
    args = parser.parse_args()
    httpd = ThreadingHTTPServer((args.bind,args.port), Handler)
    if speech.ROOT.exists():
        Thread(target=setup,daemon=True).start()
    print(f"Orange Hall on {args.bind}:{args.port}", flush=True)
    httpd.serve_forever()

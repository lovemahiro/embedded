"""Orange Hall local server for a trusted classroom network. Python 3.10+."""
import argparse
from functools import lru_cache
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
from threading import Lock, Thread
import time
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


# --- Local language model ---------------------------------------------------
# The desk asks qwen3:8b for a spoken answer. The model runs under Ollama on
# the demonstration laptop, which the board reaches through a reverse SSH
# tunnel terminating on 127.0.0.1:11434: nothing leaves the classroom network,
# and only the question text is sent. Every call here is optional - the desk
# must keep answering from kb.py alone when the tunnel is down.
LLM_URL = os.environ.get("ORANGE_HALL_LLM", "http://127.0.0.1:11434").rstrip("/")
LLM_MODEL = os.environ.get("ORANGE_HALL_LLM_MODEL", "qwen3:8b")
LLM_CHAT_PATH = "/api/chat"
LLM_TAGS_PATH = "/api/tags"
LLM_CONNECT_TIMEOUT = 3.0   # a missing tunnel is known in milliseconds
try:
    LLM_TIMEOUT = float(os.environ.get("ORANGE_HALL_LLM_TIMEOUT", "60"))
except ValueError:
    LLM_TIMEOUT = 60.0      # read timeout once the model is generating
LLM_PROBE_TIMEOUT = 2.0     # /health must stay fast, so the probe is short
LLM_PROBE_TTL = 30.0        # ... and its result is reused for half a minute
LLM_LOCK_WAIT = 70.0        # a second question may queue behind one generation
LLM_MAX_TOKENS = 140        # about 60 Chinese characters, measured on device
LLM_ANSWER_LIMIT = 160      # hard stop: a runaway reply cannot fill the desk
# Grounded, spoken, undecorated: the reply is shown in the chat bubble and can
# be read aloud, so lists and markdown notation would read like a form.
LLM_SYSTEM = ("你是校园服务大厅的助手小橙。只根据给出的资料回答，资料里没有的内容就回答"
              "“这个我不太清楚，可以到服务台问问”。回答不超过 60 字，口语化，"
              "不要分点，不要用 1234，不要 markdown，不要重复问题。")

llm_lock = Lock()               # one 8B generation at a time
llm_probe_lock = Lock()
_llm_probe = {"ok": False, "at": -1e9}


class LlmEmpty(Exception):
    """The model answered without any text, e.g. it spent the budget thinking."""


class LlmStatus(Exception):
    """The model service answered with a non-200 status."""


def elapsed_ms(started):
    """Whole milliseconds since a time.monotonic() reading."""
    return int(round((time.monotonic() - started) * 1000))


def llm_endpoint(path):
    """Split ORANGE_HALL_LLM into host, port and a full request path."""
    parts = urlsplit(LLM_URL)
    return parts.hostname or "127.0.0.1", parts.port or 80, (parts.path or "").rstrip("/") + path


def llm_prompt(question, results):
    """Fold the retrieved entries into one user message for the model.

    Only the top three entries are used: the whole catalog would push the
    prompt past usefulness and invite the model to blend unrelated offices.
    """
    lines = []
    for result in results:
        body = " ".join(str(result.get("text") or "").split())[:220]
        lines.append("%s %s" % (result.get("title") or result.get("id") or "", body))
    return "资料：\n" + "\n".join(lines) + "\n问题：" + question


def llm_chat(messages, num_predict=LLM_MAX_TOKENS):
    """POST one non-streaming chat request and return the decoded reply.

    ``think`` must stay false. With thinking enabled qwen3 spends the entire
    token budget in ``message.thinking`` and ``message.content`` comes back
    empty, which measured 120 tokens of nothing at a service desk. Connect and
    read use different timeouts: ``urlopen`` would apply one limit to both.
    """
    host, port, path = llm_endpoint(LLM_CHAT_PATH)
    body = json.dumps({"model": LLM_MODEL, "stream": False, "think": False,
                       "keep_alive": "30m",
                       "options": {"temperature": 0.3, "num_predict": int(num_predict)},
                       "messages": messages}, ensure_ascii=False).encode("utf-8")
    connection = http.client.HTTPConnection(host, port, timeout=LLM_CONNECT_TIMEOUT)
    try:
        connection.connect()
        if connection.sock is not None:
            connection.sock.settimeout(LLM_TIMEOUT)
        connection.request("POST", path, body=body,
                           headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        raw = response.read(1 << 20)
        status = response.status
    finally:
        connection.close()
    if status != 200:
        raise LlmStatus("model service replied %d" % status)
    value = json.loads(raw.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("model reply is not an object")
    return value


def llm_answer(question, results):
    """One grounded answer for the question. Raises on every failure."""
    reply = llm_chat([{"role": "system", "content": LLM_SYSTEM},
                      {"role": "user", "content": llm_prompt(question, results)}])
    message = reply.get("message")
    text = " ".join(str(message.get("content") or "").split()) if isinstance(message, dict) else ""
    if not text:
        raise LlmEmpty("model reply has no content")
    if len(text) > LLM_ANSWER_LIMIT:
        text = text[:LLM_ANSWER_LIMIT].rstrip("，,。.、；; ") + "…"
    return text


def llm_reason(error):
    """Short machine-friendly reason attached to a degraded answer."""
    if isinstance(error, LlmEmpty):
        return "empty"
    if isinstance(error, LlmStatus):
        return "model-error"
    if isinstance(error, (TimeoutError, socket.timeout)):
        return "timeout"
    if isinstance(error, ConnectionError):
        return "unreachable"
    if isinstance(error, (http.client.HTTPException, ValueError, UnicodeDecodeError)):
        return "bad-reply"
    return type(error).__name__.lower()[:32]


def llm_ready():
    """True while the local model service answers /api/tags, cached for 30 s."""
    now = time.monotonic()
    with llm_probe_lock:
        if now - _llm_probe["at"] < LLM_PROBE_TTL:
            return _llm_probe["ok"]
    host, port, path = llm_endpoint(LLM_TAGS_PATH)
    ok, connection = False, None
    try:
        connection = http.client.HTTPConnection(host, port, timeout=LLM_PROBE_TIMEOUT)
        connection.request("GET", path)
        ok = connection.getresponse().status == 200
    except Exception:
        ok = False    # a dead tunnel is an answer, not a failure
    finally:
        if connection is not None:
            connection.close()
    with llm_probe_lock:
        _llm_probe.update(ok=ok, at=now)
    return ok


def warm_model():
    """Load the model before the first visitor arrives. Failures stay silent."""
    time.sleep(3.0)
    if not llm_lock.acquire(timeout=20.0):
        return
    try:
        llm_chat([{"role": "user", "content": "你好"}], num_predict=1)
    except Exception:
        pass    # the desk works without the model; no stack trace on the console
    finally:
        llm_lock.release()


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

    def record(self, text, top, answered, log):
        """Write one statistics row. Statistics never block an answer."""
        if not log:
            return
        try:
            admin.log_query(text, top.get("id", ""), top.get("type", ""), answered, "llm")
        except Exception:
            pass

    def ask(self, query, log=False):
        """Answer one question from the retrieved entries, with a way back.

        Retrieval is the floor: without a hit the model is never called, since
        a fifty entry catalog cannot ground an unrelated question and an
        invented answer at a service desk is worse than none. Every other
        outcome - empty question, busy lock, dead tunnel, slow model, empty
        reply - returns the same degraded shape with HTTP 200, so the front
        desk keeps working exactly as it does without a model. ``source`` in
        the request body is accepted for future use; rows are always labelled
        ``llm`` so the board can tell model traffic apart.
        """
        text = " ".join(str(query or "").split())[:200]
        if not text:
            return self.send_json({"answer":None, "sources":[], "mode":"empty"})
        results = kb.search(text, 3)
        top = results[0] if results else {}
        sources = [{"id":r["id"], "type":r["type"], "title":r["title"]} for r in results]
        if not results:
            self.record(text, top, False, log)
            return self.send_json({"answer":None, "sources":[], "mode":"no-match"})
        # Timing starts before the lock, so ``ms`` covers what the visitor
        # actually waited for, queue included.
        started = time.monotonic()
        if not llm_lock.acquire(timeout=LLM_LOCK_WAIT):
            # Two 8B generations on one machine only halve each other's speed,
            # so the second question is told to come back instead of queuing.
            self.record(text, top, False, log)
            return self.send_json({"answer":None, "sources":sources, "mode":"busy",
                                   "ms":elapsed_ms(started)})
        try:
            answer = llm_answer(text, results)
        except Exception as error:
            self.record(text, top, False, log)
            return self.send_json({"answer":None, "sources":sources,
                                   "mode":"fallback", "error":llm_reason(error),
                                   "ms":elapsed_ms(started)})
        finally:
            llm_lock.release()
        self.record(text, top, True, log)
        return self.send_json({"answer":answer, "sources":sources, "mode":"llm",
                               "model":LLM_MODEL, "ms":elapsed_ms(started)})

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
                                   "presence":presence_available(),
                                   "llm":llm_ready()})
        if path == "/presence":
            # Read-only passthrough: the sensor writes atomically, so no lock here.
            return self.send_json(presence_state())
        if path == "/catalog":
            return self.send_json(kb.catalog())
        if path == "/search":
            query = (parse_qs(urlsplit(self.path).query).get("q") or [""])[0]
            return self.search_query(query)
        if path == "/ask":
            # Read-only twin of POST /ask for manual testing; it is not logged,
            # the same way GET /search is not logged.
            query = (parse_qs(urlsplit(self.path).query).get("q") or [""])[0]
            return self.ask(query)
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
        if path == "/ask":
            payload = self.read_json(4096)
            if payload is None:
                return self.reply(400)
            return self.ask(payload.get("q",""), True)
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
    # Pull the model into memory now, so the first visitor does not pay the
    # measured 12.28 s cold load. Silent whenever the tunnel is down.
    Thread(target=warm_model,daemon=True).start()
    print(f"Orange Hall on {args.bind}:{args.port}", flush=True)
    httpd.serve_forever()

"""Orange Hall local server for a trusted classroom network. Python 3.10+."""
import argparse
from collections import OrderedDict
import re
import secrets
from functools import lru_cache
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import socket
from threading import Lock, Thread
import time
from urllib.parse import parse_qs, unquote, urlsplit
import accounts
import admin
import kb
import speech
import asr_plus
import board_mic
import tickets
import dialogue

PUBLIC = Path(__file__).resolve().parent/"public"
PRESENCE = Path(os.environ.get("ORANGE_HALL_PRESENCE")
                or Path.home()/".local/share/orange-hall"/"presence.json")
TYPES = {".html":"text/html; charset=utf-8", ".css":"text/css; charset=utf-8",
         ".js":"text/javascript; charset=utf-8", ".svg":"image/svg+xml",
         ".json":"application/json; charset=utf-8"}
SESSION_COOKIE = "hall_session"
FILES = {"/"+p.name:(TYPES[p.suffix],p.read_bytes()) for p in PUBLIC.iterdir()
         if p.suffix in TYPES and p.is_file() and not p.is_symlink()}
DATA = json.loads(FILES["/hall.json"][1])
catalog = json.dumps(DATA, ensure_ascii=False).replace("<",r"\u003c").encode()
mime, page = FILES["/index.html"]
FILES["/"] = FILES["/index.html"] = (mime, page.replace(b'id="catalog">{}', b'id="catalog">'+catalog))
PHRASES = speech.phrases(DATA)
PHRASES.update({v["voice"]: v["text"] for v in dialogue.PROMPTS.values()})
# Preserve conditions, paid-service instructions and privacy notices verbatim.
VERBATIM = {f"Q{i:02d}" for i, item in enumerate(DATA["faq"], 1) if item.get("verbatim")}
ASKS_MATERIALS = re.compile(r"材料|带什么|带啥|带哪些|需要什么|哪些证件|准备什么")
engines = {}
tts_lock, asr_lock = Lock(), Lock()

# Search index and question statistics. A missing database must not stop the desk.
try:
    admin.init()
    accounts.init()
except Exception as ex:
    print("database", type(ex).__name__, "unavailable", flush=True)
kb.build(DATA)
try:
    kb.apply_overrides(admin.load_overrides())
except Exception as ex:
    print("overrides", type(ex).__name__, "unavailable", flush=True)


# --- Guided flows (public/flows.json) ---------------------------------------
# A guided flow is an optional layer on top of the catalog. An unusable file
# costs only the guided walk: the desk answers, draws its map and logs exactly
# as it does without one, so nothing here may raise.
FLOW_ACTIONS = ("enter", "advance", "back", "finish", "exit")


def field(value, limit):
    """One single-line, trimmed, bounded string field."""
    return " ".join(str(value or "").split())[:limit]


def clean_step(step, position):
    """One validated step, or None when the entry is unusable."""
    if not isinstance(step, dict):
        return None
    materials = step.get("materials")
    if not isinstance(materials, list):
        materials = []
    cleaned = [field(item, 60) for item in materials]
    return {"n": position,
            "title": field(step.get("title"), 60),
            "detail": field(step.get("detail"), 400),
            "materials": [item for item in cleaned if item],
            "place": field(step.get("place"), 12) or None,
            "tip": field(step.get("tip"), 200)}


def clean_flow(item):
    """One validated flow, or None when a required field is unusable."""
    if not isinstance(item, dict):
        return None
    flow_id = field(item.get("id"), 48)
    if not flow_id or "/" in flow_id:
        return None
    raw = item.get("steps")
    if not isinstance(raw, list) or not raw:
        return None
    steps = []
    for position, step in enumerate(raw, 1):
        cleaned = clean_step(step, position)
        if cleaned is None or not cleaned["title"]:
            return None
        steps.append(cleaned)
    words = item.get("keywords")
    if not isinstance(words, list):
        words = []
    return {"id": flow_id,
            "title": field(item.get("title"), 60),
            "summary": field(item.get("summary"), 200),
            "place": field(item.get("place"), 12) or None,
            "keywords": [word for word in (field(w, 32) for w in words) if word],
            "notice": field(item.get("notice"), 240),
            "steps": steps}


def load_flows():
    """Read and validate public/flows.json into (ordered list, id index).

    A document that is missing, unreadable, not a list of steps, or carries a
    duplicate id yields no flows at all: half a guided walk would be worse than
    none, and one diagnostic line says why.
    """
    try:
        document = json.loads(FILES["/flows.json"][1].decode("utf-8"))
    except KeyError:
        print("flows unavailable: public/flows.json missing", flush=True)
        return [], {}
    except (UnicodeDecodeError, ValueError) as ex:
        print("flows", type(ex).__name__, "unavailable", flush=True)
        return [], {}
    items = document.get("flows") if isinstance(document, dict) else None
    if not isinstance(items, list) or not items:
        print("flows malformed: \"flows\" list missing", flush=True)
        return [], {}
    flows, index = [], {}
    for item in items:
        flow = clean_flow(item)
        if flow is None:
            print("flows malformed: unusable flow entry", flush=True)
            return [], {}
        if flow["id"] in index:
            print("flows malformed: duplicate id", flow["id"], flush=True)
            return [], {}
        index[flow["id"]] = flow
        flows.append(flow)
    return flows, index


FLOWS, FLOW_INDEX = load_flows()
FLOW_LIST = [{"id": flow["id"], "title": flow["title"], "summary": flow["summary"],
              "step_count": len(flow["steps"])} for flow in FLOWS]
FLOW_STEPS = {flow["id"]: len(flow["steps"]) for flow in FLOWS}


def setup():
    for name, factory in [("asr", speech.Recognizer), ("tts", speech.Voice),
                          ("captions", asr_plus.Captions),
                          ("terms", lambda: asr_plus.CampusTerms(DATA)),
                          ("final", lambda: asr_plus.Final(os.getenv("ORANGE_HALL_ASR", "sensevoice")))]:
        try:
            engines[name] = factory()
        except Exception as ex:
            print(name, type(ex).__name__, "unavailable", flush=True)


@lru_cache(maxsize=12)
def render(key):
    return engines["tts"].encode(PHRASES[key])


# Only the server issues speech keys. Do not expose arbitrary TTS input or
# retain visitor questions. Bound the lifetime and number of generated texts.
spoken = OrderedDict()
spoken_lock = Lock()


def answer_voice(text=None, key=None):
    with spoken_lock:
        now = time.monotonic()
        while spoken and next(iter(spoken.values()))[0] < now:
            spoken.popitem(last=False)
        if key is not None:
            return spoken.get(key, (0, None))[1]
        key = "reply-" + secrets.token_urlsafe(18)
        spoken[key] = (now + 300, text)
        if len(spoken) > 64:
            spoken.popitem(last=False)
        return key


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
# Keep the existing Ollama tunnel as a selectable backend. Draft extraction
# is confined to the explicitly configured board-local llama.cpp service.
LOCAL_CPP = os.getenv("ORANGE_HALL_LLM_BACKEND") == "llama.cpp"
LLM_URL = os.environ.get("ORANGE_HALL_LLM", "http://127.0.0.1:11434").rstrip("/")
LLM_MODEL = os.environ.get("ORANGE_HALL_LLM_MODEL", "qwen3:8b")
LLM_CHAT_PATH = "/v1/chat/completions" if LOCAL_CPP else "/api/chat"
LLM_TAGS_PATH = "/health" if LOCAL_CPP else "/api/tags"
LLM_CONNECT_TIMEOUT = 3.0   # a missing tunnel is known in milliseconds
try:
    LLM_TIMEOUT = float(os.environ.get("ORANGE_HALL_LLM_TIMEOUT", "60"))
except ValueError:
    LLM_TIMEOUT = 60.0      # read timeout once the model is generating
LLM_PROBE_TIMEOUT = 2.0     # /health must stay fast, so the probe is short
LLM_PROBE_TTL = 5.0 if LOCAL_CPP else 30.0
LLM_LOCK_WAIT = 0.4         # keep interactive requests behind at most a short wait
LLM_MAX_TOKENS = 140        # about 60 Chinese characters, measured on device
LLM_ANSWER_LIMIT = 160      # hard stop: a runaway reply cannot fill the desk
# Grounded, spoken, undecorated: the reply is shown in the chat bubble and can
# be read aloud, so lists and markdown notation would read like a form.
LLM_SYSTEM = ("你是武理校园助手小橙。只根据给出的资料回答，资料里没有的内容就回答"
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
    """Keep similar but unrelated procedures and alias lists out of the prompt."""
    faq = results[0]
    place = faq["place"]
    catalog = {e["id"]: e["fields"] for e in kb.items()}
    fields = catalog.get(faq["id"], {})
    office = catalog.get(place, {}).get("name", "")
    return (f"事项：{faq['title']}，服务类别：{office}。"
            f"办理说明：{fields.get('answer','')} 材料：{fields.get('needs','')}。"
            "保留办理平台、实际地点和关键步骤。不要编造窗口编号或路线。只在问材料时列出所需证件。"
            f"问题：{question}")


def llm_chat(messages, num_predict=LLM_MAX_TOKENS, *, structured=False):
    """POST one non-streaming chat request and return the decoded reply.

    ``think`` must stay false. With thinking enabled qwen3 spends the entire
    token budget in ``message.thinking`` and ``message.content`` comes back
    empty, which measured 120 tokens of nothing at a service desk. Connect and
    read use different timeouts: ``urlopen`` would apply one limit to both.
    """
    host, port, path = llm_endpoint(LLM_CHAT_PATH)
    payload = {"model": LLM_MODEL, "stream": False, "messages": messages}
    if LOCAL_CPP:
        payload.update(temperature=0, max_tokens=int(num_predict))
        if structured:
            payload["response_format"] = {"type": "json_object"}
    else:
        payload.update(think=False, keep_alive="30m",
                       options={"temperature": 0.0, "num_predict": int(num_predict)})
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    connection = http.client.HTTPConnection(host, port, timeout=LLM_CONNECT_TIMEOUT)
    try:
        connection.connect()
        if connection.sock is not None:
            connection.sock.settimeout(min(LLM_TIMEOUT, 14 if structured else 25))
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
    if LOCAL_CPP:
        choice = value["choices"][0]
        if not isinstance(choice, dict):
            raise ValueError("invalid completion")
        if choice.get("finish_reason") == "length" and num_predict != 1:
            raise LlmEmpty("incomplete reply")
        return {"message": choice["message"]}
    if value.get("done_reason") == "length" and num_predict != 1:
        raise LlmEmpty("incomplete reply")
    return value


def interpret_turn(prompt):
    if not LOCAL_CPP or llm_endpoint(LLM_CHAT_PATH)[0] != "127.0.0.1":
        return None
    if not llm_lock.acquire(False):
        return None
    try:
        reply = llm_chat([{"role": "user", "content": prompt}], 62, structured=True)
        return reply["message"]["content"]
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError,
            IndexError, LlmEmpty, LlmStatus):
        return None
    finally:
        llm_lock.release()


def llm_answer(question, results):
    """One grounded answer for the question. Raises on every failure."""
    prompt = llm_prompt(question, results)
    if LOCAL_CPP:
        # Keep the board prompt compact while retaining the service and its location.
        prompt = "仅据以下办事指南简述，60字以内，不添加猜测。"+prompt
        reply = llm_chat([{"role": "user", "content": prompt}])
    else:
        reply = llm_chat([{"role": "system", "content": LLM_SYSTEM},
                          {"role": "user", "content": prompt}])
    message = reply.get("message")
    text = " ".join(str(message.get("content") or "").split()) if isinstance(message, dict) else ""
    if not text:
        raise LlmEmpty("model reply has no content")
    if len(text) > LLM_ANSWER_LIMIT or "<think" in text.lower() or "</think>" in text.lower():
        raise LlmEmpty("invalid summary")
    # Numeric details and web addresses must be traceable to the guide, not the question.
    source = next(e["fields"] for e in kb.items() if e["id"] == results[0]["id"])
    guide = " ".join(str(source.get(k, "")) for k in ("title", "answer", "needs"))
    for token in re.findall(r"[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+|\d+(?:[-:]\d+)*", text):
        if token not in guide:
            raise LlmEmpty("unverified detail")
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
    """Probe the configured local backend, caching readiness briefly."""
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
    if LOCAL_CPP:  # llama-server loads and warms its model at startup.
        return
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

    def reply(self, status, mime="text/plain", data=b"", headers=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Permissions-Policy", "camera=(), microphone=(self)")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        for name, value in (headers or ()):
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def send_json(self, val, headers=None):
        self.reply(200, "application/json", json.dumps(val,ensure_ascii=False).encode(), headers)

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

    def send_error_json(self, status, message):
        self.reply(status, "application/json",
                   json.dumps({"ok": False, "error": message}, ensure_ascii=False).encode())

    def redirect(self, location):
        self.reply(302, "text/plain", b"", [("Location", location)])

    def session_token(self):
        raw = self.headers.get("Cookie") or ""
        if not raw:
            return ""
        jar = SimpleCookie()
        try:
            jar.load(raw)
        except Exception:
            return ""
        morsel = jar.get(SESSION_COOKIE)
        return morsel.value if morsel else ""

    def session_cookie(self, token, clear=False):
        if clear:
            return ("Set-Cookie", f"{SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0")
        return ("Set-Cookie",
                f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax;"
                f" Max-Age={accounts.SESSION_DAYS * 86400}")

    def current_user(self):
        token = self.session_token()
        return accounts.session_user(token) if token else None

    def token_matches(self):
        token = os.environ.get("ADMIN_TOKEN")
        if not token:
            return False
        given = self.headers.get("X-Admin-Token") or ""
        return hmac.compare_digest(given.encode("utf-8"), token.encode("utf-8"))

    def authorized(self):
        """ADMIN_TOKEN header (when configured) or an active account session."""
        if self.token_matches():
            return True
        return bool(self.current_user())

    def is_admin(self):
        """ADMIN_TOKEN token mode or an account whose role is administrator."""
        if self.token_matches():
            return True
        user = self.current_user()
        return bool(user and user.get("role") == "admin")

    def same_origin(self):
        """Reject cross-site browser writes; non-browser clients omit Origin."""
        origin = self.headers.get("Origin")
        if not origin:
            return True
        host = self.headers.get("Host") or ""
        return origin in (f"http://{host}", f"https://{host}")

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
        # A clicked guide already identifies the exact article, even when its
        # title is a location question that would boost an unrelated place.
        match = next((e for e in kb.items() if e["type"] == "faq"
                      and e["fields"]["title"] == text), None)
        results = ([{"id":match["id"], "type":"faq", "title":text,
                     "place":match["fields"]["place"]}] if match else kb.search(text, 3))
        top = results[0] if results else {}
        sources = [{"id":r["id"], "type":r["type"], "title":r["title"]} for r in results]
        if not results:
            self.record(text, top, False, log)
            return self.send_json({"answer":None, "sources":[], "mode":"no-match"})
        # The map owns directions; never invent a route from a list of aliases.
        route = top["type"] == "place" and (
            re.search(r"怎么走|路线|怎么去|位置|导航|在哪[里儿]?[？?]?$", text)
            or text.upper() in (top["id"], top["title"]))
        # When an FAQ is available, avoid blending materials from unrelated
        # runners-up. Prefer the FAQ belonging to the winning window.
        faq = next((r for r in results if r["type"] == "faq" and
                    (top["type"] == "faq" or r["place"] == top["id"])), None)
        if faq and not route:
            results = [faq]
            top = faq
            sources = [r for r in sources if r["id"] == faq["id"]]
        elif top["type"] == "place":
            self.record(text, top, True, log)
            return self.send_json({"mode":"route", "answer":top["title"],
                                   "sources":sources[:1]})
        # Do not let paraphrasing remove an exception or add a document.
        materials = ASKS_MATERIALS.search(text)
        if top["id"] in VERBATIM or materials:
            fields = next((e["fields"] for e in kb.items() if e["id"] == top["id"]), {})
            answer = fields.get("answer", "")
            if materials and fields.get("needs"):
                answer = "所需材料：" + fields["needs"] + "。" + answer
            if answer:
                self.record(text, top, True, log)
                return self.send_json({"mode":"catalog", "answer":answer, "sources":sources})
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
                               "model":LLM_MODEL, "voice":answer_voice(answer), "ms":elapsed_ms(started)})

    def flow_event(self, flow_id):
        """Record one guided flow step for the dashboard.

        Only ``flow_id``, ``step`` and ``action`` are stored: the body carries
        nothing else and nothing else is read. A malformed request is a 400 so
        the front end can tell a real failure from a statistics hiccup, but a
        failed write still answers ``ok``: statistics never block a visitor.
        """
        flow = FLOW_INDEX.get(flow_id)
        payload = self.read_json(1024)
        if payload is None or flow is None:
            return self.reply(400)
        step = payload.get("step")
        action = payload.get("action")
        count = len(flow["steps"])
        if not isinstance(step, int) or isinstance(step, bool) or not 1 <= step <= count:
            return self.reply(400)
        if action not in FLOW_ACTIONS:
            return self.reply(400)
        try:
            admin.log_flow(flow["id"], step, action)
        except Exception:
            pass    # Statistics never block the visitor.
        return self.send_json({"ok":True})


    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/admin.html":
            # With ADMIN_TOKEN configured the page keeps its legacy passphrase
            # prompt; otherwise a signed-in account is required.
            if not os.environ.get("ADMIN_TOKEN") and not self.current_user():
                return self.redirect("/login.html")
        elif path == "/login.html" and self.current_user():
            return self.redirect("/admin.html")
        if path in FILES:
            return self.reply(200, *FILES[path])
        if path == "/auth/me":
            return self.send_json({"user": self.current_user(),
                                   "token_mode": bool(os.environ.get("ADMIN_TOKEN")),
                                   "needs_setup": not accounts.has_users()})
        if path == "/health":
            return self.send_json({"places":len(DATA["places"]),"faq":len(DATA["faq"]),
                                   "asr_engine":getattr(engines.get("final"),"name","vosk"),
                                   "captions":"captions" in engines,"campus_terms":"terms" in engines,
                                   "asr":"asr" in engines or "final" in engines,"tts":"tts" in engines,
                                   "kb":kb.count(),"db":admin.available(),
                                   "presence":presence_available(),
                                   "llm":llm_ready(),"llm_model":LLM_MODEL,"flows":len(FLOWS)})
        if path == "/presence":
            # Read-only passthrough: the sensor writes atomically, so no lock here.
            return self.send_json(presence_state())
        if path == "/catalog":
            return self.send_json(kb.catalog())
        if path == "/flow":
            # The list stays short: the front desk only needs a title to offer.
            return self.send_json({"flows":FLOW_LIST})
        if path.startswith("/flow/"):
            flow = FLOW_INDEX.get(unquote(path[6:]))
            if flow is None:
                return self.reply(404)
            return self.send_json(flow)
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
                overview = admin.stats_overview()
                top = admin.stats_top_queries(10)
                hourly = admin.stats_hourly()
                recent = admin.stats_recent(20)
            except Exception:
                return self.reply(503)
            try:
                flows = admin.flow_stats(FLOW_STEPS)
            except Exception:
                flows = {"flows":[]}  # the flow panel degrades on its own
            return self.send_json({"overview":overview, "top":top, "hourly":hourly,
                                   "recent":recent, "flows":flows})
        if path == "/admin/api/kb":
            if not self.authorized():
                return self.reply(403)
            try:
                return self.send_json({"items":admin.kb_list()})
            except Exception:
                return self.reply(503)
        if path == "/admin/api/users":
            if not self.is_admin():
                return self.reply(403)
            try:
                return self.send_json({"users": accounts.list_users()})
            except Exception:
                return self.reply(503)
        if path.startswith("/voice/"):
            key = path[7:]
            generated = answer_voice(key=key) if key.startswith("reply-") else None
            if not generated and key not in PHRASES:
                return self.reply(404)
            if "tts" not in engines or not tts_lock.acquire(timeout=5):
                return self.reply(503)
            try:
                wav = engines["tts"].encode(generated) if generated else render(key)
            except Exception:
                return self.reply(503)
            finally:
                tts_lock.release()
            return self.reply(200, "audio/wav", wav)
        self.reply(404)

    def do_POST(self):
        path = urlsplit(self.path).path
        if path in ("/auth/login", "/auth/register", "/auth/logout"):
            return self.handle_auth(path)
        if path == "/tickets/interpret":
            if not os.environ.get("ADMIN_TOKEN") and not accounts.has_users():
                return self.reply(503)
            if self.headers.get_content_type() != "application/json":
                return self.reply(415)
            try:
                return self.send_json(dialogue.interpret(self.read_json(4096) or {},
                                                         interpret_turn, tickets.CHOICES["故障类型"]))
            except ValueError:
                return self.reply(400)
        if path.startswith(("/tickets/", "/admin/api/tickets/")):
            return tickets.handle(self, path, kb.catalog())
        if path in ("/board-mic/start","/board-mic/stop","/board-mic/cancel"):
            return board_mic.handle(self, engines, asr_lock)
        if path == "/search":
            payload = self.read_json(4096)
            if payload is None:
                return self.reply(400)
            return self.search_query(payload.get("q",""),
                                     str(payload.get("source") or "web"), payload.get("preview") is not True)
        if path == "/ask":
            payload = self.read_json(4096)
            if payload is None:
                return self.reply(400)
            return self.ask(payload.get("q",""), True)
        if path.startswith("/flow/") and path.endswith("/event"):
            return self.flow_event(unquote(path[6:-6]))
        if path.startswith("/admin/api/users/"):
            if not self.same_origin() or not self.is_admin():
                return self.reply(403)
            try:
                user_id = int(path[len("/admin/api/users/"):])
            except ValueError:
                return self.reply(404)
            payload = self.read_json(4096)
            if payload is None:
                return self.reply(400)
            actor = self.current_user()
            try:
                updated = accounts.update_user(user_id, str(payload.get("action") or ""),
                                               actor["id"] if actor else None)
            except accounts.AuthError as error:
                return self.send_error_json(error.status, str(error))
            except Exception:
                return self.reply(503)
            return self.send_json({"ok": True, "user": updated})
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
        if path not in ("/listen","/listen/partial"):
            return self.reply(404)
        port = self.server.server_port
        local = {f"http://localhost:{port}",f"http://127.0.0.1:{port}"}
        # Only the explicitly configured private Serve origin may relay tablet audio.
        tablet = os.environ.get("ORANGE_HALL_TABLET_ORIGIN", "")
        if tablet.startswith("https://"):
            local.add(tablet)
        if self.client_address[0] != "127.0.0.1" or self.headers.get("Origin") not in local:
            return self.reply(403)
        try:
            size = int(self.headers.get("Content-Length","0"))
        except ValueError:
            size = 0
        if self.headers.get("Content-Type") != "audio/pcm" or not 0<size<=480000 or size%2:
            return self.reply(400)
        pcm = self.rfile.read(size)
        if len(pcm)!=size:
            return self.reply(400)
        key = self.headers.get("X-Utterance", "")
        captions = engines.get("captions")
        if path == "/listen/partial":
            if not re.fullmatch("[0-9a-f]{32}", key) or size > 128000:
                return self.reply(400)
            if not captions:
                return self.reply(503)
            try:
                partial = captions.feed(key, pcm)
            except Exception:
                return self.reply(503)
            return self.send_json({"text":engines["terms"].fix(partial) if "terms" in engines else partial})
        if captions and key:
            captions.discard(key)
        if not asr_lock.acquire(False):
            return self.reply(503)
        try:
            result = asr_plus.transcribe(engines, pcm)
        except Exception:
            return self.reply(503)
        finally:
            asr_lock.release()
        self.send_json(result)

    def handle_auth(self, path):
        """Registration, sign-in and sign-out. Cookies carry the session."""
        if not self.same_origin():
            return self.reply(403)
        if path == "/auth/logout":
            accounts.logout(self.session_token())
            return self.send_json({"ok": True}, [self.session_cookie("", clear=True)])
        payload = self.read_json(4096)
        if payload is None:
            return self.reply(400)
        try:
            if path == "/auth/register":
                result = accounts.register(payload.get("username"), payload.get("password"))
                if result["first"]:
                    # The first account is an active administrator: sign in at once.
                    return self.send_json(
                        {"ok": True, "user": result["user"], "redirect": "/admin.html"},
                        [self.session_cookie(result["token"])])
                return self.send_json({"ok": True, "user": result["user"], "pending": True})
            result = accounts.login(payload.get("username"), payload.get("password"))
            return self.send_json(
                {"ok": True, "user": result["user"], "redirect": "/admin.html"},
                [self.session_cookie(result["token"])])
        except accounts.AuthError as error:
            return self.send_error_json(error.status, str(error))
        except Exception:
            return self.reply(503)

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

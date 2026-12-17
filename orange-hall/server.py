"""Orange Hall local server for a trusted classroom network. Python 3.10+."""
import argparse
from collections import OrderedDict
from contextlib import closing
import csv
import io
import re
import secrets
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
import embed
import face_rec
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
FILES = {"/"+p.name:(TYPES[p.suffix],p.read_bytes()) for p in PUBLIC.iterdir()
         if p.suffix in TYPES and p.is_file() and not p.is_symlink()}
DATA = json.loads(FILES["/hall.json"][1])
catalog = json.dumps(DATA, ensure_ascii=False).replace("<",r"\u003c").encode()
mime, page = FILES["/index.html"]
FILES["/"] = FILES["/index.html"] = (mime, page.replace(b'id="catalog">{}', b'id="catalog">'+catalog))
PHRASES = speech.phrases(DATA)
PHRASES.update({v["voice"]: v["text"] for v in dialogue.PROMPTS.values()})
PHRASES.update({
    "greet-morning": "早上好！欢迎来到武理校园助手小橙，您可以直接说话咨询或点击屏幕办理业务。",
    "greet-noon": "中午好！欢迎来到武理校园助手小橙，查办事指南、找地点都可以问我。",
    "greet-afternoon": "下午好！欢迎来到武理校园助手小橙，您可以直接说话咨询或点击屏幕办理业务。",
    "greet-evening": "晚上好！欢迎来到武理校园助手小橙，查开放时间、办报修都可以找我。",
})
# Preserve conditions, paid-service instructions and privacy notices verbatim.
VERBATIM = {f"Q{i:02d}" for i, item in enumerate(DATA["faq"], 1) if item.get("verbatim")}
ASKS_MATERIALS = re.compile(r"材料|带什么|带啥|带哪些|需要什么|哪些证件|准备什么")
engines = {}
tts_lock, asr_lock = Lock(), Lock()

# Search index and question statistics. A missing database must not stop the desk.
try:
    admin.init()
except Exception as ex:
    print("database", type(ex).__name__, "unavailable", flush=True)
kb.build(DATA)
try:
    kb.load_offices(json.loads(FILES["/offices.json"][1].decode("utf-8")))
except Exception as ex:
    print("offices", type(ex).__name__, "unavailable", flush=True)
try:
    kb.apply_overrides(admin.load_overrides())
except Exception as ex:
    print("overrides", type(ex).__name__, "unavailable", flush=True)
try:
    kb.apply_office_overrides(admin.load_office_overrides())
except Exception as ex:
    print("office_overrides", type(ex).__name__, "unavailable", flush=True)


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
                          ("terms", lambda: asr_plus.CampusTerms(DATA, kb.offices_list())),
                          ("final", lambda: asr_plus.Final(os.getenv("ORANGE_HALL_ASR", "sensevoice")))]:
        try:
            engines[name] = factory()
        except Exception as ex:
            print(name, type(ex).__name__, "unavailable", flush=True)
    setup_embed()


def setup_embed():
    try:
        name = embed.INDEX.setup()
        if name:
            embed.INDEX.build(kb.corpus_for_embeddings())
            print("embed ready", name, flush=True)
    except Exception as ex:
        print("embed", type(ex).__name__, "unavailable", flush=True)


def rebuild_vectors_async():
    if not embed.INDEX.available():
        return
    Thread(target=lambda: embed.INDEX.build(kb.corpus_for_embeddings()), daemon=True).start()


def board_telemetry():
    """Read Linux SoC temperature and memory usage safely (empty dict off-Linux)."""
    info = {}
    temps = []
    try:
        for p in Path("/sys/class/thermal").glob("thermal_zone*/temp"):
            raw = p.read_text(encoding="utf-8").strip()
            val = float(raw)
            if val > 1000:
                val /= 1000.0
            if 5.0 <= val <= 120.0:
                temps.append(val)
        if temps:
            info["temp_c"] = round(max(temps), 1)
    except OSError:
        pass
    try:
        mem = {}
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] in ("MemTotal:", "MemAvailable:"):
                mem[parts[0][:-1]] = int(parts[1]) // 1024
        total = mem.get("MemTotal", 0)
        avail = mem.get("MemAvailable", 0)
        if total > 0:
            used = max(0, total - avail)
            info["mem_used_mb"] = used
            info["mem_total_mb"] = total
            info["mem_pct"] = round(used * 100.0 / total, 1)
    except OSError:
        pass
    return info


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


VISION_URL = os.environ.get("ORANGE_HALL_VISION_URL", "http://127.0.0.1:8089").rstrip("/")
_vision_status_lock = Lock()
_vision_status_cache = {"at": -1e9, "ok": False, "backend": ""}
_face_sessions_lock = Lock()
_face_sessions = {}
FACE_SESSION_TTL = 300.0


def issue_face_session(student):
    """Issue a short-lived in-memory kiosk token after live NPU/SFace verification."""
    tok = secrets.token_hex(12)
    now = time.monotonic()
    with _face_sessions_lock:
        expired = [k for k, (_, exp) in _face_sessions.items() if exp <= now]
        for k in expired:
            _face_sessions.pop(k, None)
        while len(_face_sessions) >= 64:
            _face_sessions.pop(next(iter(_face_sessions)), None)
        _face_sessions[tok] = (dict(student), now + FACE_SESSION_TTL)
    return tok


def resolve_face_session(token):
    """Return the verified student dict for an active face session token, or None."""
    if not isinstance(token, str) or not token:
        return None
    now = time.monotonic()
    with _face_sessions_lock:
        entry = _face_sessions.get(token)
        if not entry:
            return None
        stu, exp = entry
        if exp <= now:
            _face_sessions.pop(token, None)
            return None
        _face_sessions[token] = (stu, now + FACE_SESSION_TTL)
        return dict(stu)


def clear_face_session(token):
    if isinstance(token, str) and token:
        with _face_sessions_lock:
            _face_sessions.pop(token, None)


def identify_live_student(frame_token=""):
    """Run live Orange Pi camera face recognition against enrolled students."""
    students = admin.student_list(include_embedding=True)
    if not students:
        return {"matched": False, "found": False,
                "message": "测试学生人脸库为空，请先在运营看板录入测试人脸。"}
    req_body = {"frame_token": str(frame_token)[:32]} if frame_token else {}
    try:
        status, res = vision_request("/face/embed", req_body, timeout=10.0)
    except Exception:
        return {"matched": False, "found": False,
                "message": "香橙派视觉服务未就绪，请检查 presence 服务与摄像头。"}
    if status != 200 or not res.get("found"):
        return {"matched": False, "found": False,
                "message": res.get("error") or "未检测到清晰正脸，请面向香橙派摄像头再试。"}
    stu, sim = face_rec.best_match(res.get("embedding") or [], students)
    if stu is None:
        return {
            "matched": False, "found": True, "similarity": sim,
            "backend": res.get("backend", ""), "npu_ms": res.get("npu_ms", 0),
            "face_ms": res.get("face_ms", 0),
            "message": f"未匹配到已录入测试学生（最高相似度 {int(round(sim * 100))}%），请调整正脸光线或在后台录入。",
        }
    public_stu = {k: stu[k] for k in ("student_no", "name", "dorm", "college", "phone")}
    return {
        "matched": True, "found": True, "similarity": sim,
        "student": public_stu, "face_token": issue_face_session(public_stu),
        "backend": res.get("backend", ""), "npu_ms": res.get("npu_ms", 0),
        "face_ms": res.get("face_ms", 0),
    }


def export_tickets_csv():
    """Export all tickets as UTF-8 BOM CSV for direct Excel download."""
    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow(["工单编号", "业务类型", "当前状态", "关联学号", "刷脸核验", "表单详情", "提交时间", "最新时间", "最新意见"])
    with closing(admin._connect()) as db:
        rows = db.execute("SELECT id, kind, fields, state, history, student_no FROM tickets ORDER BY id DESC").fetchall()
    for row in rows:
        fields = json.loads(row["fields"] or "{}")
        history = json.loads(row["history"] or "[]")
        face_tag = fields.get("刷脸核验", "")
        detail = "；".join(f"{k}:{v}" for k, v in fields.items() if k != "刷脸核验")
        first_ts = history[0][0] if history else ""
        last_ts = history[-1][0] if history else ""
        last_note = history[-1][2] if history else ""
        writer.writerow([f"#{row['id']}", row["kind"], row["state"], row["student_no"] or "",
                         face_tag, detail, first_ts, last_ts, last_note])
    return buf.getvalue().encode("utf-8")


def vision_request(path, payload=None, timeout=8.0):
    """Talk to the local presence.py vision IPC process (never touches /dev/video0 directly)."""
    parts = urlsplit(VISION_URL)
    host = parts.hostname or "127.0.0.1"
    port = parts.port or 8089
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        if payload is None:
            conn.request("GET", path)
        else:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            conn.request("POST", path, body=body, headers={"Content-Type": "application/json"})
        res = conn.getresponse()
        raw = res.read(1 << 20)
        return res.status, json.loads(raw.decode("utf-8"))
    finally:
        conn.close()


def presence_available():
    """True only while the sensor runs and its camera delivers frames."""
    return presence_state().get("available") is True


def share_url(server_addr):
    """Best reachable origin for phone QR codes, or '' when loopback-only."""
    for env in ("ORANGE_HALL_PUBLIC_URL", "ORANGE_HALL_TABLET_ORIGIN"):
        val = (os.environ.get(env) or "").strip().rstrip("/")
        if val.startswith(("http://", "https://")):
            return val
    bind_host, port = server_addr[0], server_addr[1]
    if bind_host in ("127.0.0.1", "localhost", "::1"):
        return ""
    host = bind_host
    if bind_host in ("0.0.0.0", "", "::"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("10.255.255.255", 1))
                host = s.getsockname()[0]
        except OSError:
            return ""
    return f"http://{host}:{port}" if host and not host.startswith("127.") else ""


# --- Local / OpenAI-compatible language model --------------------------------
# Supports Ollama (default, e.g. PC Qwen3-8B tunnel), board-local llama.cpp
# (Qwen3-1.7B), or optional OpenAI-compatible API (ORANGE_HALL_LLM_BACKEND=openai).
LLM_BACKEND = os.getenv("ORANGE_HALL_LLM_BACKEND", "ollama").strip().lower()
LOCAL_CPP = LLM_BACKEND == "llama.cpp"
OPENAI_API = LLM_BACKEND == "openai"
LLM_URL = os.environ.get("ORANGE_HALL_LLM", "http://127.0.0.1:11434").rstrip("/")
LLM_MODEL = os.environ.get("ORANGE_HALL_LLM_MODEL", "qwen3:8b")
LLM_API_KEY = os.environ.get("ORANGE_HALL_LLM_API_KEY", "").strip()
LLM_FALLBACK_URL = os.environ.get("ORANGE_HALL_LLM_FALLBACK", "").strip().rstrip("/")
LLM_FALLBACK_MODEL = os.environ.get("ORANGE_HALL_LLM_FALLBACK_MODEL", "qwen.gguf")
LLM_CHAT_PATH = "/v1/chat/completions" if (LOCAL_CPP or OPENAI_API) else "/api/chat"
LLM_TAGS_PATH = "/health" if LOCAL_CPP else ("/v1/models" if OPENAI_API else "/api/tags")
LLM_CONNECT_TIMEOUT = 3.0   # a missing tunnel is known in milliseconds
try:
    LLM_TIMEOUT = float(os.environ.get("ORANGE_HALL_LLM_TIMEOUT", "60"))
except ValueError:
    LLM_TIMEOUT = 60.0      # read timeout once the model is generating
LLM_PROBE_TIMEOUT = 2.0     # /health must stay fast, so the probe is short
LLM_PROBE_TTL = 5.0 if LOCAL_CPP else 30.0
LLM_LOCK_WAIT = 0.4         # keep interactive requests behind at most a short wait
LLM_MAX_TOKENS = 340        # supports complete building-level multi-office summaries
LLM_ANSWER_LIMIT = 460      # hard stop: a runaway reply cannot fill the desk
LLM_SYSTEM = ("你是武汉理工大学校园智能前台助手小橙。请严格根据给出的多条本地校园资料作答，"
              "若问整栋楼的办事处，请按楼层顺序列全资料中的主要办事处与楼层房号；若问具体业务，请说清办理方式、地点、材料与公开电话。"
              "资料里没有的事实严禁编造；回答简洁清晰，控制在 240 字以内，不要使用 markdown 符号。")
LLM_SOFT_SYSTEM = ("你是武汉理工大学校园前台助手小橙。当前本地知识库未收录该问题的具体细则。"
                   "你必须先明确说明“本地资料暂未收录具体细则”，然后结合提问的具体场景给出针对性的对口部门与务实准备建议"
                   "（例如体测免测找体育部与校医院开诊断证明、实验室门禁找导师与学院实验中心、学生社团关注校团委与社团招新、科研联系学院官网导师），"
                   "不要千篇一律只说找辅导员。严禁编造任何电话号码、房间号、网址或收费标准；不超过 130 字，不用 markdown。")
FOLLOWUP_RE = re.compile(r"它|这个|那个|那里|那儿|这儿|这里|刚才|上面|该部门|该办事处|那请问|那几点|那电话|那怎么|要带什么|需要什么材料|在几楼|几点上班|几点开门|电话多少|电话是多少")
CAMPUS_TOPIC = re.compile(
    r"武理|理工|校园|学校|学院|教务|选课|学分|挂科|补考|缓考|重修|论文|答辩|查重|毕设|毕业|保研|考研|"
    r"导师|实验|实验室|门禁|社团|竞赛|大创|奖学金|助学金|评优|综测|体测|四六级|军训|宿舍|寝室|宿管|"
    r"澡堂|快递|打印|证明|盖章|户口|医保|校医院|图书馆|食堂|立德楼|鉴主|鉴湖|马房山|南湖|余家头|办事处|窗口|部门"
)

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


def llm_endpoint(path, base_url=None):
    """Split base URL into scheme, host, port and a full request path."""
    parts = urlsplit(base_url or LLM_URL)
    scheme = (parts.scheme or "http").lower()
    default_port = 443 if scheme == "https" else 80
    return scheme, parts.hostname or "127.0.0.1", parts.port or default_port, (parts.path or "").rstrip("/") + path


def llm_prompt(question, results, contexts=None):
    """Build multi-document grounded prompt from primary result and related offices."""
    blocks = []
    if contexts:
        limit = 10 if len(contexts) > 6 else 6
        for idx, ctx in enumerate(contexts[:limit], 1):
            blocks.append(f"[{idx}] {ctx['summary']}")
    elif results:
        faq = results[0]
        place = faq["place"]
        catalog = {e["id"]: e["fields"] for e in kb.items()}
        fields = catalog.get(faq["id"], {})
        office = catalog.get(place, {}).get("name", "")
        blocks.append(
            f"[1] 事项：{faq['title']}，服务类别：{office}。"
            f"办理说明：{fields.get('answer','')} 材料：{fields.get('needs','')}。"
        )
    joined = "\n".join(blocks)
    return (f"参考资料：\n{joined}\n"
            "要求：结合以上资料准确回答，保留平台网址、楼栋楼层和关键步骤，不要编造未提及的电话或房号。"
            f"\n问题：{question}")


def _resolve_retrieval_query(text, history):
    """Carry over the previous turn's subject when the visitor asks a pronoun follow-up."""
    if not history or not isinstance(history, list):
        return text, False
    if not FOLLOWUP_RE.search(text):
        return text, False
    for turn in reversed(history[-3:]):
        if isinstance(turn, dict):
            prev_q = " ".join(str(turn.get("q") or "").split())[:80]
            if prev_q:
                return f"{prev_q} {text}", True
    return text, False


def _http_post_json(base_url, path, payload, timeout, api_key=""):
    scheme, host, port, full_path = llm_endpoint(path, base_url)
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    conn_cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
    connection = conn_cls(host, port, timeout=LLM_CONNECT_TIMEOUT)
    try:
        connection.connect()
        if connection.sock is not None:
            connection.sock.settimeout(timeout)
        connection.request("POST", full_path, body=body, headers=headers)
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


def llm_chat(messages, num_predict=LLM_MAX_TOKENS, *, structured=False):
    """POST one non-streaming chat request (Ollama, llama.cpp, or OpenAI API)."""
    payload = {"model": LLM_MODEL, "stream": False, "messages": messages}
    openai_style = LOCAL_CPP or OPENAI_API
    if openai_style:
        payload.update(temperature=0, max_tokens=int(num_predict))
        if structured:
            payload["response_format"] = {"type": "json_object"}
    else:
        payload.update(think=False, keep_alive="30m",
                       options={"temperature": 0.0, "num_predict": int(num_predict)})
    read_timeout = min(LLM_TIMEOUT, 14 if structured else 28)
    try:
        value = _http_post_json(LLM_URL, LLM_CHAT_PATH, payload, read_timeout,
                                LLM_API_KEY if OPENAI_API else "")
    except Exception:
        if not LLM_FALLBACK_URL or structured:
            raise
        fb_payload = {"model": LLM_FALLBACK_MODEL, "stream": False, "messages": messages,
                      "temperature": 0, "max_tokens": min(180, int(num_predict))}
        value = _http_post_json(LLM_FALLBACK_URL, "/v1/chat/completions", fb_payload, min(LLM_TIMEOUT, 25))
        openai_style = True
    if openai_style:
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
    if not LOCAL_CPP or llm_endpoint(LLM_CHAT_PATH)[1] != "127.0.0.1":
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


def _history_messages(history):
    msgs = []
    if not isinstance(history, list):
        return msgs
    for turn in history[-3:]:
        if not isinstance(turn, dict):
            continue
        q = " ".join(str(turn.get("q") or "").split())[:120]
        a = " ".join(str(turn.get("a") or "").split())[:220]
        if q:
            msgs.append({"role": "user", "content": q})
        if a:
            msgs.append({"role": "assistant", "content": a})
    return msgs


def _clean_reply(reply):
    message = reply.get("message")
    text = " ".join(str(message.get("content") or "").split()) if isinstance(message, dict) else ""
    if not text:
        raise LlmEmpty("model reply has no content")
    if len(text) > LLM_ANSWER_LIMIT or "<think" in text.lower() or "</think>" in text.lower():
        raise LlmEmpty("invalid summary")
    return text


def _http_stream_lines(base_url, path, payload, timeout, api_key=""):
    scheme, host, port, full_path = llm_endpoint(path, base_url)
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    conn_cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
    connection = conn_cls(host, port, timeout=LLM_CONNECT_TIMEOUT)
    try:
        connection.connect()
        if connection.sock is not None:
            connection.sock.settimeout(timeout)
        connection.request("POST", full_path, body=body, headers=headers)
        response = connection.getresponse()
        if response.status != 200:
            response.read(4096)
            raise LlmStatus("model service replied %d" % response.status)
        while True:
            line = response.readline()
            if not line:
                break
            yield line.decode("utf-8", errors="ignore").strip()
    finally:
        connection.close()


def llm_chat_stream(messages, num_predict=LLM_MAX_TOKENS):
    """Yield incremental content tokens from Ollama, llama.cpp, or OpenAI API."""
    openai_style = LOCAL_CPP or OPENAI_API
    payload = {"model": LLM_MODEL, "stream": True, "messages": messages}
    if openai_style:
        payload.update(temperature=0, max_tokens=int(num_predict))
    else:
        payload.update(think=False, keep_alive="30m",
                       options={"temperature": 0.0, "num_predict": int(num_predict)})
    read_timeout = min(LLM_TIMEOUT, 30)

    def run_stream(base_url, path, body, is_openai, key=""):
        for line in _http_stream_lines(base_url, path, body, read_timeout, key):
            if not line:
                continue
            if is_openai:
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                obj = json.loads(data)
                delta = ((obj.get("choices") or [{}])[0].get("delta") or {}).get("content") or ""
                if delta:
                    yield delta
            else:
                obj = json.loads(line)
                delta = (obj.get("message") or {}).get("content") or ""
                if delta:
                    yield delta
                if obj.get("done"):
                    break

    yielded = False
    try:
        for chunk in run_stream(LLM_URL, LLM_CHAT_PATH, payload, openai_style,
                                LLM_API_KEY if OPENAI_API else ""):
            yielded = True
            yield chunk
    except Exception:
        if yielded or not LLM_FALLBACK_URL:
            raise
        fb_payload = {"model": LLM_FALLBACK_MODEL, "stream": True, "messages": messages,
                      "temperature": 0, "max_tokens": min(180, int(num_predict))}
        yield from run_stream(LLM_FALLBACK_URL, "/v1/chat/completions", fb_payload, True)


def _verify_grounded(text, guide):
    if not text or len(text) > LLM_ANSWER_LIMIT or "<think" in text.lower() or "</think>" in text.lower():
        raise LlmEmpty("invalid summary")
    for token in re.findall(r"[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+|\d+(?:[-:]\d+)*", text):
        if token not in guide:
            raise LlmEmpty("unverified detail")
    return text


def llm_answer(question, results, contexts=None, history=None):
    """One grounded answer over single or multi-document contexts."""
    prompt = llm_prompt(question, results, contexts)
    hist = _history_messages(history)
    if LOCAL_CPP:
        prompt = "仅据以下校园资料简述，120字以内，不添加猜测。\n" + prompt
        reply = llm_chat(hist + [{"role": "user", "content": prompt}])
    else:
        reply = llm_chat([{"role": "system", "content": LLM_SYSTEM}] + hist + [{"role": "user", "content": prompt}])
    text = _clean_reply(reply)
    if contexts:
        guide = " ".join(ctx["summary"] for ctx in contexts)
    else:
        source = next(e["fields"] for e in kb.items() if e["id"] == results[0]["id"])
        guide = " ".join(str(source.get(k, "")) for k in ("title", "answer", "needs"))
    return _verify_grounded(text, guide)


def llm_soft_guide(question, history=None):
    """Helpful campus guidance when a campus-related question isn't in local KB."""
    hist = _history_messages(history)
    messages = [{"role": "system", "content": LLM_SOFT_SYSTEM}] + hist + [{"role": "user", "content": question}]
    reply = llm_chat(messages, num_predict=180)
    text = _clean_reply(reply)
    # Never allow fabricated phone numbers, URLs, room numbers, or fees in soft guidance.
    if re.search(r"027-\d+|\d{7,}|https?://|[a-z]+\.whut\.edu\.cn|\d+元", text):
        raise LlmEmpty("unverified detail in soft guide")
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
    """Probe the configured backend, caching readiness briefly."""
    now = time.monotonic()
    with llm_probe_lock:
        if now - _llm_probe["at"] < LLM_PROBE_TTL:
            return _llm_probe["ok"]
    scheme, host, port, path = llm_endpoint(LLM_TAGS_PATH)
    ok, connection = False, None
    try:
        conn_cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
        connection = conn_cls(host, port, timeout=LLM_PROBE_TIMEOUT)
        headers = {"Authorization": "Bearer " + LLM_API_KEY} if (OPENAI_API and LLM_API_KEY) else {}
        connection.request("GET", path, headers=headers)
        ok = connection.getresponse().status == 200
    except Exception:
        ok = False
    finally:
        if connection is not None:
            connection.close()
    if not ok and LLM_FALLBACK_URL:
        try:
            scheme, host, port, path = llm_endpoint("/health", LLM_FALLBACK_URL)
            conn_cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
            connection = conn_cls(host, port, timeout=LLM_PROBE_TIMEOUT)
            connection.request("GET", path)
            ok = connection.getresponse().status == 200
        except Exception:
            ok = False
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

    def system_status(self):
        pres = presence_state()
        now = time.monotonic()
        with _vision_status_lock:
            cached_fresh = (now - _vision_status_cache["at"]) < 5.0
            face_ok = _vision_status_cache["ok"]
            face_backend = _vision_status_cache["backend"]
        if not cached_fresh:
            face_ok, face_backend = False, ""
            try:
                code, vinfo = vision_request("/status", timeout=0.8)
                if code == 200 and isinstance(vinfo, dict):
                    face_ok = bool(vinfo.get("face_available"))
                    face_backend = str(vinfo.get("face_backend") or "")
            except Exception:
                pass
            with _vision_status_lock:
                _vision_status_cache.update(at=now, ok=face_ok, backend=face_backend)
        try:
            stu_count = len(admin.student_list())
        except Exception:
            stu_count = 0
        return {
            "places": len(DATA["places"]),
            "faq": len(DATA["faq"]),
            "offices": kb.office_count(),
            "students": stu_count,
            "kb": kb.count(),
            "flows": len(FLOWS),
            "db": admin.available(),
            "admin_token": bool(os.environ.get("ADMIN_TOKEN")),
            "embed": embed.INDEX.name(),
            "embed_ready": embed.INDEX.ready(),
            "llm": llm_ready(),
            "llm_backend": LLM_BACKEND,
            "llm_model": LLM_MODEL,
            "llm_fallback": bool(LLM_FALLBACK_URL),
            "asr_engine": getattr(engines.get("final"), "name", "vosk" if "asr" in engines else ""),
            "asr": "asr" in engines or "final" in engines,
            "captions": "captions" in engines,
            "campus_terms": "terms" in engines,
            "tts": "tts" in engines,
            "presence": pres.get("available") is True,
            "presence_backend": pres.get("backend") or "",
            "presence_count": int(pres.get("count") or 0),
            "face": face_ok,
            "face_backend": face_backend,
            "telemetry": board_telemetry(),
        }

    def _sse_start(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()

    def _sse_send(self, event, data):
        frame = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8")
        try:
            self.wfile.write(frame)
            self.wfile.flush()
            return True
        except (BrokenPipeError, ConnectionResetError):
            return False

    def ask_stream(self, query, log=False, history=None):
        """SSE streaming counterpart of ask() for typewriter rendering with Qwen3-8B."""
        text = " ".join(str(query or "").split())[:200]
        self._sse_start()
        if not text:
            self._sse_send("done", {"answer": None, "sources": [], "mode": "empty"})
            return
        search_text, is_followup = _resolve_retrieval_query(text, history)
        match = next((e for e in kb.items() if e["type"] == "faq"
                      and e["fields"]["title"] == text), None)
        asking_offices = bool(not match and (is_followup or re.search(r"有哪些|有什么|哪几个|几楼|楼层|办事处|部门|办公室|科室|里面|分布|户政", search_text)))
        results = ([] if asking_offices else
                   [{"id": match["id"], "type": "faq", "title": text,
                     "place": match["fields"]["place"]}] if match else kb.search(search_text, 3))
        if asking_offices and not kb.retrieve_context(search_text, k=4):
            results = kb.search(search_text, 3)
        elif results and not match and results[0].get("score", 0) < 12.0:
            off_hits = kb.search_offices(search_text, k=2)
            if off_hits and off_hits[0]["score"] >= max(12.0, results[0].get("score", 0) + 5.0):
                results = []
        top = results[0] if results else {}
        sources = [{"id": r["id"], "type": r["type"], "title": r["title"]} for r in results]
        started = time.monotonic()

        def stream_llm(messages, num_predict, meta, verifier, on_fail):
            if not llm_lock.acquire(timeout=LLM_LOCK_WAIT):
                self._sse_send("done", on_fail("busy"))
                return
            self._sse_send("meta", meta)
            buf = []
            try:
                for chunk in llm_chat_stream(messages, num_predict):
                    buf.append(chunk)
                    if not self._sse_send("delta", {"text": chunk}):
                        return
                full = " ".join("".join(buf).split())
                verified = verifier(full)
            except Exception as err:
                self._sse_send("done", on_fail(llm_reason(err)))
                return
            finally:
                llm_lock.release()
            final = dict(meta, answer=verified, voice=answer_voice(verified[:180]), ms=elapsed_ms(started))
            self.record(text, (meta.get("sources") or [{}])[0], True, log)
            self._sse_send("done", final)

        if not results:
            vec_hits = embed.INDEX.search(search_text, k=6) if embed.INDEX.ready() else []
            contexts = kb.retrieve_context(search_text, k=6, vector_hits=vec_hits)
            if contexts:
                ctx_sources = [{"id": c["id"], "type": c["type"], "title": c["title"]} for c in contexts[:5]]
                building_key = next((c["building_key"] for c in contexts if c.get("building_key")), "")
                guide = " ".join(c["summary"] for c in contexts)
                prompt = llm_prompt(text, [], contexts)
                hist = _history_messages(history)
                msgs = (hist + [{"role": "user", "content": "仅据以下校园资料简述，120字以内，不添加猜测。\n" + prompt}]
                        if LOCAL_CPP else [{"role": "system", "content": LLM_SYSTEM}] + hist + [{"role": "user", "content": prompt}])
                def fail_office(_reason):
                    fb = self._office_fallback_text(contexts)
                    self.record(text, ctx_sources[0], True, log)
                    return {"answer": fb, "sources": ctx_sources, "mode": "catalog",
                            "building_key": building_key, "voice": answer_voice(fb[:180]),
                            "ms": elapsed_ms(started)}
                stream_llm(msgs, LLM_MAX_TOKENS,
                           {"mode": "rag", "sources": ctx_sources, "building_key": building_key, "model": LLM_MODEL},
                           lambda s: _verify_grounded(s, guide), fail_office)
                return
            if not kb.UNSUPPORTED.search(text) and CAMPUS_TOPIC.search(text):
                hist = _history_messages(history)
                msgs = [{"role": "system", "content": LLM_SOFT_SYSTEM}] + hist + [{"role": "user", "content": text}]
                def verify_soft(s):
                    if not s or len(s) > LLM_ANSWER_LIMIT or "<think" in s.lower():
                        raise LlmEmpty("invalid soft")
                    if re.search(r"027-\d+|\d{7,}|https?://|[a-z]+\.whut\.edu\.cn|\d+元", s):
                        raise LlmEmpty("unverified detail")
                    return s
                def fail_soft(_reason):
                    self.record(text, {}, False, log)
                    return {"answer": None, "sources": [], "mode": "no-match", "ms": elapsed_ms(started)}
                stream_llm(msgs, 180, {"mode": "guide", "sources": [], "model": LLM_MODEL}, verify_soft, fail_soft)
                return
            self.record(text, top, False, log)
            self._sse_send("done", {"answer": None, "sources": [], "mode": "no-match"})
            return

        route = top["type"] == "place" and (
            re.search(r"怎么走|路线|怎么去|位置|导航|在哪[里儿]?[？?]?$", text)
            or text.upper() in (top["id"], top["title"]))
        faq = next((r for r in results if r["type"] == "faq" and
                    (top["type"] == "faq" or r["place"] == top["id"])), None)
        if not faq and top["type"] == "place" and not route:
            fallback_faq = next((e for e in kb.items() if e["type"] == "faq" and e["fields"].get("place") == top["id"]), None)
            if fallback_faq:
                faq = {"id": fallback_faq["id"], "type": "faq", "title": fallback_faq["fields"]["title"], "place": top["id"]}
                sources = [{"id": faq["id"], "type": "faq", "title": faq["title"]}]
        if faq and not route:
            results = [faq]
            top = faq
            sources = [r for r in sources if r["id"] == faq["id"]]
        elif top["type"] == "place":
            self.record(text, top, True, log)
            self._sse_send("done", {"mode": "route", "answer": top["title"], "sources": sources[:1]})
            return
        materials = ASKS_MATERIALS.search(text)
        if top["id"] in VERBATIM or materials:
            fields = next((e["fields"] for e in kb.items() if e["id"] == top["id"]), {})
            answer = fields.get("answer", "")
            if materials and fields.get("needs"):
                answer = "所需材料：" + fields["needs"] + "。" + answer
            if answer:
                self.record(text, top, True, log)
                self._sse_send("done", {"mode": "catalog", "answer": answer, "sources": sources})
                return
        vec_hits = embed.INDEX.search(text, k=4) if embed.INDEX.ready() else []
        extra_ctx = [c for c in kb.retrieve_context(text, k=4, vector_hits=vec_hits) if c["type"] == "office"][:2]
        primary_fields = next((e["fields"] for e in kb.items() if e["id"] == top["id"]), {})
        primary_ctx = {
            "id": top["id"], "type": "faq", "title": top["title"], "building_key": "",
            "summary": f"事项：{top['title']}。办理说明：{primary_fields.get('answer','')} 材料：{primary_fields.get('needs','')}。"
        }
        contexts = [primary_ctx] + extra_ctx
        guide = " ".join(c["summary"] for c in contexts)
        building_key = next((c["building_key"] for c in extra_ctx if c.get("building_key")), "")
        prompt = llm_prompt(text, results, contexts)
        hist = _history_messages(history)
        msgs = (hist + [{"role": "user", "content": "仅据以下校园资料简述，120字以内，不添加猜测。\n" + prompt}]
                if LOCAL_CPP else [{"role": "system", "content": LLM_SYSTEM}] + hist + [{"role": "user", "content": prompt}])
        meta = {"mode": "llm", "sources": sources, "model": LLM_MODEL}
        if building_key:
            meta["building_key"] = building_key
        def fail_faq(reason):
            self.record(text, top, False, log)
            mode = "busy" if reason == "busy" else "fallback"
            out = {"answer": None, "sources": sources, "mode": mode, "ms": elapsed_ms(started)}
            if mode == "fallback":
                out["error"] = reason
            return out
        stream_llm(msgs, LLM_MAX_TOKENS, meta, lambda s: _verify_grounded(s, guide), fail_faq)

    def _office_fallback_text(self, contexts):
        offices = [c for c in contexts if c["type"] == "office"]
        if len(offices) == 1:
            return offices[0]["summary"] + "。"
        if offices:
            lines = [f"{i}. {c['summary']}" for i, c in enumerate(offices[:5], 1)]
            return "为您查到以下校内办事处信息：" + " ".join(lines) + "（具体以现场楼层索引牌为准）。"
        return contexts[0]["summary"]

    def ask(self, query, log=False, history=None):
        """Answer one question using Catalog + Hybrid Office/Vector RAG + Soft Campus Guide."""
        text = " ".join(str(query or "").split())[:200]
        if not text:
            return self.send_json({"answer":None, "sources":[], "mode":"empty"})
        search_text, is_followup = _resolve_retrieval_query(text, history)
        # A clicked guide already identifies the exact article, even when its
        # title is a location question that would boost an unrelated place.
        match = next((e for e in kb.items() if e["type"] == "faq"
                      and e["fields"]["title"] == text), None)
        asking_offices = bool(not match and (is_followup or re.search(r"有哪些|有什么|哪几个|几楼|楼层|办事处|部门|办公室|科室|里面|分布|户政", search_text)))
        results = ([] if asking_offices else
                   [{"id":match["id"], "type":"faq", "title":text,
                     "place":match["fields"]["place"]}] if match else kb.search(search_text, 3))
        if asking_offices and not kb.retrieve_context(search_text, k=4):
            results = kb.search(search_text, 3)
        elif results and not match and results[0].get("score", 0) < 12.0:
            off_hits = kb.search_offices(search_text, k=2)
            if off_hits and off_hits[0]["score"] >= max(12.0, results[0].get("score", 0) + 5.0):
                results = []
        top = results[0] if results else {}
        sources = [{"id":r["id"], "type":r["type"], "title":r["title"]} for r in results]
        if not results:
            # Tier 2: Hybrid RAG over building offices + local ONNX vector embeddings
            vec_hits = embed.INDEX.search(search_text, k=6) if embed.INDEX.ready() else []
            contexts = kb.retrieve_context(search_text, k=6, vector_hits=vec_hits)
            if contexts:
                ctx_sources = [{"id":c["id"], "type":c["type"], "title":c["title"]} for c in contexts[:8]]
                building_key = next((c["building_key"] for c in contexts if c.get("building_key")), "")
                started = time.monotonic()
                answer = None
                mode = "rag"
                if llm_lock.acquire(timeout=LLM_LOCK_WAIT):
                    try:
                        answer = llm_answer(text, [], contexts=contexts, history=history)
                    except Exception:
                        answer = None
                    finally:
                        llm_lock.release()
                if not answer:
                    answer = self._office_fallback_text(contexts)
                    mode = "catalog"
                self.record(text, ctx_sources[0], True, log)
                resp = {"answer":answer, "sources":ctx_sources, "mode":mode,
                        "building_key":building_key, "voice":answer_voice(answer[:180]),
                        "ms":elapsed_ms(started)}
                if mode == "rag":
                    resp["model"] = LLM_MODEL
                return self.send_json(resp)
            # Tier 3: Soft campus guidance for campus-related edge questions (when LLM is online)
            if not kb.UNSUPPORTED.search(text) and CAMPUS_TOPIC.search(text):
                started = time.monotonic()
                if llm_lock.acquire(timeout=LLM_LOCK_WAIT):
                    try:
                        answer = llm_soft_guide(text, history=history)
                    except Exception:
                        answer = None
                    finally:
                        llm_lock.release()
                    if answer:
                        self.record(text, {}, True, log)
                        return self.send_json({"answer":answer, "sources":[], "mode":"guide",
                                               "model":LLM_MODEL, "voice":answer_voice(answer[:180]),
                                               "ms":elapsed_ms(started)})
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
        if not faq and top["type"] == "place" and not route:
            fallback_faq = next((e for e in kb.items() if e["type"] == "faq" and e["fields"].get("place") == top["id"]), None)
            if fallback_faq:
                faq = {"id": fallback_faq["id"], "type": "faq", "title": fallback_faq["fields"]["title"], "place": top["id"]}
                sources = [{"id": faq["id"], "type": "faq", "title": faq["title"]}]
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
        # Enrich the primary FAQ with matching building-level offices for richer Qwen3-8B answers.
        vec_hits = embed.INDEX.search(text, k=4) if embed.INDEX.ready() else []
        extra_ctx = [c for c in kb.retrieve_context(text, k=4, vector_hits=vec_hits) if c["type"] == "office"][:2]
        primary_fields = next((e["fields"] for e in kb.items() if e["id"] == top["id"]), {})
        primary_ctx = {
            "id": top["id"], "type": "faq", "title": top["title"], "building_key": "",
            "summary": f"事项：{top['title']}。办理说明：{primary_fields.get('answer','')} 材料：{primary_fields.get('needs','')}。"
        }
        contexts = [primary_ctx] + extra_ctx
        started = time.monotonic()
        if not llm_lock.acquire(timeout=LLM_LOCK_WAIT):
            self.record(text, top, False, log)
            return self.send_json({"answer":None, "sources":sources, "mode":"busy",
                                   "ms":elapsed_ms(started)})
        try:
            answer = llm_answer(text, results, contexts=contexts, history=history)
        except Exception as error:
            self.record(text, top, False, log)
            return self.send_json({"answer":None, "sources":sources,
                                   "mode":"fallback", "error":llm_reason(error),
                                   "ms":elapsed_ms(started)})
        finally:
            llm_lock.release()
        self.record(text, top, True, log)
        building_key = next((c["building_key"] for c in extra_ctx if c.get("building_key")), "")
        resp = {"answer":answer, "sources":sources, "mode":"llm",
                "model":LLM_MODEL, "voice":answer_voice(answer[:180]), "ms":elapsed_ms(started)}
        if building_key:
            resp["building_key"] = building_key
        return self.send_json(resp)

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
        if path in FILES:
            return self.reply(200, *FILES[path])
        if path == "/health":
            return self.send_json({"places":len(DATA["places"]),"faq":len(DATA["faq"]),
                                   "offices":kb.office_count(),"embed":embed.INDEX.name(),
                                   "asr_engine":getattr(engines.get("final"),"name","vosk"),
                                   "captions":"captions" in engines,"campus_terms":"terms" in engines,
                                   "asr":"asr" in engines or "final" in engines,"tts":"tts" in engines,
                                   "kb":kb.count(),"db":admin.available(),
                                   "presence":presence_available(),
                                   "llm":llm_ready(),"llm_model":LLM_MODEL,"flows":len(FLOWS),
                                   "share_url":share_url(self.server.server_address)})
        if path == "/presence":
            # Read-only passthrough: the sensor writes atomically, so no lock here.
            return self.send_json(presence_state())
        if path == "/catalog":
            return self.send_json(kb.catalog())
        if path == "/offices":
            return self.send_json({"offices": kb.offices_list()})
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
                unanswered = admin.stats_unanswered(10)
            except Exception:
                return self.reply(503)
            try:
                flows = admin.flow_stats(FLOW_STEPS)
            except Exception:
                flows = {"flows":[]}  # the flow panel degrades on its own
            try:
                visits = admin.visit_stats()
            except Exception:
                visits = {"total": 0, "today": 0, "today_people": 0, "avg_duration": 0}
            return self.send_json({"overview":overview, "top":top, "hourly":hourly,
                                   "recent":recent, "unanswered":unanswered,
                                   "visits":visits, "flows":flows, "system":self.system_status()})
        if path == "/admin/api/offices":
            if not self.authorized():
                return self.reply(403)
            return self.send_json({"items": kb.offices_list()})
        if path == "/face/preview":
            since = (parse_qs(urlsplit(self.path).query).get("since") or [""])[0]
            target = "/face/preview" + ("?since=" + since if since else "")
            try:
                status, preview = vision_request(target, timeout=2.5)
            except (OSError, ValueError, http.client.HTTPException):
                return self.reply(503, data="正在等待香橙派摄像头服务…".encode())
            if status != 200:
                return self.reply(503, data=(preview.get("error") or "摄像头画面暂不可用。").encode())
            return self.send_json(preview)
        if path == "/admin/api/tickets/export":
            if not self.authorized():
                return self.reply(403)
            try:
                data = export_tickets_csv()
            except Exception:
                return self.reply(503)
            return self.reply(200, "text/csv; charset=utf-8", data)
        if path == "/admin/api/students/preview":
            if not self.authorized() or (not os.environ.get("ADMIN_TOKEN") and
                                         self.client_address[0] not in ("127.0.0.1", "::1")):
                return self.reply(403)
            query = urlsplit(self.path).query
            target = "/face/preview" + ("?" + query if query else "")
            try:
                status, preview = vision_request(target, timeout=2.5)
            except (OSError, ValueError, http.client.HTTPException):
                return self.reply(503, data="正在等待香橙派摄像头服务…".encode())
            if status != 200:
                return self.reply(503, data=(preview.get("error") or "摄像头画面暂不可用。").encode())
            return self.send_json(preview)
        if path == "/admin/api/students":
            if not self.authorized():
                return self.reply(403)
            try:
                return self.send_json({"items": admin.student_list(include_embedding=False)})
            except Exception:
                return self.reply(503)
        if path == "/admin/api/kb":
            if not self.authorized():
                return self.reply(403)
            try:
                return self.send_json({"items":admin.kb_list()})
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
        if path == "/admin/api/login":
            payload = self.read_json(1024)
            if payload is None:
                return self.reply(400)
            username = str(payload.get("username") or "").strip()
            password = str(payload.get("password") or "")
            expected_user = os.environ.get("ADMIN_USER", "admin").strip() or "admin"
            expected_pass = os.environ.get("ADMIN_TOKEN") or ""
            user_ok = hmac.compare_digest(username.encode("utf-8"), expected_user.encode("utf-8"))
            if expected_pass:
                pass_ok = hmac.compare_digest(password.encode("utf-8"), expected_pass.encode("utf-8"))
            else:
                pass_ok = password in ("", "admin")
            if not (user_ok and pass_ok):
                return self.reply(403, data="管理员账号或密码不正确".encode())
            return self.send_json({"ok": True, "user": expected_user, "token": expected_pass})
        if path == "/presence/visit":
            if self.client_address[0] != "127.0.0.1":
                return self.reply(403)
            payload = self.read_json(1024)
            if payload is None:
                return self.reply(400)
            try:
                admin.log_visit(payload.get("peak_count", 1), payload.get("duration_sec", 0))
            except Exception:
                return self.reply(503)
            return self.send_json({"ok": True})
        if path == "/face/identify":
            payload = self.read_json(1024) or {}
            try:
                return self.send_json(identify_live_student(payload.get("frame_token") or ""))
            except Exception:
                return self.reply(503)
        if path == "/face/greet":
            try:
                info = identify_live_student()
            except Exception:
                return self.send_json({"matched": False})
            if not info.get("matched"):
                return self.send_json({"matched": False})
            stu = info["student"]
            try:
                with closing(admin._connect()) as db:
                    all_items = tickets.list_by_student(db, stu["student_no"])
            except Exception:
                all_items = []
            ready_tickets = [
                {"id": x["id"], "kind": x["kind"], "biz": x["fields"].get("办理业务") or x["kind"]}
                for x in all_items if x["state"] == "可领取"
            ]
            active_count = sum(1 for x in all_items if x["state"] in ("待受理", "制证中", "维修中", "核验中", "已预约"))
            return self.send_json({
                **info,
                "ready_tickets": ready_tickets,
                "active_count": active_count,
                "total_count": len(all_items),
            })
        if path == "/face/logout":
            payload = self.read_json(1024) or {}
            clear_face_session(payload.get("face_token"))
            return self.send_json({"ok": True})
        if path == "/face/tickets":
            payload = self.read_json(1024)
            if payload is None:
                return self.reply(400)
            tok = payload.get("face_token")
            stu = None if payload.get("fresh") is True else resolve_face_session(tok)
            if stu is not None:
                info = {"matched": True, "found": True, "student": stu, "face_token": tok}
            else:
                try:
                    info = identify_live_student(payload.get("frame_token") or "")
                except Exception:
                    return self.reply(503)
                if not info.get("matched"):
                    return self.send_json({**info, "items": []})
                stu = info["student"]
            try:
                with closing(admin._connect()) as db:
                    items = tickets.list_by_student(db, stu["student_no"])
            except Exception:
                return self.reply(503)
            return self.send_json({**info, "items": items})
        if path == "/face/tickets/cancel":
            payload = self.read_json(1024)
            if payload is None:
                return self.reply(400)
            stu = resolve_face_session(payload.get("face_token"))
            if stu is None:
                return self.reply(403, data="刷脸核验已过期，请重新刷脸".encode())
            try:
                with closing(admin._connect()) as db, db:
                    updated = tickets.cancel_by_student(db, payload.get("id"), stu["student_no"])
                return self.send_json({"ok": True, "item": updated})
            except ValueError as err:
                return self.reply(400, data=str(err).encode())
            except Exception:
                return self.reply(503)
        if path.startswith("/admin/api/students/") and path.count("/") == 4:
            if not self.authorized():
                return self.reply(403)
            sid = unquote(path[len("/admin/api/students/"):])
            if not sid.isdigit():
                return self.reply(400)
            payload = self.read_json(4096)
            if payload is None:
                return self.reply(400)
            try:
                updated = admin.student_update_info(int(sid), payload)
            except ValueError as err:
                return self.reply(400, data=str(err).encode())
            except Exception:
                return self.reply(503)
            return self.send_json({"ok": True, "student": updated})
        if path == "/admin/api/students":
            if not self.authorized():
                return self.reply(403)
            payload = self.read_json(4 * 1024 * 1024)
            if payload is None:
                return self.reply(400)
            req_body = {}
            if payload.get("frame_token"):
                req_body["frame_token"] = str(payload["frame_token"])[:32]
            if payload.get("image_b64"):
                req_body["image_b64"] = payload["image_b64"]
            try:
                status, res = vision_request("/face/embed", req_body, timeout=12.0)
            except Exception:
                return self.reply(503, data="视觉服务未启动，请先启动 presence.service".encode())
            if status != 200 or not res.get("found"):
                return self.reply(400, data=str(res.get("error") or "未检测到清晰人脸，请换一张正面照或正对摄像头").encode())
            try:
                saved = admin.student_upsert(payload, res["embedding"])
            except ValueError as err:
                return self.reply(400, data=str(err).encode())
            except Exception:
                return self.reply(503)
            return self.send_json({"ok": True, "student": saved, "backend": res.get("backend", "")})
        if path == "/tickets/interpret":
            if not os.environ.get("ADMIN_TOKEN"):
                return self.reply(503)
            if self.headers.get_content_type() != "application/json":
                return self.reply(415)
            try:
                return self.send_json(dialogue.interpret(self.read_json(4096) or {},
                                                         interpret_turn, tickets.CHOICES["故障类型"]))
            except ValueError:
                return self.reply(400)
        if path.startswith(("/tickets/", "/admin/api/tickets/")):
            return tickets.handle(self, path, kb.catalog(), resolve_face_session=resolve_face_session)
        if path in ("/board-mic/start","/board-mic/stop","/board-mic/cancel"):
            return board_mic.handle(self, engines, asr_lock)
        if path == "/search":
            payload = self.read_json(4096)
            if payload is None:
                return self.reply(400)
            return self.search_query(payload.get("q",""),
                                     str(payload.get("source") or "web"), payload.get("preview") is not True)
        if path == "/ask":
            payload = self.read_json(8192)
            if payload is None:
                return self.reply(400)
            wants_stream = payload.get("stream") is True or "text/event-stream" in (self.headers.get("Accept") or "")
            if wants_stream:
                return self.ask_stream(payload.get("q", ""), True, payload.get("history"))
            return self.ask(payload.get("q",""), True, payload.get("history"))
        if path == "/admin/api/offices":
            if not self.authorized():
                return self.reply(403)
            payload = self.read_json(131072)
            if payload is None:
                return self.reply(400)
            entries = payload.get("items") if isinstance(payload.get("items"), list) else [payload]
            if not entries or len(entries) > 200:
                return self.reply(400)
            saved = 0
            try:
                for entry in entries:
                    if kb.clean_office(entry) is None:
                        continue
                    admin.office_upsert(entry)
                    saved += 1
                if not saved:
                    return self.reply(400)
                kb.apply_office_overrides(admin.load_office_overrides())
                rebuild_vectors_async()
            except Exception:
                return self.reply(503)
            return self.send_json({"ok": True, "saved": saved, "total": kb.office_count()})
        if path.startswith("/flow/") and path.endswith("/event"):
            return self.flow_event(unquote(path[6:-6]))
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
                rebuild_vectors_async()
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

    def do_DELETE(self):
        path = urlsplit(self.path).path
        if path.startswith("/admin/api/students/"):
            if not self.authorized():
                return self.reply(403)
            sid = unquote(path[len("/admin/api/students/"):]).strip()
            if not sid.isdigit():
                return self.reply(400)
            try:
                admin.student_delete(int(sid))
            except Exception:
                return self.reply(503)
            return self.send_json({"ok": True})
        if path.startswith("/admin/api/offices/"):
            if not self.authorized():
                return self.reply(403)
            oid = unquote(path[len("/admin/api/offices/"):])[:24]
            if not oid or "/" in oid:
                return self.reply(404)
            try:
                admin.office_delete(oid)
                kb.apply_office_overrides(admin.load_office_overrides())
                rebuild_vectors_async()
            except Exception:
                return self.reply(503)
            return self.send_json({"ok": True})
        prefix = "/admin/api/kb/"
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
            rebuild_vectors_async()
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
    else:
        Thread(target=setup_embed,daemon=True).start()
    # Pull the model into memory now, so the first visitor does not pay the
    # measured 12.28 s cold load. Silent whenever the tunnel is down.
    Thread(target=warm_model,daemon=True).start()
    print(f"Orange Hall on {args.bind}:{args.port}", flush=True)
    httpd.serve_forever()

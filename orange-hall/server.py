"""Orange Hall local server for a trusted classroom network. Python 3.10+."""
import argparse
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import urlsplit
import speech
import board_mic

PUBLIC = Path(__file__).resolve().parent/"public"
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


def setup():
    for name, factory in [("asr", speech.Recognizer), ("tts", speech.Voice)]:
        try:
            engines[name] = factory()
        except Exception as ex:
            print(name, type(ex).__name__, "unavailable", flush=True)


@lru_cache(maxsize=12)
def render(key):
    return engines["tts"].encode(PHRASES[key])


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

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in FILES:
            return self.reply(200, *FILES[path])
        if path == "/health":
            return self.send_json({"places":len(DATA["places"]),"faq":len(DATA["faq"]),
                                   "asr":"asr" in engines,"tts":"tts" in engines})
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
        if self.path in ("/board-mic/start","/board-mic/stop","/board-mic/cancel"):
            return board_mic.handle(self, engines, asr_lock)
        if self.path != "/listen":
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

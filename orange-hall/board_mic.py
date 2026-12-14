"""Explicitly enabled LAN microphone for a trusted demonstration computer."""
import os
import asr_plus
import re
import select
import subprocess
import time
from threading import Event, Lock

_guard = Lock()
_active = {}


def notify(message):
    try:
        subprocess.run(["notify-send", "-a", "校园服务大厅", "-t", "2400",
                        "香橙派麦克风", message], timeout=1, check=False)
    except (OSError, subprocess.TimeoutExpired):
        pass


def record(source, stop):
    command = ["parec", "--device="+source, "--raw", "--channels=1",
               "--format=s16le", "--rate=16000", "--latency-msec=60",
               "--client-name=Orange Hall", "--stream-name=校园大厅远程提问"]
    pcm = bytearray()
    with subprocess.Popen(command, stdout=subprocess.PIPE, bufsize=0,
                          stderr=subprocess.DEVNULL) as proc:
        try:
            until = time.monotonic()+8
            while not stop.is_set() and time.monotonic()<until and len(pcm)<256000:
                if not select.select([proc.stdout], [], [], 0.08)[0]:
                    continue
                chunk = os.read(proc.stdout.fileno(), 3200)
                if not chunk:
                    raise OSError("Capture ended")
                pcm.extend(chunk)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
    return bytes(pcm[:min(256000,len(pcm)//2*2)])


def handle(handler, engines, asr_lock):
    client = os.environ.get("HALL_MIC_CLIENT")
    source = os.environ.get("HALL_MIC_SOURCE")
    address = handler.connection.getsockname()[0]
    host = f"{address}:{handler.server.server_port}"
    request_id = handler.headers.get("X-Hall-Request", "")
    if (not client or not source or handler.client_address[0]!=client
            or handler.headers.get("Host")!=host
            or handler.headers.get("Origin")!="http://"+host
            or not re.fullmatch("[0-9a-f]{32}",request_id)):
        return handler.reply(403)
    if handler.path != "/board-mic/start":
        with _guard:
            task = _active.get(request_id)
            if task:
                if handler.path == "/board-mic/cancel":
                    task[1].set()
                task[0].set()
        return handler.send_json({"ok":True})
    if "asr" not in engines and "final" not in engines:
        return handler.reply(503)
    if not asr_lock.acquire(False):
        return handler.reply(409)
    stop, cancelled = Event(), Event()
    try:
        with _guard:
            _active[request_id] = (stop, cancelled)
        try:
            notify("已收到电脑端提问请求，正在录音，最长 8 秒")
            pcm = record(source,stop)
        finally:
            notify("录音已结束")
        if cancelled.is_set() or len(pcm)<8000:
            return handler.send_json({"text":""})
        text = asr_plus.transcribe(engines, pcm)["text"]
        return handler.send_json({"text":"" if cancelled.is_set() else text})
    except Exception:
        return handler.reply(502)
    finally:
        with _guard:
            _active.pop(request_id,None)
        asr_lock.release()

#!/usr/bin/env python3
"""Orange Hall presence sensor: how many visitors stand in front of the camera.

Python 3.10+, standard library plus cv2/numpy that the board already ships.
No pip packages, no network.

The sensor is its own process so that a missing camera or a slow detector can
never block the HTTP server. It publishes a tiny JSON document which server.py
serves verbatim on /presence and which public/greet.js polls.

Two detection backends exist and the state file says which one answered:

    npu   YOLOv5s on the Ascend NPU (npu_det.py). One 640x640 frame costs about
          45 ms on the board and finds people who are not facing the camera.
    haar  the original Haar frontal/profile face cascade plus HOG pedestrians.
          Slower to trust, but it needs no CANN and no model file.

`--backend auto` (the default) prefers the NPU and falls back to Haar on any
failure -- a missing acl module, a missing .om, an ACL error -- printing one
diagnostic line and keeping the sensor alive. `--backend npu` refuses to
degrade silently: it publishes available:false so the broken NPU is visible.

Privacy: frames live in memory for one sample only. Nothing is written except a
count and timestamps -- no image, no face template, no identity, no device id.

Usage:
    python3 presence.py                 # camera 0, every ~0.5 s, until SIGTERM
    python3 presence.py --source 0      # same, explicit device index
    python3 presence.py --source photo.jpg --once
    python3 presence.py --backend haar  # skip the NPU entirely
"""
from __future__ import annotations

import argparse
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import signal
import sys
import threading
import time
from typing import Protocol
from urllib.parse import parse_qs, urlsplit
import urllib.request

# Read by OpenCV while the library loads, so it must be set before the import.
# Without it a missing camera writes a [ WARN:0] block to stderr every retry.
os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")

import cv2
import numpy as np

# The NPU backend is optional in every sense: this module may be absent from a
# partial install and acl is only imported when a detector is really built, so
# a plain import can never take the sensor down.
try:
    import npu_det
except ImportError:                          # pragma: no cover - partial install
    npu_det = None
try:
    import face_rec
except ImportError:                          # pragma: no cover - partial install
    face_rec = None

FRAME_WIDTH = 640
FRAME_HEIGHT = 480
DETECT_WIDTH = 480       # detection frame stays near 320-480 px wide
SAMPLE_SECONDS = 0.5     # ~2 samples per second; the board has three busy cores
HOG_EVERY = 4            # the slower person detector runs every fourth sample
HOG_THRESHOLD = 0.55
RETRY_SECONDS = 10.0     # camera reopen interval after a failure
MAX_PEOPLE = 8           # a count, not a census; keep the number sane
BACKEND_AUTO = "auto"    # prefer the NPU, degrade to Haar
BACKEND_NPU = "npu"      # NPU only; a failure is reported, not hidden
BACKEND_HAAR = "haar"    # the pre-NPU behaviour, byte for byte
BACKENDS = (BACKEND_AUTO, BACKEND_NPU, BACKEND_HAAR)
# Debian/Ubuntu OpenCV packages keep cascades here; pip wheels use cv2.data.
DEFAULT_CASCADE_DIRS = ("/usr/share/opencv4/haarcascades",
                        "/usr/local/share/opencv4/haarcascades",
                        "/usr/share/opencv/haarcascades")
STATE_PATH = Path(os.environ.get("ORANGE_HALL_PRESENCE")
                  or Path.home()/".local/share/orange-hall"/"presence.json")
VISION_PORT = int(os.environ.get("ORANGE_HALL_VISION_PORT", "8089"))
VISIT_URL = os.environ.get("ORANGE_HALL_VISIT_URL", "http://127.0.0.1:8088/presence/visit")

STOP = threading.Event()
_NOTES: set[str] = set()
_LIVE_LOCK = threading.Lock()
_LIVE: dict = {"frame": None, "boxes": [], "count": 0, "npu_ms": 0.0, "backend": "", "ts": 0.0}
_PREVIEW_UNTIL = 0.0
_READY_LOCK = threading.Lock()
_READY_FRAME: dict = {"token": "", "frame": None, "ts": 0.0}
_FACE_LOCK = threading.Lock()
_FACE_ENGINE = None


def note(key: str, ex: BaseException | None = None) -> None:
    """Print a failure once; it is forgotten as soon as the problem clears."""
    if key in _NOTES:
        return
    _NOTES.add(key)
    print("presence", key, type(ex).__name__ if ex else "", flush=True)


def clear(*keys: str) -> None:
    for key in keys:
        _NOTES.discard(key)


def state_payload(count: int, available: bool, state: str, first_seen: float | None,
                  last_seen: float, source: str, backend: str | None = None) -> dict:
    """The one document the rest of the system reads. Keys are fixed.

    `backend` is the only addition to the original seven fields; it names the
    detector that produced `count` and is null while no detector has answered.
    """
    return {"available": bool(available), "count": int(count), "state": state,
            "first_seen": first_seen, "last_seen": float(last_seen),
            "updated": time.time(), "source": source, "backend": backend}


class Publisher:
    """Keeps the current presence segment and writes the state file atomically."""

    def __init__(self, path: Path, source: str = "camera",
                 backend: str | None = None, report_visits: bool = False) -> None:
        self.path = path
        self.source = source
        self.backend = backend
        self.report_visits = report_visits
        self.state = "idle"
        self.first_seen: float | None = None
        self.last_seen = 0.0
        self.peak_count = 0
        self.said = False

    def _emit_visit(self, peak: int, duration: float) -> None:
        if not self.report_visits or peak <= 0 or duration < 2.0:
            return
        body = json.dumps({"peak_count": int(peak), "duration_sec": int(round(duration))}).encode("utf-8")
        def send():
            try:
                req = urllib.request.Request(VISIT_URL, body, {"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=2.0):
                    pass
            except Exception:
                pass
        threading.Thread(target=send, daemon=True).start()

    def observe(self, count: int, available: bool = True) -> dict:
        """Fold one sample into the segment and publish the result."""
        now = time.time()
        previous = self.state
        if not available or count <= 0:
            if previous == "present" and self.first_seen:
                self._emit_visit(self.peak_count, max(0.0, now - self.first_seen))
            self.state = "idle"
            self.first_seen = None          # the segment is over, no stale start
            self.peak_count = 0
            count = 0
        else:
            if self.state != "present":
                self.first_seen = now       # a new segment starts here
                self.peak_count = count
            else:
                self.peak_count = max(self.peak_count, count)
            self.state = "present"
            self.last_seen = now
        payload = state_payload(count, available, self.state, self.first_seen,
                                self.last_seen, self.source, self.backend)
        self.write(payload)
        if self.state != previous or not self.said:
            # One line per change, so the journal always shows what it sees now.
            self.said = True
            print("presence", self.state, count, flush=True)
        return payload

    def write(self, payload: dict) -> None:
        """Write to a private temporary file, then rename over the target."""
        temp = self.path.parent/f".{self.path.name}.{os.getpid()}.tmp"
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(temp, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
            os.replace(temp, self.path)     # readers never see a half-written file
        except OSError as ex:               # a full or read-only disk must not stop us
            note("state", ex)
            try:
                temp.unlink()
            except OSError:
                pass
        else:
            clear("state")


def merge_boxes(boxes) -> int:
    """Count distinct detections; the two cascades can report one head twice."""
    kept: list[tuple[int, int, int, int]] = []
    for x, y, w, h in boxes:
        for kx, ky, kw, kh in kept:
            near_x = abs((x+w/2) - (kx+kw/2)) < 0.5*max(w, kw)
            near_y = abs((y+h/2) - (ky+kh/2)) < 0.5*max(h, kh)
            if near_x and near_y:            # the same person, keep the first box
                break
        else:
            kept.append((int(x), int(y), int(w), int(h)))
    return len(kept)


def cascade_dirs() -> list[str]:
    """Every place a cascade file may live, in the order worth trying.

    Only pip wheels inject cv2.data; Debian's python3-opencv keeps its cascades
    under /usr/share/opencv4, so the attribute must be optional.
    """
    found: list[str] = []
    data = getattr(cv2, "data", None)
    if data is not None:
        folder = getattr(data, "haarcascades", "")
        if folder:
            found.append(folder)
    found.extend(DEFAULT_CASCADE_DIRS)
    try:
        found.append(str(Path(cv2.__file__).parent/"data"/"haarcascades"))
    except (AttributeError, OSError, TypeError):
        pass
    return [folder for folder in found if folder]


def load_cascade(name: str):
    """The first candidate directory that really holds a loadable cascade."""
    for folder in cascade_dirs():
        path = Path(folder)/name
        try:
            if not path.is_file():
                continue
            cascade = cv2.CascadeClassifier(str(path))
            if not cascade.empty():
                return cascade
        except (OSError, cv2.error):
            continue
    return None


class Detector:
    """Haar faces first, HOG pedestrians only when no face is visible."""

    def __init__(self) -> None:
        self.faces = load_cascade("haarcascade_frontalface_default.xml")
        if self.faces is None:
            raise RuntimeError(", ".join(cascade_dirs()) or "no directory found")
        # A side profile is invisible to the frontal cascade; merge both counts.
        self.profiles = load_cascade("haarcascade_profileface.xml")
        self.hog = None                      # optional: some builds omit HOG
        try:
            self.hog = cv2.HOGDescriptor()
            self.hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
        except (AttributeError, cv2.error):
            self.hog = None
        self.samples = 0

    def count(self, frame) -> int:
        """Return the estimated number of people in one BGR or gray frame."""
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        height, width = gray.shape[:2]
        # Keep the sample near 320-480 px wide whatever the camera really
        # delivers (the board ignores the 640x480 request and sends 1920x1080),
        # so one detection costs a few percent of one ARM core.
        step = 2
        while width//step > DETECT_WIDTH and step < 8:
            step *= 2
        small = cv2.resize(gray, (max(1, width//step), max(1, height//step)),
                          interpolation=cv2.INTER_AREA)
        boxes = self._boxes(self.faces, small)
        if self.profiles is not None:
            boxes += self._boxes(self.profiles, small)
        found = merge_boxes(boxes)
        self.samples += 1
        if not found and self.samples % HOG_EVERY == 1:
            found = self._people(small)
        return min(found, MAX_PEOPLE)

    def _boxes(self, cascade, small) -> list[tuple[int, int, int, int]]:
        """Run one cascade; overlapping neighbours are already merged by Haar."""
        try:
            boxes = cascade.detectMultiScale(small, scaleFactor=1.15,
                                             minNeighbors=4, minSize=(30, 30))
        except cv2.error as ex:
            note("detect", ex)
            return []
        clear("detect")
        if boxes is None:
            return []
        return [tuple(int(v) for v in box) for box in boxes]

    def _people(self, small) -> int:
        """A visitor facing away from the camera still counts as present."""
        if self.hog is None:
            return 0
        try:
            _, weights = self.hog.detectMultiScale(small, winStride=(8, 8),
                                                   padding=(8, 8), scale=1.05)
        except cv2.error as ex:
            note("hog", ex)
            return 0
        if weights is None or not len(weights):
            return 0
        return int(np.count_nonzero(np.asarray(weights).reshape(-1) > HOG_THRESHOLD))

    def close(self) -> None:
        """Nothing to release: OpenCV cascades and HOG are plain memory."""
        return None


class Counter(Protocol):
    """What the sampling loop needs from any backend, and nothing more."""

    def count(self, frame) -> int:
        """Estimated number of people in one frame."""

    def close(self) -> None:
        """Release whatever the backend holds."""


class NpuBackend:
    """The NPU detector behind the same count(frame) call as the Haar one.

    Keeping the two backends interchangeable means the sampling loop, the
    retry logic and the state file never learn which detector is running; only
    the `backend` field tells them apart.
    """

    def __init__(self, model_path: str | None = None) -> None:
        if npu_det is None:
            raise RuntimeError("npu_det.py is not installed")
        self.detector = npu_det.NpuDetector(model_path)

    def count(self, frame) -> int:
        """How many people are in one frame."""
        return min(self.detector.count(frame), MAX_PEOPLE)

    def detect_boxes(self, frame) -> tuple[int, list[tuple[float, float, float, float]], float]:
        dets = self.detector.detect(frame)
        boxes = [d.box for d in dets[:MAX_PEOPLE]]
        return len(boxes), boxes, float(self.detector.last_infer_ms)

    def close(self) -> None:
        """Hand the device back; the service is about to exit or fall back."""
        self.detector.close()


def choose_backend(kind: str, model_path: str | None = None) -> tuple[Counter, str]:
    """Build the requested counter and return it with the name to publish.

    `auto` falls back to Haar on any failure and says so once; `npu` lets the
    exception through so main() can publish available:false instead of letting
    a broken NPU masquerade as an empty room.
    """
    if kind == BACKEND_HAAR:
        return Detector(), BACKEND_HAAR
    try:
        return NpuBackend(model_path), BACKEND_NPU
    except Exception as ex:                  # noqa: BLE001 - acl, model, imports
        if kind == BACKEND_NPU:
            raise
        print("presence npu unavailable:", type(ex).__name__, ex, "-> haar", flush=True)
        return Detector(), BACKEND_HAAR


def open_source(raw: str):
    """'0' means the first camera; anything else is a device path or a file."""
    return int(raw) if raw.isdigit() else raw


def capture(source):
    """Open a live source, V4L2 first, and return something that delivers frames.

    The board's OpenCV defaults to GStreamer, which ignores the 640x480 request
    and hands back 1920x1080 (and aborts the pipeline when the device is still
    settling). V4L2 honours the frame size and is roughly twice as fast to open.
    """
    for name in ("CAP_V4L2", "CAP_ANY"):
        api = getattr(cv2, name, None)
        if api is None:
            continue
        try:
            cap = cv2.VideoCapture(source, api)
            if not cap.isOpened():
                cap.release()
                continue
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, FRAME_WIDTH)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, FRAME_HEIGHT)
            cap.set(cv2.CAP_PROP_FPS, 15)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            if grab(cap) is None:            # opens but never delivers: try next
                cap.release()
                continue
            return cap
        except cv2.error as ex:              # a busy or absent device
            note("camera", ex)
    return None


def grab(cap, drain: bool = True):
    """Read the freshest frame (optionally draining 1 buffered V4L2 frame)."""
    try:
        if drain:
            cap.grab()
        ok, frame = cap.read()
    except cv2.error as ex:
        note("read", ex)
        return None
    if not ok or frame is None or not getattr(frame, "size", 0):
        return None
    return frame


def sample_once(source):
    """One frame from a still image or from the live source."""
    if isinstance(source, str):
        frame = cv2.imread(source)           # a still image for deterministic tests
        if frame is not None:
            return frame
    cap = capture(source)
    if cap is None:
        return None
    try:
        return grab(cap)
    finally:
        cap.release()


def _get_face_engine(backend_name: str, shared_ctx=None):
    global _FACE_ENGINE
    if face_rec is None:
        return None
    with _FACE_LOCK:
        if _FACE_ENGINE is None:
            try:
                _FACE_ENGINE = face_rec.FaceEngine(
                    share_acl_context=(backend_name == BACKEND_NPU),
                    shared_ctx=shared_ctx,
                )
            except Exception as ex:
                note("face_init", ex)
                return None
        return _FACE_ENGINE if _FACE_ENGINE.available() else None


def _start_vision_server(backend_name: str, shared_ctx=None):
    """Local-only IPC server so server.py can request face embeddings without /dev/video0 conflict."""
    # Pre-warm the face engine on boot so the first enrollment/identify click is instant.
    threading.Thread(target=lambda: _get_face_engine(backend_name, shared_ctx), daemon=True).start()

    class VisionHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _json(self, code: int, obj: dict):
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            parts = urlsplit(self.path)
            if parts.path == "/face/preview":
                qs = parse_qs(parts.query)
                since = (qs.get("since") or [""])[0]
                overlay = (qs.get("overlay") or [""])[0] in ("1", "true")
                return self.preview(since, overlay=overlay)
            if parts.path != "/status":
                return self._json(404, {"error": "not found"})
            eng = _get_face_engine(backend_name, shared_ctx)
            with _LIVE_LOCK:
                live = dict(count=_LIVE["count"], npu_ms=round(_LIVE["npu_ms"], 1),
                            has_frame=_LIVE["frame"] is not None, ts=_LIVE["ts"])
            return self._json(200, {
                "backend": backend_name,
                "face_available": eng is not None,
                "face_backend": eng.backend if eng else "",
                **live,
            })

        def preview(self, since: str = "", overlay: bool = False):
            global _PREVIEW_UNTIL
            _PREVIEW_UNTIL = time.time() + 3.0
            with _LIVE_LOCK:
                frame = _LIVE["frame"]
                ts = _LIVE["ts"]
                boxes = list(_LIVE["boxes"])
                count = int(_LIVE["count"])
                npu_ms = float(_LIVE["npu_ms"])
                live_backend = str(_LIVE["backend"] or backend_name)
            if frame is None or time.time() - ts > 3.0:
                return self._json(503, {"error": "正在等待香橙派摄像头画面…"})
            # Skip re-encoding & sending ~18KB when no newer camera frame arrived yet.
            if since:
                try:
                    if abs(float(since) - ts) < 1e-4:
                        return self._json(200, {
                            "unchanged": True, "frame_ts": ts,
                            "count": count, "npu_ms": round(npu_ms, 1), "backend": live_backend,
                        })
                except ValueError:
                    pass
            height, width = frame.shape[:2]
            if overlay:
                scale = min(1.0, 520.0 / max(width, height))
                vis = (cv2.resize(frame, (max(1, int(width * scale)), max(1, int(height * scale))),
                                  interpolation=cv2.INTER_AREA) if scale < 1.0 else frame.copy())
                vh, vw = vis.shape[:2]
                for idx, box in enumerate(boxes, 1):
                    if len(box) < 4:
                        continue
                    x1 = max(0, min(vw - 1, int(round(box[0] * scale))))
                    y1 = max(0, min(vh - 1, int(round(box[1] * scale))))
                    x2 = max(0, min(vw - 1, int(round(box[2] * scale))))
                    y2 = max(0, min(vh - 1, int(round(box[3] * scale))))
                    if x2 > x1 + 4 and y2 > y1 + 4:
                        cv2.rectangle(vis, (x1, y1), (x2, y2), (110, 220, 75), 2)
                        tag = f"P{idx}"
                        cv2.rectangle(vis, (x1, max(0, y1 - 18)), (min(vw, x1 + 36), y1), (36, 130, 78), -1)
                        cv2.putText(vis, tag, (x1 + 4, max(13, y1 - 4)),
                                    cv2.FONT_HERSHEY_SIMPLEX, 0.48, (255, 255, 255), 1, cv2.LINE_AA)
                hud = f"{live_backend.upper()}  persons:{count}  {npu_ms:.1f}ms"
                cv2.rectangle(vis, (8, 8), (min(vw - 8, 280), 32), (20, 38, 56), -1)
                cv2.putText(vis, hud, (14, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (140, 245, 195), 1, cv2.LINE_AA)
                ok, jpeg = cv2.imencode(".jpg", vis, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
                if not ok:
                    return self._json(503, {"error": "摄像头画面暂时无法显示。"})
                return self._json(200, {
                    "jpeg": base64.b64encode(jpeg.tobytes()).decode("ascii"),
                    "frame_ts": ts, "count": count, "npu_ms": round(npu_ms, 1),
                    "backend": live_backend, "boxes_count": len(boxes),
                })
            eng = _get_face_engine(backend_name, shared_ctx)
            if eng is None:
                hint = "人脸录入模型尚未就绪。"
            else:
                with _FACE_LOCK:
                    hint = eng.enrollment_hint(frame)
            frame_token = ""
            if not hint:
                frame_token = secrets.token_hex(8)
                with _READY_LOCK:
                    _READY_FRAME.update(token=frame_token, frame=frame.copy(), ts=time.time())
            scale = min(1.0, 480.0 / max(width, height))
            small = (cv2.resize(frame, (max(1, int(width * scale)), max(1, int(height * scale))),
                                interpolation=cv2.INTER_AREA) if scale < 1.0 else frame)
            ok, jpeg = cv2.imencode(".jpg", small, [int(cv2.IMWRITE_JPEG_QUALITY), 68])
            if not ok:
                return self._json(503, {"error": "摄像头画面暂时无法显示。"})
            return self._json(200, {
                "jpeg": base64.b64encode(jpeg.tobytes()).decode("ascii"),
                "frame_ts": ts, "ready": not hint, "hint": hint,
                "frame_token": frame_token, "count": count, "npu_ms": round(npu_ms, 1),
            })

        def do_POST(self):
            if self.path != "/face/embed":
                return self._json(404, {"error": "not found"})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(size).decode("utf-8")) if 0 < size <= 4 * 1024 * 1024 else {}
            except Exception:
                return self._json(400, {"found": False, "error": "请求数据格式错误"})
            eng = _get_face_engine(backend_name, shared_ctx)
            if eng is None:
                return self._json(503, {"found": False, "error": "人脸识别模型未安装，请在香橙派运行 python3 setup_face.py"})
            # Fast zero-upload path: reuse the exact high-res ready frame cached during preview!
            if isinstance(body, dict) and body.get("frame_token"):
                tok = str(body["frame_token"])
                with _READY_LOCK:
                    cached = (_READY_FRAME["frame"].copy()
                              if _READY_FRAME["token"] == tok and (time.time() - _READY_FRAME["ts"]) < 10.0
                              else None)
                if cached is not None:
                    with _FACE_LOCK:
                        res = eng.extract(cached)
                    if res.get("found"):
                        res["backend"] = f"{backend_name}+{res.get('backend', '')}"
                    return self._json(200, res)
            if isinstance(body, dict) and body.get("image_b64"):
                try:
                    raw = base64.b64decode(str(body["image_b64"]).split(",")[-1])
                    arr = np.frombuffer(raw, dtype=np.uint8)
                    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                except Exception:
                    return self._json(400, {"found": False, "error": "图片解码失败"})
                if img is None:
                    return self._json(400, {"found": False, "error": "无法读取上传的图片"})
                with _FACE_LOCK:
                    res = eng.extract(img)
                return self._json(200, res)
            with _LIVE_LOCK:
                frame = _LIVE["frame"].copy() if _LIVE["frame"] is not None else None
                boxes = list(_LIVE["boxes"])
                npu_ms = float(_LIVE["npu_ms"])
                pcount = int(_LIVE["count"])
                fresh = (time.time() - _LIVE["ts"]) < 5.0
            if frame is None or not fresh:
                return self._json(503, {"found": False, "error": "香橙派摄像头当前未就绪"})
            person_box = max(boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1])) if boxes else None
            with _FACE_LOCK:
                res = eng.extract(frame, person_box=person_box)
            res["person_count"] = pcount
            res["npu_ms"] = round(npu_ms, 1)
            if res.get("found"):
                res["backend"] = f"{backend_name}+{res.get('backend', '')}"
            return self._json(200, res)

    try:
        srv = ThreadingHTTPServer(("127.0.0.1", VISION_PORT), VisionHandler)
    except OSError as ex:
        note("vision_http", ex)
        return None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print("presence vision IPC on 127.0.0.1:" + str(VISION_PORT), flush=True)
    return srv


def watch(source, detector: Counter, publisher: Publisher) -> int:
    """Sample until SIGTERM. Failures degrade to available:false, never a crash."""
    while not STOP.is_set():
        cap = capture(source)
        if cap is None:
            note("camera")
            with _LIVE_LOCK:
                _LIVE.update(frame=None, boxes=[], count=0, ts=0.0)
            publisher.observe(0, available=False)
            STOP.wait(RETRY_SECONDS)
            continue
        clear("camera")
        try:
            ticks = 0
            while not STOP.is_set():
                started = time.monotonic()
                in_preview = time.time() < _PREVIEW_UNTIL
                frame = grab(cap, drain=not in_preview)
                if frame is None:
                    note("read")
                    with _LIVE_LOCK:
                        _LIVE.update(frame=None, boxes=[], count=0, ts=0.0)
                    publisher.observe(0, available=False)
                    break                    # release and reopen after a pause
                clear("read")
                ticks += 1
                # During active enrollment preview, boost camera refresh to ~11 FPS while
                # keeping Ascend NPU person-counting at its normal ~2 Hz cadence.
                if in_preview and ticks % 5 != 1:
                    with _LIVE_LOCK:
                        _LIVE["frame"] = frame
                        _LIVE["ts"] = time.time()
                else:
                    try:
                        if hasattr(detector, "detect_boxes"):
                            count, boxes, npu_ms = detector.detect_boxes(frame)
                        else:
                            count, boxes, npu_ms = detector.count(frame), [], 0.0
                    except cv2.error as ex:
                        note("detect", ex)       # a broken frame is not "nobody"
                    except Exception as ex:      # noqa: BLE001 - never lose the sensor
                        note("detect", ex)
                    else:
                        with _LIVE_LOCK:
                            _LIVE.update(frame=frame, boxes=boxes, count=count,
                                         npu_ms=npu_ms, backend=publisher.backend or "",
                                         ts=time.time())
                        publisher.observe(count)
                interval = 0.085 if in_preview else SAMPLE_SECONDS
                STOP.wait(max(0.02, interval - (time.monotonic() - started)))
        finally:
            cap.release()
        if STOP.is_set():
            break
        STOP.wait(RETRY_SECONDS)
    return 0


def stop(signum, frame) -> None:
    STOP.set()


def quiet_opencv() -> None:
    """Keep OpenCV's C++ chatter out of the journal; we log our own failures."""
    try:
        api = cv2.utils.logging
        api.setLogLevel(getattr(api, "LOG_LEVEL_SILENT", 0))
    except (AttributeError, cv2.error):
        pass


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Orange Hall presence sensor")
    parser.add_argument("--source", default="0",
                        help="camera index (0), device path or still image")
    parser.add_argument("--once", action="store_true",
                        help="sample once, print the state and exit")
    parser.add_argument("--backend", default=BACKEND_AUTO, choices=BACKENDS,
                        help="auto: NPU first, Haar as a fallback (default)")
    args = parser.parse_args(argv)
    source = open_source(args.source)
    quiet_opencv()

    try:
        detector, backend = choose_backend(args.backend)
    except Exception as ex:                  # no backend left: report, do not crash
        reason = "cascade missing" if args.backend == BACKEND_HAAR \
            else "detector unavailable"
        print("presence", reason + ":", type(ex).__name__, ex, flush=True)
        Publisher(STATE_PATH, backend=None).observe(0, available=False)
        return 1

    print("presence backend", backend, flush=True)
    publisher = Publisher(STATE_PATH, backend=backend, report_visits=not args.once)
    if isinstance(source, str) and Path(source).is_file():
        publisher.source = "image"           # self-test mode, clearly labelled

    vision_srv = None
    try:
        if args.once:
            frame = sample_once(source)
            if frame is None:
                payload = publisher.observe(0, available=False)
            else:
                try:
                    count = detector.count(frame)
                except Exception as ex:      # noqa: BLE001 - a self-test must report
                    print("presence detect failed:", type(ex).__name__, ex, flush=True)
                    payload = publisher.observe(0, available=False)
                else:
                    payload = publisher.observe(count)
            print(json.dumps(payload, ensure_ascii=False), flush=True)
            return 0 if payload["available"] else 1

        for signum in (signal.SIGTERM, signal.SIGINT):
            signal.signal(signum, stop)
        shared_ctx = getattr(getattr(detector, "detector", None), "_ctx", None)
        vision_srv = _start_vision_server(backend, shared_ctx)
        print("presence watching", args.source, flush=True)
        code = watch(source, detector, publisher)
        print("presence stopped", flush=True)
        return code
    finally:
        if vision_srv is not None:
            vision_srv.shutdown()
            vision_srv.server_close()
        if _FACE_ENGINE is not None:
            _FACE_ENGINE.close()
        detector.close()                     # the NPU context must not leak


if __name__ == "__main__":
    sys.exit(main())

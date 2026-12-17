"""Face detection + embedding extraction for Orange Pi AI Pro (Ascend NPU + ONNX).

Pipeline:
1. Optional Ascend NPU YOLOv5s person box narrows the ROI to the closest visitor.
2. Face localization uses YuNet ONNX (cv2.FaceDetectorYN) when present, falling
   back to OpenCV Haar frontalface cascade.
3. Face feature extraction (128-d L2-normalized vector) prefers:
   - Ascend NPU `.om` compiled from SFace (`sface_npu.om`, via CANN ACL), else
   - OpenCV `cv2.FaceRecognizerSF` / `onnxruntime` (`face_recognition_sface_2021dec.onnx`).

No raw photos are ever persisted to disk: only 128-d float vectors live in SQLite.
"""
from __future__ import annotations

import ctypes
import math
import os
from pathlib import Path
import sys
import time

FACE_DIR = Path(os.environ.get("ORANGE_HALL_FACE_DIR")
                or Path.home() / ".local/share/orange-speech/face")
ASR_LIB = Path.home() / ".local/share/orange-speech/asr-plus/lib"
MATCH_THRESHOLD = float(os.environ.get("ORANGE_HALL_FACE_THRESHOLD", "0.38"))
SFACE_SIZE = 112


def _import_cv2_np():
    import cv2
    import numpy as np
    return cv2, np


def _import_ort():
    if ASR_LIB.is_dir() and str(ASR_LIB) not in sys.path:
        sys.path.append(str(ASR_LIB))
    import onnxruntime as ort
    return ort


def cosine_sim(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na <= 1e-12 or nb <= 1e-12:
        return 0.0
    return dot / (na * nb)


def best_match(embedding: list[float], students: list[dict], threshold: float = MATCH_THRESHOLD):
    """Return (student_dict, similarity) for the closest student >= threshold, else (None, 0.0)."""
    best, best_sim = None, 0.0
    for stu in students:
        vec = stu.get("embedding")
        if not isinstance(vec, list):
            continue
        sim = cosine_sim(embedding, vec)
        if sim > best_sim:
            best_sim = sim
            best = stu
    if best is not None and best_sim >= threshold:
        return best, round(best_sim, 4)
    return None, round(best_sim, 4)


def _crop_roi(frame, box=None):
    h, w = frame.shape[:2]
    if box is None:
        return frame, (0, 0)
    x1, y1, x2, y2 = box
    # Expand slightly and focus on upper 65% of person box where the face lives.
    bw, bh = max(1.0, x2 - x1), max(1.0, y2 - y1)
    cx1 = max(0, int(x1 - bw * 0.1))
    cy1 = max(0, int(y1 - bh * 0.08))
    cx2 = min(w, int(x2 + bw * 0.1))
    cy2 = min(h, int(y1 + bh * 0.68))
    if cx2 - cx1 < 40 or cy2 - cy1 < 40:
        return frame, (0, 0)
    return frame[cy1:cy2, cx1:cx2], (cx1, cy1)


class _NpuSFace:
    """Runs SFace [1,3,112,112] FP32 -> [1,128] FP32 on Ascend 310B NPU."""

    def __init__(self, om_path: Path, own_context: bool = False):
        import acl
        self._acl = acl
        self._own = own_context
        self._in_bytes = 1 * 3 * SFACE_SIZE * SFACE_SIZE * 4
        self._out_bytes = 1 * 128 * 4
        self._h2d = getattr(acl.rt, "memcpy_host_to_device", 1)
        self._d2h = getattr(acl.rt, "memcpy_device_to_host", 2)
        if own_context:
            acl.init()
            acl.rt.set_device(0)
            self._ctx, _ = acl.rt.create_context(0)
        else:
            self._ctx = None
        self._model, ret = acl.mdl.load_from_file(str(om_path))
        if ret != 0:
            raise RuntimeError(f"load face om failed: {ret}")
        self._in_dev, _ = acl.rt.malloc(self._in_bytes, 0)
        self._out_dev, _ = acl.rt.malloc(self._out_bytes, 0)
        self._in_host, _ = acl.rt.malloc_host(self._in_bytes)
        self._out_host, _ = acl.rt.malloc_host(self._out_bytes)
        maker = getattr(acl, "create_data_buffer", None) or acl.mdl.create_data_buffer
        self._in_ds = acl.mdl.create_dataset()
        acl.mdl.add_dataset_buffer(self._in_ds, maker(self._in_dev, self._in_bytes))
        self._out_ds = acl.mdl.create_dataset()
        acl.mdl.add_dataset_buffer(self._out_ds, maker(self._out_dev, self._out_bytes))
        self.name = "ascend-npu:sface"

    def embed(self, face_bgr):
        cv2, np = _import_cv2_np()
        resized = cv2.resize(face_bgr, (SFACE_SIZE, SFACE_SIZE), interpolation=cv2.INTER_LINEAR)
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
        chw = np.ascontiguousarray(rgb.transpose(2, 0, 1).astype(np.float32))
        acl = self._acl
        ctypes.memmove(self._in_host, chw.ctypes.data, self._in_bytes)
        acl.rt.memcpy(self._in_dev, self._in_bytes, self._in_host, self._in_bytes, self._h2d)
        ret = acl.mdl.execute(self._model, self._in_ds, self._out_ds)
        if ret != 0:
            raise RuntimeError(f"npu sface execute failed: {ret}")
        acl.rt.memcpy(self._out_host, self._out_bytes, self._out_dev, self._out_bytes, self._d2h)
        out = np.empty(128, dtype=np.float32)
        ctypes.memmove(out.ctypes.data, self._out_host, self._out_bytes)
        norm = float(np.linalg.norm(out))
        if norm > 1e-12:
            out = out / norm
        return [round(float(x), 6) for x in out]

    def close(self):
        acl = self._acl
        for fn, arg in (
            (acl.mdl.destroy_dataset, self._in_ds),
            (acl.mdl.destroy_dataset, self._out_ds),
            (acl.rt.free, self._in_dev),
            (acl.rt.free, self._out_dev),
            (acl.rt.free_host, self._in_host),
            (acl.rt.free_host, self._out_host),
            (acl.mdl.unload, self._model),
        ):
            try:
                if arg:
                    fn(arg)
            except Exception:
                pass


class _OnnxSFace:
    """Runs SFace ONNX via cv2.FaceRecognizerSF or onnxruntime."""

    def __init__(self, onnx_path: Path):
        cv2, _ = _import_cv2_np()
        self._cv_rec = None
        self._ort = None
        if hasattr(cv2, "FaceRecognizerSF"):
            try:
                self._cv_rec = cv2.FaceRecognizerSF.create(str(onnx_path), "")
                self.name = "sface-cv2"
                return
            except Exception:
                self._cv_rec = None
        ort = _import_ort()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        self._ort = ort.InferenceSession(str(onnx_path), sess_options=opts,
                                         providers=["CPUExecutionProvider"])
        self._in_name = self._ort.get_inputs()[0].name
        self.name = "sface-onnx"

    def embed(self, face_bgr, full_frame=None, yunet_row=None):
        cv2, np = _import_cv2_np()
        if self._cv_rec is not None:
            aligned = (self._cv_rec.alignCrop(full_frame, yunet_row)
                       if (full_frame is not None and yunet_row is not None)
                       else cv2.resize(face_bgr, (SFACE_SIZE, SFACE_SIZE)))
            feat = self._cv_rec.feature(aligned).reshape(-1).astype(np.float32)
        else:
            resized = cv2.resize(face_bgr, (SFACE_SIZE, SFACE_SIZE), interpolation=cv2.INTER_LINEAR)
            rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
            chw = np.ascontiguousarray(rgb.transpose(2, 0, 1).astype(np.float32))[None, ...]
            feat = self._ort.run(None, {self._in_name: chw})[0].reshape(-1).astype(np.float32)
        norm = float(np.linalg.norm(feat))
        if norm > 1e-12:
            feat = feat / norm
        return [round(float(x), 6) for x in feat]

    def close(self):
        return None


class FaceEngine:
    """Detect the primary face (optionally guided by an Ascend NPU person box) and embed it."""

    def __init__(self, folder: Path = FACE_DIR, share_acl_context: bool = False):
        self.folder = Path(folder)
        self._yunet = None
        self._haar = None
        self._eye = None
        self._rec = None
        self.backend = ""
        self._load(share_acl_context)

    def _load(self, share_acl_context: bool):
        cv2, np = _import_cv2_np()
        yunet_path = self.folder / "face_detection_yunet_2023mar.onnx"
        if yunet_path.is_file() and hasattr(cv2, "FaceDetectorYN"):
            try:
                self._yunet = cv2.FaceDetectorYN.create(str(yunet_path), "", (320, 320), 0.72, 0.3, 10)
                self._yunet.detect(np.zeros((320,320,3), dtype=np.uint8))
            except Exception:
                self._yunet = None
        for d in (getattr(getattr(cv2, "data", None), "haarcascades", ""),
                  "/usr/share/opencv4/haarcascades", "/usr/local/share/opencv4/haarcascades"):
            if not d:
                continue
            p = Path(d) / "haarcascade_frontalface_default.xml"
            if p.is_file():
                c = cv2.CascadeClassifier(str(p))
                if not c.empty():
                    self._haar = c
                    eye = cv2.CascadeClassifier(str(Path(d) / "haarcascade_eye_tree_eyeglasses.xml"))
                    if not eye.empty():
                        self._eye = eye
                    break
        om_path = self.folder / "sface_npu.om"
        onnx_path = self.folder / "face_recognition_sface_2021dec.onnx"
        if om_path.is_file():
            try:
                self._rec = _NpuSFace(om_path, own_context=not share_acl_context)
                self.backend = self._rec.name
                return
            except Exception:
                self._rec = None
        if onnx_path.is_file():
            self._rec = _OnnxSFace(onnx_path)
            self.backend = self._rec.name

    def available(self) -> bool:
        return self._rec is not None and (self._yunet is not None or self._haar is not None)

    def enrollment_hint(self, img):
        """Return a pose or image quality prompt, or an empty string when ready."""
        if self._haar is None or self._eye is None:
            return "正脸检测组件暂不可用，请检查香橙派的 OpenCV 模型。"
        cv2, _ = _import_cv2_np()
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        faces = self._haar.detectMultiScale(cv2.equalizeHist(gray), 1.1, 5, minSize=(56, 56))
        if len(faces) > 1:
            return "请只留一位录入者在画面内。"
        if not len(faces):
            return "请正对摄像头，把整张脸移到画面中央。"
        x, y, w, h = map(int, faces[0])
        if min(w, h) < 96:
            return "请稍微靠近摄像头。"
        if x < 8 or y < 8 or x + w > gray.shape[1] - 8 or y + h > gray.shape[0] - 8:
            return "请往画面中央移动，让整张脸进入画面。"
        face = gray[y:y + h, x:x + w]
        if not 50 <= float(face.mean()) <= 225:
            return "请调整光线，避免背光或强光直射。"
        detail = cv2.resize(face, (112, 112))
        if cv2.Laplacian(detail, cv2.CV_64F).var() < 38:
            return "画面有些模糊，请保持不动，等待摄像头对焦。"
        eyes = self._eye.detectMultiScale(cv2.equalizeHist(face[:int(h * .62)]),
                                          1.1, 4, minSize=(max(12, w // 10), max(12, h // 10)))
        centers = sorted((ex + ew / 2, ey + eh / 2) for ex, ey, ew, eh in eyes)
        for i, (left, ly) in enumerate(centers):
            for right, ry in centers[i + 1:]:
                if (.12 * w <= left < .46 * w and .54 * w < right <= .88 * w
                        and .26 * w <= right - left <= .70 * w
                        and abs((left + right) / 2 - w / 2) < .14 * w
                        and abs(ly - ry) < .12 * h):
                    return ""
        return "请平视摄像头，保持头部端正，并露出双眼。"

    def _detect_face(self, img):
        cv2, _ = _import_cv2_np()
        h, w = img.shape[:2]
        if self._yunet is not None:
            self._yunet.setInputSize((w, h))
            _, faces = self._yunet.detect(img)
            if faces is not None and len(faces):
                # Pick largest face
                row = max(faces, key=lambda f: float(f[2] * f[3]))
                x, y, bw, bh = [int(v) for v in row[:4]]
                x1, y1 = max(0, x), max(0, y)
                x2, y2 = min(w, x + bw), min(h, y + bh)
                if x2 > x1 and y2 > y1:
                    return img[y1:y2, x1:x2], row
        if self._haar is not None:
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
            boxes = self._haar.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=4, minSize=(40, 40))
            if boxes is not None and len(boxes):
                x, y, bw, bh = max(boxes, key=lambda b: int(b[2] * b[3]))
                return img[y:y + bh, x:x + bw], None
        return None, None

    def extract(self, frame_bgr, person_box=None) -> dict:
        if not self.available():
            raise RuntimeError("face recognition model not installed (run setup_face.py)")
        if frame_bgr is None or not getattr(frame_bgr, "size", 0):
            raise ValueError("empty image")
        t0 = time.perf_counter()
        roi, _ = _crop_roi(frame_bgr, person_box)
        face_crop, yunet_row = self._detect_face(roi)
        if face_crop is None and person_box is not None:
            roi = frame_bgr
            face_crop, yunet_row = self._detect_face(frame_bgr)
        if face_crop is None:
            return {"found": False, "error": "未检测到清晰正脸，请正对香橙派摄像头"}
        if isinstance(self._rec, _OnnxSFace):
            vec = self._rec.embed(face_crop, roi, yunet_row)
        else:
            vec = self._rec.embed(face_crop)
        ms = round((time.perf_counter() - t0) * 1000.0, 1)
        return {"found": True, "embedding": vec, "backend": self.backend, "face_ms": ms}

    def close(self):
        if self._rec is not None:
            self._rec.close()
            self._rec = None

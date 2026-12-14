#!/usr/bin/env python3
"""YOLOv5s person detection on the Ascend 310B NPU.

The model at /home/HwHiAiUser/samples/notebooks/01-yolov5/yolo.om is a YOLOv5s
export for COCO's 80 classes: input [1,3,640,640] FP32, output [1,25200,85] FP32
(four box values, one objectness, eighty class scores). Only COCO class 0
(person) is reported, because the hall counts people and nothing else.

Two properties of this model are easy to "optimise" into a broken state, so
they are pinned here and worth reading before touching the pipeline:

* The input must be raw 0-255 pixel values as float32. Dividing by 255 drops
  the objectness peak from ~0.93 to ~0.0004 and nothing is ever detected: the
  graph carries no normalisation of its own.
* acl.mdl.execute() is the only usable call in this environment. execute_async()
  returns before the work is done and leaves the output buffer holding whatever
  was there before (NaN on the first call), so every result would be garbage.

`acl` is imported inside NpuDetector rather than at module scope, so this module
can still be imported on a machine without CANN; only building a detector needs
the toolkit (and the environment that set_env.sh provides).

Costs measured on the board: about 1.2 s to init ACL and load the graph, then
roughly 45 ms per frame end to end (letterbox, H2D, execute, D2H, decode). ACL
additionally spends about 3 s tearing its device objects down when the process
exits, which is why a --once run takes ~5 s of wall time while the long-running
service pays that only once per start.

The model path can be overridden with ORANGE_HALL_YOLO.

Usage (smoke test on the board):
    python3 npu_det.py /tmp/messi5.jpg [/tmp/lena.jpg ...]
"""
from __future__ import annotations

import ctypes
import os
from pathlib import Path
import sys
import time
from typing import NamedTuple

import cv2
import numpy as np

DEFAULT_MODEL_PATH = "/home/HwHiAiUser/samples/notebooks/01-yolov5/yolo.om"

INPUT_SIZE = 640                              # the graph is fixed at 640x640
INPUT_BYTES = 1 * 3 * INPUT_SIZE * INPUT_SIZE * 4
OUTPUT_SHAPE = (1, 25200, 85)
OUTPUT_NUMEL = 1 * 25200 * 85
OUTPUT_BYTES = OUTPUT_NUMEL * 4
PAD_COLOR = 114                               # YOLOv5's letterbox grey
PERSON_CLASS = 0                              # COCO: person
MIN_SIDE = 16                                 # smaller frames hold no person
DEFAULT_CONF = 0.25
DEFAULT_IOU = 0.45


class NpuUnavailable(RuntimeError):
    """The NPU backend cannot be used; the caller should fall back to Haar."""


class Detection(NamedTuple):
    """One person, in the coordinates of the frame handed to detect()."""

    box: tuple[float, float, float, float]    # x1, y1, x2, y2 in pixels
    conf: float


def default_model_path() -> str:
    """The .om to load: ORANGE_HALL_YOLO wins, else the demo notebook copy."""
    return os.environ.get("ORANGE_HALL_YOLO") or DEFAULT_MODEL_PATH


def _load_acl():
    """Import CANN's Python bindings, turning a missing toolkit into one error."""
    try:
        import acl as acl_module                # noqa: PLC0415 - optional by design
    except ImportError as ex:
        raise NpuUnavailable(
            "cannot import acl ({}); run "
            "`source /usr/local/Ascend/ascend-toolkit/set_env.sh` first".format(ex)
        ) from ex
    return acl_module


def letterbox(frame, size: int = INPUT_SIZE, color: int = PAD_COLOR):
    """Scale the frame into a square canvas, keeping its aspect ratio.

    Returns the padded canvas, the scale factor actually used and the (left,
    top) offset of the image inside it, which is what turns a box back into
    original-frame pixels.
    """
    height, width = frame.shape[:2]
    if height <= 0 or width <= 0:
        raise ValueError("empty frame")
    scale = min(size / height, size / width)
    new_h, new_w = max(1, int(round(height * scale))), max(1, int(round(width * scale)))
    resized = cv2.resize(frame, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
    canvas = np.full((size, size, 3), color, dtype=np.uint8)
    top, left = (size - new_h) // 2, (size - new_w) // 2
    canvas[top:top + new_h, left:left + new_w] = resized
    return canvas, scale, (left, top)


def preprocess(frame):
    """BGR frame -> contiguous float32 CHW with 0-255 values (never 0-1)."""
    if frame.ndim == 2:                        # a grey frame still works
        frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
    elif frame.shape[2] == 4:
        frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
    canvas, scale, pad = letterbox(frame)
    rgb = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB)
    # No division by 255 here: the graph expects the raw byte range (see module
    # docstring). np.float32 without scaling is the whole point of this line.
    chw = np.ascontiguousarray(rgb.transpose(2, 0, 1).astype(np.float32))
    return chw, scale, pad


def unletterbox(box, scale: float, pad: tuple[int, int]):
    """Map one 640x640 box back to the original frame."""
    left, top = pad
    x1, y1, x2, y2 = box
    return ((x1 - left) / scale, (y1 - top) / scale,
            (x2 - left) / scale, (y2 - top) / scale)


def decode(output, conf: float = DEFAULT_CONF, iou: float = DEFAULT_IOU,
           want_class: int = PERSON_CLASS):
    """Turn the raw [1,25200,85] tensor into person boxes after NMS.

    YOLOv5's score for a class is objectness * class probability, so the boxes
    that survive are the ones whose final score beats `conf`; NMS then removes
    the duplicates that the three detection heads produce for one person.
    """
    predictions = output[0]
    objectness = predictions[:, 4]
    candidates = predictions[objectness > conf]
    if not len(candidates):
        return []
    class_scores = candidates[:, 5:]
    class_ids = class_scores.argmax(axis=1)
    scores = class_scores[np.arange(len(candidates)), class_ids] * candidates[:, 4]
    keep = (scores > conf) & (class_ids == want_class)
    if not keep.any():
        return []
    candidates, scores = candidates[keep], scores[keep]
    centre_x, centre_y = candidates[:, 0], candidates[:, 1]
    width, height = candidates[:, 2], candidates[:, 3]
    x1, y1 = centre_x - width / 2, centre_y - height / 2
    boxes = np.stack([x1, y1, x1 + width, y1 + height], axis=1)
    kept = cv2.dnn.NMSBoxes(boxes.tolist(), scores.tolist(), conf, iou)
    indices = np.array(kept).flatten().tolist() if len(kept) else []
    return [(boxes[i].tolist(), float(scores[i])) for i in indices]


class NpuDetector:
    """A YOLOv5s person detector living on the NPU.

    Construction does everything that can fail -- acl init, device context,
    model load, buffer allocation -- and raises NpuUnavailable when any step
    does, so the caller can decide whether to fall back instead of quietly
    counting zero people forever.

    Use it as a context manager, or call close() when done: the device memory,
    the host buffers and the context are all released there.
    """

    def __init__(self, model_path: str | None = None, conf: float = DEFAULT_CONF,
                 iou: float = DEFAULT_IOU) -> None:
        self.model_path = model_path or default_model_path()
        self.conf = float(conf)
        self.iou = float(iou)
        self.last_infer_ms = 0.0              # end to end, preprocessing included
        self.last_obj_max = 0.0               # peak objectness, for diagnostics
        self._acl = None
        self._initialised = False
        self._closed = False
        self._h2d = 1
        self._d2h = 2
        self._ctx = None
        self._model = None
        self._desc = None
        self._in_dev = 0
        self._out_dev = 0
        self._in_host = 0
        self._out_host = 0
        self._in_ds = None
        self._out_ds = None
        try:
            self._open()
        except BaseException:                 # free whatever was already taken
            self.close()
            raise

    # -- setup ------------------------------------------------------------

    def _open(self) -> None:
        """Every allocation the detector needs, in the order ACL requires."""
        if not Path(self.model_path).is_file():
            raise NpuUnavailable("model not found: {}".format(self.model_path))
        acl = _load_acl()
        self._acl = acl
        # Names and return conventions differ between CANN releases, so the
        # direction constants are looked up with the documented fallbacks.
        self._h2d = getattr(acl.rt, "memcpy_host_to_device", 1)
        self._d2h = getattr(acl.rt, "memcpy_device_to_host", 2)

        self._must(acl.init(), "acl.init")
        self._initialised = True
        self._must(acl.rt.set_device(0), "set_device")
        self._ctx = self._must(acl.rt.create_context(0), "create_context")
        self._model = self._must(acl.mdl.load_from_file(self.model_path), "load model")
        # create_desc returns the descriptor itself, not a (value, ret) pair.
        self._desc = acl.mdl.create_desc()
        if self._desc is None:
            raise NpuUnavailable("create_desc returned nothing")
        self._must(acl.mdl.get_desc(self._desc, self._model), "get_desc")

        self._in_dev = self._must(acl.rt.malloc(INPUT_BYTES, 0), "malloc in")
        self._out_dev = self._must(acl.rt.malloc(OUTPUT_BYTES, 0), "malloc out")
        self._in_host = self._must(acl.rt.malloc_host(INPUT_BYTES), "malloc_host in")
        self._out_host = self._must(acl.rt.malloc_host(OUTPUT_BYTES), "malloc_host out")

        self._in_ds = acl.mdl.create_dataset()
        self._must(acl.mdl.add_dataset_buffer(
            self._in_ds, self._data_buffer(self._in_dev, INPUT_BYTES)), "add in buffer")
        self._out_ds = acl.mdl.create_dataset()
        self._must(acl.mdl.add_dataset_buffer(
            self._out_ds, self._data_buffer(self._out_dev, OUTPUT_BYTES)), "add out buffer")

    def _must(self, result, what: str):
        """Unpack ACL's (value, ret) or bare ret and raise on a non-zero code."""
        if isinstance(result, tuple):
            value, ret = result[0], result[-1]
        else:
            value, ret = result, 0
        if ret != 0:
            raise NpuUnavailable("{}: ret={} {}".format(what, ret, self._error()))
        return value

    def _error(self) -> str:
        """ACL's last error message, or an empty string if the API lacks it."""
        getter = getattr(self._acl, "get_recent_err_msg", None)
        if getter is None:
            return ""
        try:
            return str(getter())
        except Exception:                     # noqa: BLE001 - diagnostics only
            return ""

    def _data_buffer(self, device_ptr: int, size: int):
        """Wrap a device pointer as a data buffer, whatever this build calls it."""
        maker = getattr(self._acl, "create_data_buffer", None)
        if maker is None:                     # older CANN keeps it under acl.mdl
            maker = self._acl.mdl.create_data_buffer
        buffer = maker(device_ptr, size)
        if isinstance(buffer, tuple):          # some builds return (buffer, ret)
            buffer = self._must(buffer, "create_data_buffer")
        return buffer

    # -- inference --------------------------------------------------------

    def _memcpy(self, destination, destination_size: int, source, source_size: int,
                direction: int, what: str) -> None:
        self._must(self._acl.rt.memcpy(destination, destination_size, source,
                                       source_size, direction), what)

    def _infer(self, chw: np.ndarray) -> np.ndarray:
        """Copy one prepared frame in, run the graph, copy the tensor back."""
        # The host side must be an int pointer, so the frame is memmoved into
        # the pinned host buffer instead of being handed to acl.rt.memcpy.
        ctypes.memmove(self._in_host, chw.ctypes.data, INPUT_BYTES)
        self._memcpy(self._in_dev, INPUT_BYTES, self._in_host, INPUT_BYTES,
                     self._h2d, "H2D")
        self._must(self._acl.mdl.execute(self._model, self._in_ds, self._out_ds),
                   "execute")
        self._memcpy(self._out_host, OUTPUT_BYTES, self._out_dev, OUTPUT_BYTES,
                     self._d2h, "D2H")
        output = np.empty(OUTPUT_NUMEL, dtype=np.float32)
        ctypes.memmove(output.ctypes.data, self._out_host, OUTPUT_BYTES)
        return output.reshape(OUTPUT_SHAPE)

    def detect(self, frame_bgr: np.ndarray) -> list[Detection]:
        """People in one BGR (or grey) frame, in that frame's own pixels."""
        if self._closed:
            raise NpuUnavailable("detector is closed")
        if frame_bgr is None or not getattr(frame_bgr, "size", 0):
            return []
        # A one- or two-pixel frame is not a camera glitch worth resizing: it
        # cannot hold a person, and OpenCV refuses such degenerate strides.
        if min(frame_bgr.shape[0], frame_bgr.shape[1]) < MIN_SIDE:
            return []
        started = time.perf_counter()
        chw, scale, pad = preprocess(frame_bgr)
        output = self._infer(chw)
        self.last_infer_ms = (time.perf_counter() - started) * 1000.0
        self.last_obj_max = float(output[0, :, 4].max())
        return [Detection(box=unletterbox(box, scale, pad), conf=score)
                for box, score in decode(output, self.conf, self.iou)]

    def count(self, frame_bgr: np.ndarray) -> int:
        """How many people are in the frame; the only thing the hall needs."""
        return len(self.detect(frame_bgr))

    # -- teardown ---------------------------------------------------------

    def close(self) -> None:
        """Release every handle, in reverse order. Safe to call twice."""
        if self._closed:
            return
        self._closed = True
        acl = self._acl
        if acl is None:
            return

        def attempt(function, *arguments) -> None:
            try:
                function(*arguments)
            except Exception:                 # noqa: BLE001 - never mask the cause
                pass

        for dataset in (self._in_ds, self._out_ds):
            if dataset is not None:
                attempt(acl.mdl.destroy_dataset, dataset)
        for pointer in (self._in_dev, self._out_dev):
            if pointer:
                attempt(acl.rt.free, pointer)
        for pointer in (self._in_host, self._out_host):
            if pointer:
                attempt(acl.rt.free_host, pointer)
        if self._desc is not None:
            attempt(acl.mdl.destroy_desc, self._desc)
        if self._model is not None:
            attempt(acl.mdl.unload, self._model)
        if self._ctx is not None:
            attempt(acl.rt.destroy_context, self._ctx)
        if self._initialised:
            attempt(acl.rt.reset_device, 0)
            attempt(acl.finalize)
        self._in_ds = self._out_ds = None
        self._desc = self._model = self._ctx = None
        self._in_dev = self._out_dev = self._in_host = self._out_host = 0

    def __enter__(self) -> "NpuDetector":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    def __del__(self) -> None:
        # A forgotten close() should still hand the device back; the guard in
        # close() makes this harmless after a normal shutdown.
        try:
            self.close()
        except Exception:                     # noqa: BLE001 - interpreter shutdown
            pass


def main(argv: list[str] | None = None) -> int:
    """Detect people in still images; a smoke test for the board."""
    paths = list(sys.argv[1:] if argv is None else argv)
    if not paths:
        print("usage: python3 npu_det.py <image> [image ...]", flush=True)
        return 2
    try:
        with NpuDetector() as detector:
            for path in paths:
                frame = cv2.imread(path)
                if frame is None:
                    print("{}: unreadable".format(path), flush=True)
                    continue
                detections = detector.detect(frame)
                print("{:20} {}x{} persons={:2d} {:6.1f}ms obj_max={:.3f}".format(
                    Path(path).name, frame.shape[1], frame.shape[0],
                    len(detections), detector.last_infer_ms,
                    detector.last_obj_max), flush=True)
                for detection in detections[:5]:
                    print("    box={} conf={:.3f}".format(
                        [round(value) for value in detection.box], detection.conf),
                        flush=True)
    except NpuUnavailable as ex:
        print("npu unavailable: {}".format(ex), flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

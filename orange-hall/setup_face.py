#!/usr/bin/env python3
"""Download face detection (YuNet) & recognition (SFace) models for Orange Pi AI Pro.

Installs into ~/.local/share/orange-speech/face/.
If Huawei Ascend `atc` compiler is available, pass `--compile-om` to also build
`sface_npu.om` for direct Ascend 310B4 NPU execution (otherwise SFace runs on
OpenCV/ONNXRuntime alongside Ascend NPU YOLOv5s person detection).
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request

from face_rec import FACE_DIR

MIRROR = os.environ.get("HF_ENDPOINT", "https://hf-mirror.com").rstrip("/")
FILES = (
    (f"{MIRROR}/opencv/face_detection_yunet/resolve/main/face_detection_yunet_2023mar.onnx",
     "face_detection_yunet_2023mar.onnx"),
    (f"{MIRROR}/opencv/face_recognition_sface/resolve/main/face_recognition_sface_2021dec.onnx",
     "face_recognition_sface_2021dec.onnx"),
)


def download(url: str, dest: Path) -> None:
    print("downloading", url, "->", dest, flush=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "orange-hall/1.0"})
    with urllib.request.urlopen(req, timeout=180) as res, open(tmp, "wb") as out:
        total = 0
        while True:
            chunk = res.read(1 << 16)
            if not chunk:
                break
            out.write(chunk)
            total += len(chunk)
    os.replace(tmp, dest)
    print(f"saved {dest.name} ({total / (1024 * 1024):.2f} MB)", flush=True)


def compile_om() -> None:
    atc = shutil.which("atc")
    if not atc:
        print("atc not in PATH (run `source /usr/local/Ascend/ascend-toolkit/set_env.sh` first)", flush=True)
        return
    src = FACE_DIR / "face_recognition_sface_2021dec.onnx"
    out = FACE_DIR / "sface_npu"
    cmd = [
        atc,
        f"--model={src}",
        "--framework=5",
        f"--output={out}",
        "--input_format=NCHW",
        "--input_shape=data:1,3,112,112",
        "--soc_version=Ascend310B4",
    ]
    print("running:", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=False)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--compile-om", action="store_true",
                        help="also compile SFace ONNX to Ascend310B4 .om via atc")
    args = parser.parse_args()
    FACE_DIR.mkdir(parents=True, exist_ok=True)
    for url, name in FILES:
        dest = FACE_DIR / name
        if dest.is_file() and dest.stat().st_size > 1024:
            print("exists:", dest, flush=True)
            continue
        download(url, dest)
    if args.compile_om:
        compile_om()
    try:
        from face_rec import FaceEngine
        eng = FaceEngine(FACE_DIR)
        print("OK face engine:", eng.backend, "available=", eng.available(), flush=True)
        eng.close()
        return 0 if eng.available() else 1
    except Exception as ex:
        print("face engine self-test failed:", type(ex).__name__, ex, flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())

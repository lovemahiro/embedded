"""Install pinned CPU models alongside the existing Orange Hall speech pack."""
import json
import platform
import shutil
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from setup_speech import ROOT, fetch

WHEELS = [
    ("sherpa-onnx-core","2.0.4","a3660eb06de68740740877fc9362ef871f2ea37f9bc4b9daf1b6309f5ede54a0"),
    ("sherpa-onnx","2.0.4","632fd9867cc35c6fe2541574659b0377313769f0db1804286491b4501c55a36e"),
    ("pypinyin","0.55.0","d53b1e8ad2cdb815fb2cb604ed3123372f5a28c6f447571244aca36fc62a286f")
]
MODELS = [
    ("zipformer","streaming-zipformer-small-ctc-zh-int8-2025-04-01",
     "b3b309f7ce4a737195fcc6963ea19b0653a7d3401580af5ae0d3e284cbb71f0b"),
    ("sensevoice","sense-voice-zh-en-ja-ko-yue-int8-2024-07-17",
     "7d1efa2138a65b0b488df37f8b89e3d91a60676e416f515b952358d83dfd347e")
]


def install():
    target = ROOT/"asr-plus"
    if target.exists():
        raise SystemExit(f"Already installed: {target}")
    if not ROOT.is_dir() or sys.version_info[:2] != (3,10) or platform.machine() != "aarch64":
        raise SystemExit("Run setup_speech.py first on the Ubuntu ARM64 Python 3.10 board")
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        work = Path(tmp)
        dest = work/"plus"
        for name, version, digest in WHEELS:
            with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=45) as fp:
                release = json.load(fp)
            url = next(f["url"] for f in release["urls"] if f["digests"]["sha256"] == digest)
            fetch(url,work/"package.whl",digest)
            with zipfile.ZipFile(work/"package.whl") as z:
                z.extractall(dest/"lib")
        for name, model, digest in MODELS:
            base = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
            fetch(base+"sherpa-onnx-"+model+".tar.bz2",work/"model.tar.bz2",digest)
            folder = dest/name
            folder.mkdir()
            with tarfile.open(work/"model.tar.bz2","r|bz2") as bundle:
                for item in bundle:
                    leaf = Path(item.name).name
                    if item.isfile() and leaf in {"model.int8.onnx","tokens.txt","LICENSE"}:
                        with bundle.extractfile(item) as src, (folder/leaf.replace(".int8","")).open("wb") as dst:
                            shutil.copyfileobj(src,dst)
            if not all((folder/file).is_file() for file in ("tokens.txt","model.onnx")):
                raise ValueError("Incomplete model: "+model)
        dest.rename(target)


if __name__ == "__main__":
    install()

"""Optional installer for the tested Ubuntu 22.04 aarch64 / CPython 3.10 target."""
import hashlib
import json
from pathlib import Path
import platform
import shutil
import sys
import tempfile
import urllib.request
import zipfile

ROOT = Path.home()/".local/share/orange-speech"
VOICE = "https://huggingface.co/rhasspy/piper-voices/resolve/main/zh/zh_CN/huayan/medium/zh_CN-huayan-medium.onnx"
ASR = "https://alphacephei.com/vosk/models/vosk-model-small-cn-0.22.zip"
WHEELS = [
    ("numpy", "1.26.4", "d209d8969599b27ad20994c8e41936ee0964e6da07478d6c35016bc386b66ad4"),
    ("onnxruntime", "1.22.1", "b89ddfdbbdaf7e3a59515dee657f6515601d55cb21a0f0f48c81aefc54ff1b73"),
    ("piper-tts", "1.3.0", "8d39f85c3f4b6ade512976849579344fc72595ec613f374dbcf8521716398907"),
    ("vosk", "0.3.45", "54efb47dd890e544e9e20f0316413acec7f8680d04ec095c6140ab4e70262704")
]


def fetch(url, target, sha):
    print("Downloading",target.name,flush=True)
    with urllib.request.urlopen(url, timeout=90) as res, target.open("wb") as out:
        shutil.copyfileobj(res,out)
    if hashlib.sha256(target.read_bytes()).hexdigest()!=sha:
        raise ValueError("Unexpected checksum for "+target.name)


def install():
    if sys.version_info[:2]!=(3,10) or platform.machine()!="aarch64" or sys.platform!="linux":
        raise SystemExit("Requires aarch64 Linux with CPython 3.10")
    if ROOT.exists():
        raise SystemExit(f"Already exists, left unchanged: {ROOT}")
    ROOT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
        work=Path(tmp)
        dest=work/"orange-speech"
        dest.mkdir()
        for name,version,sha in WHEELS:
            with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json",timeout=45) as fp:
                release=json.load(fp)
            url=next(f["url"] for f in release["urls"] if f["digests"]["sha256"]==sha)
            file=work/(name+".whl")
            fetch(url,file,sha)
            with zipfile.ZipFile(file) as z:
                z.extractall(dest/"lib")
        fetch(ASR,work/"vosk.zip","3af8b0e7e0f835ae9d414ce5df580237a3cfb08d586c9fbbb0f7ff29ad5b14ba")
        with zipfile.ZipFile(work/"vosk.zip") as z:
            z.extractall(dest)
        fetch(VOICE,dest/"voice.onnx","9929917bf8cabb26fd528ea44d3a6699c11e87317a14765312420be230be0f3d")
        fetch(VOICE+".json",dest/"voice.onnx.json","d521dc45504a8ccc99e325822b35946dd701840bfb07e3dbb31a40929ed6a82b")
        dest.rename(ROOT)
    print("Installed",ROOT)


if __name__=="__main__":
    install()

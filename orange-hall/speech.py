"""Optional local Mandarin speech. No visitor audio is stored on disk."""
import ctypes as ct
import io
import json
import os
import re
from pathlib import Path
import sys
import threading
import wave

ROOT = Path(os.environ.get("ORANGE_SPEECH", Path.home()/".local/share/orange-speech"))
sys.path.insert(0, str(ROOT/"lib"))


def correct_transcript(text):
    """Restrict homophone corrections to campus contexts. User still confirms."""
    if re.search("成绩|证明|文件|打印机", text):
        text = text.replace("打应", "打印").replace("成绩但", "成绩单")
    if "图书" in text:
        text = re.sub("建树|解数", "借书", text)
    if "校园网" in text:
        text = text.replace("连其校园网", "连接校园网")
    text = re.sub("学生证正(?=丢|遗失|补办)", "学生证", text)
    if "心理咨询" in text:
        text = text.replace("与说", "预约")
    text = re.sub(r"((?:学费|住宿费)怎么)叫([呢啊吗]?)$", r"\1交\2", text)
    return re.sub(r"(申请|办理)(?:推送|推溯)([呢啊吗]?)$", r"\1退宿\2", text)


class Recognizer:
    def __init__(self):
        lib = ct.CDLL(str(ROOT/"lib/vosk/libvosk.so"))
        p, s, i = ct.c_void_p, ct.c_char_p, ct.c_int
        for name, ret, args in [
            ("set_log_level", None, [i]), ("model_new", p, [s]),
            ("recognizer_new", p, [p, ct.c_float]),
            ("recognizer_accept_waveform", i, [p, s, i]),
            ("recognizer_result", s, [p]), ("recognizer_final_result", s, [p]),
            ("recognizer_free", None, [p])
        ]:
            func = getattr(lib, "vosk_"+name)
            func.restype, func.argtypes = ret, args
        lib.vosk_set_log_level(-1)
        self.lib = lib
        self.model = lib.vosk_model_new(os.fsencode(ROOT/"vosk-model-small-cn-0.22"))
        if not self.model:
            raise RuntimeError("Chinese speech model unavailable")

    def decode(self, pcm):
        lib = self.lib
        rec = lib.vosk_recognizer_new(self.model, 16000)
        if not rec:
            raise RuntimeError("ASR unavailable")
        try:
            words = []
            for i in range(0, len(pcm), 4000):
                chunk = pcm[i:i+4000]
                result = lib.vosk_recognizer_accept_waveform(rec, chunk, len(chunk))
                if result < 0:
                    raise ValueError("Invalid audio")
                if result:
                    words.append(json.loads(lib.vosk_recognizer_result(rec))["text"])
            words.append(json.loads(lib.vosk_recognizer_final_result(rec))["text"])
            return correct_transcript("".join(words).replace(" ", "")[:120])
        finally:
            lib.vosk_recognizer_free(rec)


class Voice:
    def __init__(self):
        from piper import PiperVoice
        self.voice = PiperVoice.load(str(ROOT/"voice.onnx"))

    def encode(self, text):
        buf = io.BytesIO()
        with wave.open(buf, "wb") as f:
            for k, chunk in enumerate(self.voice.synthesize(text)):
                if not k:
                    f.setparams((1, 2, chunk.sample_rate, 0, "NONE", "NONE"))
                f.writeframes(chunk.audio_int16_bytes)
        return buf.getvalue()


def phrases(data):
    result = {}
    for n, item in enumerate(data["faq"]):
        txt = item["answer"]
        if item["place"] != "C07":
            txt += "请准备：" + item["needs"] + "。"
        else:
            for a,b in [("8:30","八点半"),("11:30","十一点半"),("14:30","两点半"),("17:30","五点半")]:
                txt = txt.replace(a,b)
        result[str(n)] = txt
    for p in data["places"]:
        code = p["id"]
        n = int(code[1:])-1
        row = 0 if code[0]=="A" else 1+n//3
        left = n<3 if row==0 else code[0]=="B"
        direction = "左" if left else "右"
        start = "从南入口沿中间过道直行到" + ["最里面的","第二条","第一条"][row] + "横向通道" if row<3 else "在南入口"
        number = code[0] + "区，" + str(n+1) + "号窗口"
        result["r"+code] = f'{start}，向{direction}转。{p["name"]}在通道北侧，{number}。'
    return result

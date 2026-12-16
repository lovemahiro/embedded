"""Optional local ASR engines. Models and the ARM64 runtime live outside Git."""
import re
import sys
from threading import Lock, Timer

from speech import ROOT

HOME = ROOT / "asr-plus"


def runtime():
    path = str(HOME / "lib")
    if path not in sys.path:
        sys.path.insert(0, path)
    import sherpa_onnx
    return sherpa_onnx


def samples(pcm):
    import numpy as np
    return np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768


def options(name, threads):
    folder = HOME / name
    for file in ("model.onnx", "tokens.txt"):
        if not (folder / file).is_file():
            raise FileNotFoundError(folder / file)
    return dict(tokens=str(folder/"tokens.txt"), num_threads=threads)


def clean(text):
    return re.sub(r"\s+", "", text).strip("。？！,.!?，")[:120]


class Final:
    def __init__(self, name):
        args = options(name, 3)
        model = str(HOME/name/"model.onnx")
        factory = runtime().OfflineRecognizer
        if name == "paraformer":
            self.engine = factory.from_paraformer(paraformer=model, **args)
        elif name == "sensevoice":
            self.engine = factory.from_sense_voice(model=model, language="zh", use_itn=True, **args)
        else:
            raise ValueError(name)
        self.name = name

    def decode(self, pcm):
        stream = self.engine.create_stream()
        stream.accept_waveform(16000, samples(pcm))
        self.engine.decode_stream(stream)
        return clean(stream.result.text)


class Captions:
    """One decoder per utterance. Audio chunks are never written to disk."""
    def __init__(self):
        args = options("zipformer", 2)
        self.engine = runtime().OnlineRecognizer.from_zipformer2_ctc(
            model=str(HOME/"zipformer/model.onnx"), **args)
        self.lock = Lock()
        self.sessions = {}

    def discard(self, key):
        with self.lock:
            state = self.sessions.pop(key, None)
            if state:
                state[2].cancel()

    def feed(self, key, pcm):
        with self.lock:
            if key not in self.sessions:
                if len(self.sessions) >= 4:
                    raise RuntimeError("caption capacity")
                expiry = Timer(22, self.discard, args=(key,))
                expiry.daemon = True
                self.sessions[key] = [self.engine.create_stream(), 0, expiry]
                expiry.start()
            state = self.sessions[key]
            state[1] += len(pcm)
            if state[1] > 480000:
                raise ValueError("utterance too long")
            stream = state[0]
            stream.accept_waveform(16000, samples(pcm))
            while self.engine.is_ready(stream):
                self.engine.decode_stream(stream)
            return clean(self.engine.get_result(stream))


class CampusTerms:
    """Only replace exact, unambiguous syllable matches, longest term first."""
    def __init__(self, data, offices=None):
        runtime()
        from pypinyin import lazy_pinyin
        self.pinyin = lambda text: lazy_pinyin(text, errors=lambda s: list(s))
        terms = {"统一身份认证", "助学贷款", "成绩单", "心理咨询", "学生证", "新生报到",
                 "校园网", "校园卡", "助学金", "三方协议", "打印成绩单",
                 "立德楼", "鉴主教学楼", "鉴一教学楼", "鉴二教学楼", "鉴三教学楼", "鉴四教学楼",
                 "韵苑食堂", "雅苑食堂", "智苑食堂", "越苑食堂", "西院食堂",
                 "南湖图书馆", "西院图书馆", "东院图书馆", "保卫处办公楼", "就业大楼",
                 "第一行政楼", "研究生院", "东院校医院", "南湖医务室", "学生事务大厅",
                 "本科生院", "网络信息中心", "户政室", "马房山", "博学广场", "伯乐山"}
        for place in data["places"]:
            terms.add(place["name"])
            terms.update(place.get("aliases", []))
        for faq in data["faq"]:
            terms.update(faq.get("aliases", []))
        for off in (offices.get("offices", []) if isinstance(offices, dict) else (offices or [])):
            if not isinstance(off, dict):
                continue
            for key in ("building", "office"):
                val = str(off.get(key) or "").split("（")[0].strip()
                if val:
                    terms.add(val)
            terms.update(off.get("aliases", []))
        index = {}
        for term in terms:
            if re.fullmatch("[一-龥]{3,10}", term):
                key = tuple(self.pinyin(term))
                index.setdefault(key, set()).add(term)
        self.terms = {k:next(iter(v)) for k,v in index.items() if len(v)==1}
        # Search aliases can be misspellings. Resolve ties using an official
        # window name only if exactly one canonical spelling exists.
        names = {p["name"] for p in data["places"]}
        for key, variants in index.items():
            official = variants & names
            if len(official) == 1:
                self.terms[key] = next(iter(official))
        self.sizes = sorted({len(k) for k in self.terms}, reverse=True)
        # Two-syllable words require a nearby subject to avoid general substitutions.
        self.short = [(self.pinyin(word), word, re.compile(context)) for word,context in (
            ("新生", "报到|报道|录取|入学|校园卡|迎新"),
            ("这学期", "选课|课表|成绩|课程"), ("学期", "选课|课表|成绩|课程"),
            ("挂失", "校园卡|一卡通|学生证|补卡"),
            ("退宿", "申请|办理|宿舍|住宿|寝室"), ("缓考", "申请|考试|课程"),
            ("借书", "图书|借阅"), ("预约", "心理咨询|简历指导"),
            ("盖章", "协议|证明|成绩单"), ("钱包", "捡到|拾到|招领"),
            ("几点", "开门|关门|开放|下班|上班|营业"),
            ("户政", "保卫处|户口|迁移|证明"),
            ("立德", "楼|大厅|南湖|心理|招办"))]

    def fix(self, text):
        if not text:
            return text
        sounds = self.pinyin(text)
        if len(sounds) != len(text):
            return text
        i = 0
        while i < len(text):
            for size in self.sizes:
                if i+size > len(text):
                    continue
                word = self.terms.get(tuple(sounds[i:i+size]))
                if word:
                    text = text[:i]+word+text[i+size:]
                    i += size
                    break
            else:
                i += 1
        for syllables, word, context in self.short:
            if context.search(text):
                size = len(word)
                for i in range(len(text)-size+1):
                    if sounds[i:i+size] == syllables:
                        text = text[:i]+word+text[i+size:]
        return text

def transcribe(engines, pcm):
    """Caller holds the final decoding lock. Allow a missing or failed new engine."""
    final = engines.get("final")
    text = ""
    if final:
        try:
            text = final.decode(pcm)
        except Exception:
            if "asr" not in engines:
                raise
    if not text and "asr" in engines:
        text = engines["asr"].decode(pcm)
        engine = "vosk"
    elif final:
        engine = final.name
    else:
        raise RuntimeError("Speech model unavailable")
    fixed = engines["terms"].fix(text) if "terms" in engines else text
    return {"text": fixed, "engine": engine, "corrected": fixed != text}

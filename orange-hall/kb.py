"""In-memory BM25 retrieval over the hall catalog. Standard library only.

Chinese text is tokenised without a third-party segmenter: a run of Han
characters yields its single characters plus every adjacent pair, which keeps
short spoken queries useful while staying dependency free.

Ranking applies five rules in order, and each one exists because a plain BM25
run over fifty short documents got a real question wrong:

1. A bare code (``B01``, ``c05``, ``Q07``) returns that entry with a fixed high
   score, so the contract never drifts with corpus statistics. Both the catalog
   ids and the derived faq ids are in the map.
2. Interrogative filler is dropped from queries and documents alike; in a small
   corpus ``什么`` or ``里查`` carries a high IDF and would outrank the subject.
   Generic verbs (``申请`` / ``办理`` / ``办`` / ``流程`` / ``手续``) are blanked
   in the query only, so a question whose subject is outside the catalog is not
   answered by the nearest "how to apply" entry.
3. An entry heading counts twice, aliases and body once, so a title match beats
   a long alias list.
4. A document that shares only single characters with the question is dropped,
   since single characters carry no subject; a question about a location then
   favours a window over a page of text.
5. A query found verbatim inside an entry earns a bounded bonus, a window code
   inside a longer question boosts that window, and anything still below
   ``MIN_SCORE`` is reported as no answer.

The index lives in module state and is rebuilt when the catalog or the admin
overrides change, so every read is guarded by a lock.
"""
import math
import re
import threading

K1 = 1.5
B = 0.75
CHAR_WEIGHT = 0.35        # single characters are noisier than adjacent pairs
MIN_SCORE = 3.0           # below this the query counts as unanswered
HEADING_WEIGHT = 2        # name / title term frequency multiplier
EXACT_SCORE = 100.0       # fixed score for a bare code query
EXACT_LITERAL = 5.0       # extra when the code also appears in the entry text
VERBATIM_BOOST = 0.8      # per character of a verbatim query match
VERBATIM_CAP = 6.0
CODE_BOOST = 5.0          # a window code written inside a longer question
LOCATION_BOOST = 1.15     # "where is ..." favours a window over a page of text
QUERY_LIMIT = 200         # longest accepted query, in characters
PLACE_EXTRA = ("office", "location", "phone", "hours", "note", "source")
FIELDS = {"place": ("name", "aliases") + PLACE_EXTRA,
          "faq": ("title", "answer", "needs", "place", "aliases")}

# Applied to both sides of the index, so a question word can never be a match.
STOPWORDS = frozenset("""
什么 什么名 么名 在哪 哪里 哪儿 哪个 哪些 怎么 怎样 怎么样 怎么办 如何 为什么
多少 多久 几个 几号 几点 是不是 有没有 是谁 请问 一下 告诉 知道
谁 吗 呢 吧 啊 嘛 呀 哦 嗯 什 么 哪 咋
""".split())
# Generic verbs that name no subject on their own. "怎么申请社团" or "我要办护照"
# would otherwise be answered by the nearest "how to apply" entry, so they are
# blanked in the query only - documents keep them, and a query that still holds
# its subject ("助学金怎么申请") is untouched. Longest first, so 办理 precedes 办.
FILLER_PHRASES = ("办理", "申请", "流程", "手续", "需要", "材料", "带什么", "办")
UNSUPPORTED = re.compile(r"多少钱|价格|费用多少|收费标准|多少元|电话|几天办好|多久|代办|食堂|菜单")


def normalize(text):
    for wrong, right in (("打应", "打印"), ("成绩但", "成绩单"), ("校圆卡", "校园卡")):
        text = text.replace(wrong, right)
    # The word 丢了 is common to several FAQs. Keep the lost item's name
    # next to the action even when the speaker reverses the word order.
    if re.search(r"丢|遗失|不见|补办", text) and not re.search(r"捡到|拾到|解挂|找到了", text):
        card = re.search(r"校园卡|饭卡|一卡通|学生证", text)
        if card:
            text += " 补办" + ("学生证" if card[0] == "学生证" else "校园卡")
    return text


# A question about a place wants the window, not a paragraph that mentions it.
LOCATION_WORDS = ("在哪", "哪里", "哪儿", "怎么走", "怎么去", "去往", "路线", "位置",
                  "几号", "哪个窗口", "带我去", "带我")

_LOCK = threading.Lock()
_BASE = {}                # original catalog loaded from hall.json
_OVERRIDES = {}           # id -> {"type": str, "payload": dict}
_ITEMS = []               # merged entries, catalog order first
_DOCS = []                # index rows built from _ITEMS
_IDF = {}
_AVGDL = 1.0


def _is_han(char):
    return "\u4e00" <= char <= "\u9fff"


def tokens(text, drop_stopwords=True):
    """Split text into Han characters, adjacent Han pairs and ascii words."""
    out = []
    han, word = [], []

    def flush_han():
        out.extend(han)
        out.extend(han[i] + han[i + 1] for i in range(len(han) - 1))
        han.clear()

    def flush_word():
        if word:
            out.append("".join(word).lower())
            word.clear()

    for char in str(text or ""):
        if _is_han(char):
            flush_word()
            han.append(char)
        elif char.isalnum():
            flush_han()
            word.append(char)
        else:
            flush_han()
            flush_word()
    flush_han()
    flush_word()
    if drop_stopwords:
        return [token for token in out if token not in STOPWORDS]
    return out


def _flat(text):
    """Letters and digits only, lower case, for literal whole query matching."""
    return "".join(char for char in str(text) if char.isalnum()).lower()


def _query_text(text):
    """Blank out generic verbs in a query, so no bigram spans the gap."""
    for phrase in FILLER_PHRASES:
        if phrase in text:
            text = text.replace(phrase, " ")
    return text


def _asks_where(text):
    """True when the question asks for a location rather than an explanation."""
    return any(word in text for word in LOCATION_WORDS)


def clean_payload(kind, payload):
    """Keep the editable fields of a knowledge base entry, trimmed and bounded."""
    clean = {}
    for key in FIELDS.get(kind, ()):
        if key not in payload:
            continue
        value = payload[key]
        if isinstance(value, (list, tuple)):
            items = [str(item).strip()[:60] for item in value]
            clean[key] = [item for item in items if item][:24]
        else:
            text = str(value).strip()[:400]
            if text:
                clean[key] = text
    return clean


def _collect():
    """Merge catalog entries and admin overrides. Caller holds the lock."""
    zones = _BASE.get("zones") or {}
    items, index = [], {}
    for place in _BASE.get("places") or []:
        place_id = str(place.get("id") or "").strip()
        if not place_id or place_id in index:
            continue
        fields = {"name": str(place.get("name") or "").strip(),
                  "aliases": [str(a).strip() for a in place.get("aliases") or []
                              if str(a).strip()]}
        for key in PLACE_EXTRA:
            value = str(place.get(key) or "").strip()
            if value:
                fields[key] = value
        entry = {"id": place_id, "type": "place", "overridden": False, "fields": fields}
        index[place_id] = entry
        items.append(entry)
    for number, faq in enumerate(_BASE.get("faq") or [], 1):
        faq_id = "Q%02d" % number
        entry = {"id": faq_id, "type": "faq", "overridden": False,
                 "fields": {"title": str(faq.get("title") or "").strip(),
                            "answer": str(faq.get("answer") or "").strip(),
                            "needs": str(faq.get("needs") or "").strip(),
                            "place": str(faq.get("place") or "").strip(),
                            "aliases": [str(a).strip() for a in faq.get("aliases") or []
                                        if str(a).strip()]}}
        index[faq_id] = entry
        items.append(entry)
    for item_id, override in _OVERRIDES.items():
        kind = override["type"]
        fields = clean_payload(kind, override["payload"])
        if not fields:
            continue
        entry = index.get(item_id)
        if entry is not None and entry["type"] == kind:
            entry["fields"].update(fields)
            entry["overridden"] = True
        elif entry is None:
            entry = {"id": item_id, "type": kind, "overridden": True, "fields": fields}
            index[item_id] = entry
            items.append(entry)
    return items, zones


def _fields_of(entry, zones, names):
    """Return the heading, the body parts and the code of one entry.

    The window code is indexed for places only. It already answers through the
    exact lookup, and repeating it in every entry that points at the window would
    inflate its document frequency until a bare code stopped resolving.
    """
    fields = entry["fields"]
    if entry["type"] == "place":
        heading = fields.get("name", "")
        body = [str(zones.get(entry["id"][:1], ""))] + list(fields.get("aliases") or [])
        code = entry["id"]
    else:
        place = fields.get("place", "")
        heading = fields.get("title", "")
        body = [fields.get("answer", ""), fields.get("needs", ""),
                names.get(place, ""), str(zones.get(place[:1], ""))]
        body.extend(fields.get("aliases") or [])
        code = ""
    return heading, [part for part in body if part], code


def _rebuild():
    """Recompute documents and statistics. Caller holds the lock."""
    global _ITEMS, _DOCS, _IDF, _AVGDL
    items, zones = _collect()
    names = {e["id"]: e["fields"].get("name", "") for e in items if e["type"] == "place"}
    docs, document_frequency = [], {}
    for entry in items:
        heading, body, code = _fields_of(entry, zones, names)
        text = " ".join(part for part in [code, heading] + body if part)
        frequencies = {}
        for term in tokens(heading):
            frequencies[term] = frequencies.get(term, 0) + HEADING_WEIGHT
        for term in tokens(" ".join(body)):
            frequencies[term] = frequencies.get(term, 0) + 1
        if code:
            frequencies[code.lower()] = frequencies.get(code.lower(), 0) + 1
        for term in frequencies:
            document_frequency[term] = document_frequency.get(term, 0) + 1
        title = entry["fields"].get("name" if entry["type"] == "place" else "title", "")
        docs.append({"id": entry["id"], "type": entry["type"], "title": title,
                     "text": text, "flat": _flat(text), "tf": frequencies,
                     "place": entry["fields"].get("place", entry["id"]),
                     "length": max(1, sum(frequencies.values()))})
    total = len(docs)
    _ITEMS, _DOCS = items, docs
    _IDF = {term: math.log((total - count + 0.5) / (count + 0.5) + 1.0)
            for term, count in document_frequency.items()}
    _AVGDL = (sum(doc["length"] for doc in docs) / total) if total else 1.0


def build(data):
    """Build the index from a parsed hall.json catalog, dropping old overrides."""
    global _BASE, _OVERRIDES
    catalog = data if isinstance(data, dict) else {}
    with _LOCK:
        _BASE, _OVERRIDES = catalog, {}
        _rebuild()


def apply_overrides(overrides):
    """Replace the override set and rebuild, e.g. after an admin edit."""
    global _OVERRIDES
    merged = {}
    for item in overrides or []:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "").strip()[:48]
        kind = str(item.get("type") or "").strip()
        payload = item.get("payload")
        if item_id and kind in FIELDS and isinstance(payload, dict):
            merged[item_id] = {"type": kind, "payload": payload}
    with _LOCK:
        _OVERRIDES = merged
        _rebuild()


def items():
    """Snapshot of the merged knowledge base for the admin page."""
    with _LOCK:
        return [{"id": entry["id"], "type": entry["type"], "overridden": entry["overridden"],
                 "fields": {key: (list(value) if isinstance(value, list) else value)
                            for key, value in entry["fields"].items()}}
                for entry in _ITEMS]


def catalog():
    """Merged catalog in hall.json shape, limited to the original entries.

    The front desk renders answers and the map from this structure, so an admin
    edit to an existing entry shows up there too. Added entries stay in the
    index and the admin table only, which keeps the speech keys and the
    guide.js index assumptions intact.
    """
    with _LOCK:
        zones = dict(_BASE.get("zones") or {})
        merged = {entry["id"]: entry["fields"] for entry in _ITEMS}
        places = []
        for place in _BASE.get("places") or []:
            place_id = str(place.get("id") or "").strip()
            fields = merged.get(place_id) or {}
            item = {"id": place_id,
                    "name": fields.get("name") or str(place.get("name") or "")}
            aliases = list(fields.get("aliases") or [])
            if aliases:
                item["aliases"] = aliases
            for key in PLACE_EXTRA:
                value = fields.get(key) or place.get(key)
                if value:
                    item[key] = value
            places.append(item)
        faqs = []
        for number, faq in enumerate(_BASE.get("faq") or [], 1):
            fields = merged.get("Q%02d" % number) or {}
            item = {"place": fields.get("place") or str(faq.get("place") or ""),
                    "title": fields.get("title") or str(faq.get("title") or ""),
                    "answer": fields.get("answer") or str(faq.get("answer") or ""),
                    "needs": fields.get("needs") or str(faq.get("needs") or "")}
            if faq.get("verbatim"):
                item["verbatim"] = True
            aliases = list(fields.get("aliases") or [])
            if aliases:
                item["aliases"] = aliases
            faqs.append(item)
        return {"zones": zones, "places": places, "faq": faqs}


def count():
    """Number of indexed documents."""
    with _LOCK:
        return len(_DOCS)


def _exact(docs, text):
    """Entry named by a bare code query, or None. Deterministic by design.

    Both catalog ids (``B01``) and the ids derived for the faq entries (``Q07``)
    are matched, after upper casing and removing spaces, with single digit codes
    padded so ``q7`` still finds ``Q07``.
    """
    key = text.replace(" ", "").upper()
    if len(key) == 2 and key[1].isdigit():
        key = key[0] + "0" + key[1]
    if not 2 <= len(key) <= 6:
        return None
    for doc in docs:
        if doc["id"].upper() == key:
            bonus = EXACT_LITERAL if key.lower() in doc["flat"] else 0.0
            return {"id": doc["id"], "type": doc["type"], "title": doc["title"], "place":doc["place"],
                    "text": doc["text"], "score": round(EXACT_SCORE + bonus, 3)}
    return None


def search(query, k=3):
    """Return up to k entries scored by BM25, most relevant first."""
    text = " ".join(str(query or "").split())[:QUERY_LIMIT]
    if not text:
        return []
    text = normalize(text)
    literal = _flat(text)
    boost = min(VERBATIM_CAP, VERBATIM_BOOST * len(literal)) if len(literal) > 1 else 0.0
    with _LOCK:
        docs, idf, average = _DOCS, _IDF, _AVGDL
        if not docs:
            return []
        exact = _exact(docs, text)
        if exact is not None:
            return [exact]
        # Exact titles, aliases and window codes take precedence over incidental
        # matches in material lists (many of those mention a student ID).
        if UNSUPPORTED.search(text) and not any(literal == _flat(d["title"]) for d in docs):
            return []
        terms = []
        for term in tokens(_query_text(text)):
            if term not in terms:
                terms.append(term)
        if not terms:
            return []
        if not any(term in idf for term in terms):
            return []      # the subject of the question is not in the catalog
        scores = [0.0] * len(docs)
        for term in terms:
            weight = CHAR_WEIGHT if len(term) == 1 else 1.0
            value = idf.get(term)
            if value is None:
                continue
            for position, doc in enumerate(docs):
                frequency = doc["tf"].get(term, 0)
                if not frequency:
                    continue
                norm = frequency + K1 * (1.0 - B + B * doc["length"] / average)
                scores[position] += weight * value * frequency * (K1 + 1.0) / norm
        multi = [term for term in terms if len(term) > 1]
        if multi:
            # A document that shares only single characters with the question has
            # no subject in common with it; single characters are noise here.
            for position, doc in enumerate(docs):
                if not any(term in doc["tf"] for term in multi):
                    scores[position] = 0.0
        if _asks_where(text):
            for position, doc in enumerate(docs):
                if doc["type"] == "place":
                    scores[position] *= LOCATION_BOOST
        if boost:
            for position, doc in enumerate(docs):
                if scores[position] >= MIN_SCORE and literal in doc["flat"]:
                    scores[position] += boost
        for term in terms:
            if len(term) == 3 and term[0] in "abc" and term[1:].isdigit():
                for position, doc in enumerate(docs):
                    if doc["type"] == "place" and doc["id"].lower() == term:
                        scores[position] += CODE_BOOST
        for position, entry in enumerate(_ITEMS):
            fields = entry["fields"]
            title = _flat(docs[position]["title"])
            if title and literal == title:
                scores[position] += EXACT_SCORE
            elif entry["type"] == "place" and title and title in literal and _asks_where(text):
                scores[position] += 12
            elif entry["type"] == "faq":
                length = max((len(a) for a in map(_flat, fields.get("aliases", []))
                              if len(a) >= 2 and a in literal), default=0)
                scores[position] += min(18, 4 * length)
        ranked = sorted(range(len(scores)), key=lambda position: scores[position], reverse=True)
        results = []
        for position in ranked[:max(1, int(k))]:
            if scores[position] < MIN_SCORE:
                break
            doc = docs[position]
            results.append({"id": doc["id"], "type": doc["type"], "title": doc["title"],
                            "place": doc["place"],
                            "text": doc["text"], "score": round(scores[position], 3)})
    return results

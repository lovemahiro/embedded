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
FIELDS = {"place": ("name", "aliases"),
          "faq": ("title", "answer", "needs", "place", "aliases")}

# Applied to both sides of the index, so a question word can never be a match.
STOPWORDS = frozenset("""
什么 什么名 么名 在哪 哪里 哪儿 哪个 哪些 怎么 怎样 怎么样 怎么办 如何 为什么
多少 多久 几个 几号 几点 是不是 有没有 是谁 是多 请问 一下 告诉 知道
谁 吗 呢 吧 啊 嘛 呀 哦 嗯 什 么 哪 咋
""".split())
# Generic verbs that name no subject on their own. "怎么申请社团" or "我要办护照"
# would otherwise be answered by the nearest "how to apply" entry, so they are
# blanked in the query only - documents keep them, and a query that still holds
# its subject ("助学金怎么申请") is untouched. Longest first, so 办理 precedes 办.
FILLER_PHRASES = ("办理", "申请", "流程", "手续", "需要", "材料", "带什么", "电话", "加入", "联系", "办")
UNSUPPORTED = re.compile(r"多少钱|价格|费用多少|收费标准|多少元|几天办好|多久|代办|菜单")
# Distinct campus topics that must actually appear in a matched doc; otherwise
# drop spurious BM25 collisions (e.g. "加入学生社团" -> "入学") so soft-guide handles them.
SPECIFIC_TOPICS = re.compile(r"社团|导师|科研|实验室|门禁|体测|免测|查重|评优|综测|竞赛|军训|澡堂|快递")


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
_OFFICES_BASE = []        # base building-level offices from offices.json
_OFFICE_OVERRIDES = {}    # id -> cleaned office dict
_OFFICES = []             # merged offices
_OFFICE_DOCS = []         # BM25 index rows for offices
_OFFICE_IDF = {}
_OFFICE_AVGDL = 1.0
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
        entry = {"id": place_id, "type": "place", "overridden": False,
                 "fields": {"name": str(place.get("name") or "").strip(),
                            "aliases": [str(a).strip() for a in place.get("aliases") or []
                                        if str(a).strip()]}}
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
        return len(_DOCS) + len(_OFFICE_DOCS)


def office_count():
    """Number of structured building office entries."""
    with _LOCK:
        return len(_OFFICES)


def _format_office(item):
    parts = [f"{item['building']}（{item['floor_room']}）· {item['office']}"]
    if item.get("duties"):
        parts.append("负责业务：" + item["duties"])
    if item.get("materials"):
        parts.append("材料：" + item["materials"])
    if item.get("hours"):
        parts.append("时间：" + item["hours"])
    if item.get("phone"):
        parts.append("电话：" + item["phone"])
    return "；".join(parts)


def clean_office(entry):
    """Normalize and validate one building-office record."""
    if not isinstance(entry, dict):
        return None
    oid = str(entry.get("id") or "").strip()[:24]
    office = str(entry.get("office") or "").strip()[:80]
    building = str(entry.get("building") or "").strip()[:60]
    if not oid or not office or not building:
        return None
    aliases = entry.get("aliases")
    if isinstance(aliases, str):
        aliases = [a.strip() for a in re.split(r"[,，、;；]+", aliases) if a.strip()]
    elif not isinstance(aliases, list):
        aliases = []
    return {
        "id": oid,
        "area": str(entry.get("area") or "").strip()[:8],
        "building_key": str(entry.get("building_key") or "").strip()[:24],
        "building": building,
        "floor_room": str(entry.get("floor_room") or "").strip()[:60],
        "office": office,
        "duties": str(entry.get("duties") or "").strip()[:300],
        "materials": str(entry.get("materials") or "").strip()[:160],
        "hours": str(entry.get("hours") or "").strip()[:120],
        "phone": str(entry.get("phone") or "").strip()[:120],
        "aliases": [str(a).strip()[:40] for a in aliases if str(a).strip()][:24],
        "source": str(entry.get("source") or "").strip()[:80],
    }


def _rebuild_offices():
    """Rebuild merged office list and BM25 index. Caller holds the lock."""
    global _OFFICES, _OFFICE_DOCS, _OFFICE_IDF, _OFFICE_AVGDL
    merged, index = [], {}
    for item in _OFFICES_BASE:
        copy = dict(item, overridden=False)
        index[copy["id"]] = copy
        merged.append(copy)
    for oid, override in _OFFICE_OVERRIDES.items():
        if oid in index:
            index[oid].update(override)
            index[oid]["overridden"] = True
        else:
            copy = dict(override, overridden=True)
            index[oid] = copy
            merged.append(copy)
    docs, df = [], {}
    for item in merged:
        heading = f"{item['building']} {item['floor_room']} {item['office']}"
        body_parts = [item["duties"], item["materials"], item["hours"], item["phone"]] + item["aliases"]
        body = " ".join(p for p in body_parts if p)
        tf = {}
        for term in tokens(heading):
            tf[term] = tf.get(term, 0) + HEADING_WEIGHT
        for term in tokens(body):
            tf[term] = tf.get(term, 0) + 1
        for term in tf:
            df[term] = df.get(term, 0) + 1
        summary = _format_office(item)
        docs.append({
            "id": item["id"],
            "type": "office",
            "title": f"{item['building']} · {item['office']}",
            "building_key": item["building_key"],
            "building": item["building"],
            "summary": summary,
            "text": heading + " " + body,
            "flat": _flat(heading + " " + body),
            "tf": tf,
            "item": item,
            "length": max(1, sum(tf.values())),
        })
    total = len(docs)
    _OFFICES, _OFFICE_DOCS = merged, docs
    _OFFICE_IDF = {t: math.log((total - c + 0.5) / (c + 0.5) + 1.0) for t, c in df.items()}
    _OFFICE_AVGDL = (sum(d["length"] for d in docs) / total) if total else 1.0


def load_offices(document):
    """Load base offices from public/offices.json and rebuild index."""
    global _OFFICES_BASE
    raw = document.get("offices") if isinstance(document, dict) else []
    cleaned = [c for c in (clean_office(e) for e in (raw or [])) if c is not None]
    with _LOCK:
        _OFFICES_BASE = cleaned
        _rebuild_offices()


def apply_office_overrides(overrides):
    """Apply SQLite office overrides/additions and rebuild index."""
    global _OFFICE_OVERRIDES
    next_map = {}
    for entry in overrides or []:
        cleaned = clean_office(entry)
        if cleaned is not None:
            next_map[cleaned["id"]] = cleaned
    with _LOCK:
        _OFFICE_OVERRIDES = next_map
        _rebuild_offices()


def offices_list():
    """Return a snapshot of all merged building offices."""
    with _LOCK:
        return [dict(item, aliases=list(item.get("aliases") or [])) for item in _OFFICES]


def corpus_for_embeddings():
    """Compact (id, text) list across FAQs and offices for vector indexing."""
    with _LOCK:
        out = []
        for doc in _DOCS:
            if doc["type"] == "faq":
                out.append((doc["id"], doc["text"]))
        for doc in _OFFICE_DOCS:
            out.append((doc["id"], doc["summary"] + " " + " ".join(doc["item"]["aliases"])))
        return out


def _search_offices_locked(text, k=6):
    if not _OFFICE_DOCS:
        return []
    literal = _flat(text)
    terms = []
    for term in tokens(_query_text(text)):
        if term not in terms:
            terms.append(term)
    if not terms:
        return []
    scores = [0.0] * len(_OFFICE_DOCS)
    for term in terms:
        weight = CHAR_WEIGHT if len(term) == 1 else 1.0
        val = _OFFICE_IDF.get(term)
        if val is None:
            continue
        for i, doc in enumerate(_OFFICE_DOCS):
            f = doc["tf"].get(term, 0)
            if not f:
                continue
            norm = f + K1 * (1.0 - B + B * doc["length"] / _OFFICE_AVGDL)
            scores[i] += weight * val * f * (K1 + 1.0) / norm
    multi = [t for t in terms if len(t) > 1]
    if multi:
        for i, doc in enumerate(_OFFICE_DOCS):
            if not any(t in doc["tf"] for t in multi):
                scores[i] = 0.0
    for i, doc in enumerate(_OFFICE_DOCS):
        item = doc["item"]
        bflat = _flat(item["building"].split("（")[0])
        oflat = _flat(item["office"].split("（")[0])
        if bflat and len(bflat) >= 2 and bflat in literal:
            scores[i] += 8.0
        if oflat and len(oflat) >= 2 and oflat in literal:
            scores[i] += 12.0
        alias_len = max((len(a) for a in map(_flat, item["aliases"]) if len(a) >= 2 and a in literal), default=0)
        if alias_len:
            scores[i] += min(16.0, 4.0 * alias_len)
    ranked = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
    out = []
    for i in ranked[: max(1, int(k))]:
        if scores[i] < 2.8:
            break
        doc = _OFFICE_DOCS[i]
        out.append({
            "id": doc["id"],
            "type": "office",
            "title": doc["title"],
            "building_key": doc["building_key"],
            "summary": doc["summary"],
            "score": round(scores[i], 3),
        })
    return out


def search_offices(query, k=3):
    """Public BM25 search over building offices only."""
    text = " ".join(str(query or "").split())[:QUERY_LIMIT]
    if not text:
        return []
    text = normalize(text)
    if UNSUPPORTED.search(text):
        return []
    with _LOCK:
        return _search_offices_locked(text, k=k)


def retrieve_context(query, k=6, vector_hits=None):
    """Hybrid BM25 + Vector RRF retrieval over FAQs and building offices."""
    text = " ".join(str(query or "").split())[:QUERY_LIMIT]
    if not text:
        return []
    text = normalize(text)
    if UNSUPPORTED.search(text):
        return []
    bm25_main = search(text, k=4)
    with _LOCK:
        bm25_off = _search_offices_locked(text, k=8)
        faq_map = {}
        place_names = {e["id"]: e["fields"].get("name", "") for e in _ITEMS if e["type"] == "place"}
        for e in _ITEMS:
            if e["type"] == "faq":
                f = e["fields"]
                place_id = f.get("place", "")
                summary = f"事项：{f.get('title', '')}（服务类别：{place_names.get(place_id, '')}）。办理说明：{f.get('answer', '')}"
                if f.get("needs"):
                    summary += f" 所需材料：{f['needs']}。"
                faq_map[e["id"]] = {
                    "id": e["id"],
                    "type": "faq",
                    "title": f.get("title", ""),
                    "place": place_id,
                    "building_key": "",
                    "summary": summary,
                }
        off_map = {
            d["id"]: {
                "id": d["id"],
                "type": "office",
                "title": d["title"],
                "place": "",
                "building_key": d["building_key"],
                "summary": d["summary"],
            }
            for d in _OFFICE_DOCS
        }
        # Building-level fan-out: if user asks what offices are in a specific building, pull all of them.
        literal = _flat(text)
        building_fanout = []
        asking_inside = bool(re.search(r"有哪些|有什么|哪几个|几楼|楼层|办事处|部门|办公室|窗口|科室|里面|分布", text))
        if asking_inside:
            seen_b = set()
            for d in _OFFICE_DOCS:
                bname = _flat(d["item"]["building"].split("（")[0])
                if bname and len(bname) >= 2 and bname in literal:
                    seen_b.add(d["building_key"])
            if seen_b:
                building_fanout = [d["id"] for d in _OFFICE_DOCS if d["building_key"] in seen_b]

    # RRF fusion across BM25 FAQs, BM25 offices, building fan-out, and semantic vector hits
    if building_fanout:
        # Preserve logical floor/catalog order for whole-building directory answers.
        return [dict(off_map[oid], score=1.0) for oid in building_fanout if oid in off_map]

    topics = SPECIFIC_TOPICS.findall(text)
    rrf = {}
    def bump(doc_id, rank, weight=1.0):
        entry = faq_map.get(doc_id) or off_map.get(doc_id)
        if not entry:
            return
        if topics and not any(t in entry["summary"] for t in topics):
            return
        rrf[doc_id] = rrf.get(doc_id, 0.0) + weight / (30.0 + rank)

    for rank, item in enumerate(bm25_main, 1):
        if item["type"] == "faq":
            bump(item["id"], rank, 1.25)
    for rank, item in enumerate(bm25_off, 1):
        bump(item["id"], rank, 1.15)
    for rank, (doc_id, sim) in enumerate(vector_hits or [], 1):
        bump(doc_id, rank, 1.2 * max(0.5, float(sim)))

    ordered = sorted(rrf.items(), key=lambda pair: pair[1], reverse=True)
    results = []
    for doc_id, score in ordered[: max(1, int(k))]:
        entry = dict(faq_map.get(doc_id) or off_map[doc_id])
        entry["score"] = round(score, 4)
        results.append(entry)
    return results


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
        topics = SPECIFIC_TOPICS.findall(text)
        results = []
        for position in ranked[:max(1, int(k))]:
            if scores[position] < MIN_SCORE:
                break
            doc = docs[position]
            if topics and not any(t in doc["text"] for t in topics):
                continue
            results.append({"id": doc["id"], "type": doc["type"], "title": doc["title"],
                            "place": doc["place"],
                            "text": doc["text"], "score": round(scores[position], 3)})
    return results

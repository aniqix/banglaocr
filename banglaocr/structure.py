"""Rule-based helpers: text -> items (text-layer / Tesseract output) and source parsing (board / school / model test)."""
import re

BN = "০১২৩৪৫৬৭৮৯"
TR = str.maketrans(BN, "0123456789")
LETTERS = "কখগঘ"
NUM_RE = re.compile(rf"^\s*([{BN}0-9]{{1,3}})\s*[.।)}}]\s*(.*)$")
OPT_RE = re.compile(rf"\(\s*([{LETTERS}])\s*\)\s*([^()]*?)(?=\s*\(\s*[{LETTERS}]\s*\)|$)")
PART_RE = re.compile(rf"^\s*([{LETTERS}])\s*[.।)]\s*(.*)$")

BOARDS = {"ঢাকা": "Dhaka", "রাজশাহী": "Rajshahi", "যশোর": "Jashore", "কুমিল্লা": "Cumilla", "চট্টগ্রাম": "Chattogram",
          "সিলেট": "Sylhet", "বরিশাল": "Barishal", "দিনাজপুর": "Dinajpur", "ময়মনসিংহ": "Mymensingh", "মাদ্রাসা": "Madrasah",
          "মাদরাসা": "Madrasah", "কারিগরি": "Technical", "সকল": "All boards"}
BOARD_ABBR = {"ঢা": "ঢাকা", "রা": "রাজশাহী", "য": "যশোর", "কু": "কুমিল্লা", "চ": "চট্টগ্রাম", "চা": "চট্টগ্রাম", "সি": "সিলেট",
              "ব": "বরিশাল", "দি": "দিনাজপুর", "ম": "ময়মনসিংহ", "মা": "মাদ্রাসা", "কা": "কারিগরি", "স": "সকল"}
SCHOOL_WORDS = ("স্কুল", "কলেজ", "বিদ্যালয়", "বিদ্যাপীঠ", "একাডেমি", "ক্যাডেট", "মাদ্রাসা", "মাদরাসা", "ইনস্টিটিউট", "বিশ্ববিদ্যালয়")
_BOARD_RE = re.compile(r"(" + "|".join(BOARDS) + r")\s*(?:শিক্ষা\s*)?বোর্ড\s*[,:\-–]?\s*['’‘]?\s*([০-৯0-9]{2,4})?")
_ABBR_RE = re.compile(r"(?<![ঀ-৿])(" + "|".join(sorted(BOARD_ABBR, key=len, reverse=True)) + r")\s*\.\s*বো\s*\.?\s*[,:\-]?\s*['’‘]?\s*([০-৯0-9]{2,4})")
_YEAR_RE = re.compile(r"['’‘]?\s*([০-৯0-9]{2,4})\s*$")
_MODEL_RE = re.compile(r"মডেল\s*টেস্ট|মডেল\s*প্রশ্ন|model\s*test", re.I)


def _year(y):
    if not y: return None
    y = int(y.translate(TR))
    if y < 100: y += 2000
    return y if 1990 <= y <= 2100 else None


def parse_source(text):
    """Text of a section heading or a bracket tag after a question -> source dict, or None if it is not a source.
    {type: board|school|model_test, board, board_en, year, school, location, label}"""
    if not text: return None
    t = " ".join(str(text).split()).strip(" []()")
    if len(t) > 90: return None
    m = _BOARD_RE.search(t)
    if m:
        return {"type": "board", "board": m.group(1), "board_en": BOARDS[m.group(1)], "year": _year(m.group(2)), "label": t}
    m = _ABBR_RE.search(t)
    if m:
        b = BOARD_ABBR[m.group(1)]
        return {"type": "board", "board": b, "board_en": BOARDS[b], "year": _year(m.group(2)), "label": t}
    if _MODEL_RE.search(t):
        return {"type": "model_test", "name": t, "label": t}
    if any(w in t for w in SCHOOL_WORDS) and "বোর্ড" not in t and not re.search(r"প্রশ্নপত্র|উত্তরমালা|সমাধান", t):
        name, _, loc = t.partition(",")
        y = _YEAR_RE.search(loc or name)
        return {"type": "school", "school": t if not loc else name.strip() + ", " + loc.strip(),
                "location": loc.strip() or None, "year": _year(y.group(1)) if y else None, "label": t}
    return None


def parse_text(text, source="text"):
    """Best-effort split of plain text into items. Used for the PDF text layer and Tesseract (no model available)."""
    items, cur = [], None
    def new(kind, number="", line=""):
        it = {"kind": kind, "number": number, "text": line, "stem": "", "options": {}, "parts": [], "bbox": None,
              "uncertain": False, "uncertain_reason": "", "read_by": source}
        items.append(it); return it
    for raw in text.splitlines():
        ln = raw.strip()
        if not ln: continue
        src = parse_source(ln) if len(ln) < 70 and not NUM_RE.match(ln) else None
        if src:
            it = new("section_heading", line=ln); it["section_title"] = ln; cur = None; continue
        m = NUM_RE.match(ln)
        if m:
            cur = new("text", m.group(1).translate(TR), ln); cur["stem"] = m.group(2).strip(); continue
        if cur is None:
            cur = new("text", line=ln); continue
        cur["text"] += "\n" + ln
        opts = OPT_RE.findall(ln)
        p = PART_RE.match(ln)
        if opts:
            for k, v in opts: cur["options"][k] = v.strip()
        elif p and not cur["options"]:
            cur["parts"].append({"label": p.group(1), "marks": None, "text": p.group(2).strip()})
        elif re.fullmatch(r"[১-৪1-4]", ln) and cur["parts"] and cur["parts"][-1]["marks"] is None:
            cur["parts"][-1]["marks"] = int(ln.translate(TR))
        elif cur["parts"]:
            cur["parts"][-1]["text"] += " " + ln
        elif not cur["options"]:
            cur["stem"] = (cur["stem"] + " " + ln).strip()
    for it in items:
        if len(it["options"]) >= 3: it["kind"] = "mcq"
        elif len(it["parts"]) >= 2: it["kind"] = "creative"
        for k in ("options", "parts"):
            if not it[k]: it.pop(k)
    return {"items": items, "notes": ""}

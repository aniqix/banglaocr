"""Rule-based text -> items (used for text-layer and Tesseract output; best effort, always conservative)."""
import re

BN = "০১২৩৪৫৬৭৮৯"
TR = str.maketrans(BN, "0123456789")
LETTERS = "কখগঘ"
NUM_RE = re.compile(rf"^\s*([{BN}0-9]{{1,3}})\s*[.।)]\s*(.*)$")
OPT_RE = re.compile(rf"^\s*[(（]?\s*([{LETTERS}])\s*[)）]\s*(.*)$")


def parse_text(text, source="text"):
    items, cur = [], None
    for raw in text.splitlines():
        ln = raw.rstrip()
        if not ln.strip(): continue
        m = NUM_RE.match(ln)
        if m:
            cur = {"kind": "text", "number": m.group(1).translate(TR), "text": ln.strip(), "stem": m.group(2).strip(),
                   "options": {}, "bbox": None, "uncertain": False, "uncertain_reason": "", "source": source}
            items.append(cur)
        elif cur is not None:
            cur["text"] += "\n" + ln.strip()
            o = OPT_RE.match(ln)
            if o: cur["options"][o.group(1)] = o.group(2).strip()
            elif not cur["options"]: cur["stem"] += " " + ln.strip()
        else:
            cur = {"kind": "text", "number": "", "text": ln.strip(), "stem": "", "options": {}, "bbox": None,
                   "uncertain": False, "uncertain_reason": "", "source": source}
            items.append(cur)
    for it in items:
        if len(it["options"]) == 4: it["kind"] = "mcq"
        elif it["number"] and re.match(rf"^[{LETTERS}][.)]", it["text"].split("\n", 1)[-1].strip() if "\n" in it["text"] else ""):
            it["kind"] = "creative"
        if not it["options"]: it.pop("options")
    return {"items": items, "notes": ""}

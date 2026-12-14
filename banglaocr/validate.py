"""Automatic checks. Every problem becomes an issue record; nothing is silently 'fixed'."""
import re, difflib
from .bijoy import looks_legacy

OPT = ["ক", "খ", "গ", "ঘ"]
BN = re.compile(r"[\u0980-\u09FF]")


def _mk(issues, code, sev, msg, it=None, **kw):
    issues.append({"id": f"I{len(issues) + 1:04d}", "code": code, "severity": sev, "message": msg,
                   "item_id": it["id"] if it else kw.pop("item_id", None),
                   "page": (it or {}).get("page", kw.pop("page", None)), "column": (it or {}).get("column", kw.pop("column", None)),
                   "crop": (it or {}).get("crop") or kw.pop("crop", None), "best_guess": full_text(it)[:400] if it else ""})
    if it is not None: it.setdefault("issue_ids", []).append(issues[-1]["id"])


def full_text(it):
    o = " ".join(str(v) for v in (it.get("options") or {}).values())
    ps = " ".join(str(p.get("text", "")) for p in (it.get("parts") or []))
    return "\n".join([str(it.get("text", "")), str(it.get("stem", "")), o, ps])


def latex_problems(text):
    probs = []
    if text.count("$") % 2: probs.append("odd number of $ delimiters")
    for m in re.findall(r"\$(.+?)\$", text, flags=re.S):
        if m.count("{") != m.count("}"): probs.append("unbalanced { } in a formula"); break
    for env in set(re.findall(r"\\begin\{(\w+\*?)\}", text)):
        if len(re.findall(r"\\begin\{%s\}" % re.escape(env), text)) != len(re.findall(r"\\end\{%s\}" % re.escape(env), text)):
            probs.append(f"\\begin/\\end mismatch for {env}")
    if len(re.findall(r"\\left", text)) != len(re.findall(r"\\right", text)): probs.append("\\left/\\right mismatch")
    return probs


def _letters(s):
    return "".join(BN.findall(re.sub(r"\$.+?\$", "", s, flags=re.S)))


def validate(items, tiles, hints_ok=True):
    issues = []
    for t in tiles:
        if t.get("error"): _mk(issues, "tile_failed", "error", f"engine failed on this region: {t['error']}", page=t["page"], column=t["col"], crop=t["crop"])
        elif t.get("hard_cut"): _mk(issues, "tile_hard_cut", "info", "region was cut without a clean whitespace gap; an item may be split across two regions", page=t["page"], column=t["col"], crop=t["crop"])
        if not t.get("error") and t.get("ink", 0) > 0.012 and t.get("n_items", 0) == 0:
            _mk(issues, "tile_empty", "error", "region contains ink but nothing was read from it", page=t["page"], column=t["col"], crop=t["crop"])
        h, got = _letters(t.get("hint", "")), _letters(t.get("text", ""))
        if hints_ok and len(h) > 60 and not t.get("error"):
            r = difflib.SequenceMatcher(None, h[:1500], got[:1500], autojunk=False).quick_ratio()
            if r < 0.5: _mk(issues, "hint_disagrees", "warning", f"OCR text and the PDF text layer differ strongly (similarity {r:.2f}); either could be wrong", page=t["page"], column=t["col"], crop=t["crop"])
    by_page = {}
    for it in items: by_page.setdefault(it["page"], []).append(it)
    for pg, its in by_page.items():
        prev = None
        keys = None
        for it in its:
            txt = full_text(it)
            if it.get("uncertain"): _mk(issues, "uncertain", "warning", it.get("uncertain_reason") or "reader marked this item uncertain", it)
            if "⟦?" in txt: _mk(issues, "uncertain_span", "warning", "contains a doubtful word/formula marked ⟦?…⟧", it)
            if looks_legacy(txt) > 0.04: _mk(issues, "legacy_encoding_garbage", "error", "text still contains legacy-font (Bijoy) garbage characters", it)
            if it.get("unknown_glyphs"): _mk(issues, "legacy_glyph_unverified", "warning", "converted from legacy font using unverified glyph codes: " + " ".join(it["unknown_glyphs"]), it)
            for pr in latex_problems(txt): _mk(issues, "latex_syntax", "warning", pr, it)
            if it["kind"] == "mcq":
                o = it.get("options") or {}
                miss = [k for k in OPT if not (o.get(k) or "").strip()]
                if not (it.get("stem") or "").strip(): _mk(issues, "stem_missing", "error", "MCQ has no stem text", it)
                if miss: _mk(issues, "options_missing", "error", "missing/empty options: " + " ".join(miss), it)
            if it["kind"] == "creative":
                labels = [p.get("label") for p in it.get("parts") or []]
                miss = [k for k in OPT if k not in labels]
                if miss: _mk(issues, "parts_incomplete", "warning", "creative question lacks parts: " + " ".join(miss), it)
            if it["kind"] == "answer_key":
                bad = {k: v for k, v in (it.get("answers") or {}).items() if v not in OPT}
                if bad: _mk(issues, "answer_invalid", "error", f"answer letters outside ক-ঘ: {bad}", it)
                keys = it
            n = it.get("number", "")
            if it["kind"] == "mcq" and n.isdigit():
                n = int(n)
                if prev is not None and n != prev + 1 and n != 1: _mk(issues, "number_gap", "warning", f"question numbers jump from {prev} to {n}; a question may be missing or misread", it)
                prev = n
        mcq_nums = {it["number"] for it in its if it["kind"] == "mcq" and it.get("number")}
        if keys:
            ans = set((keys.get("answers") or {}).keys())
            if mcq_nums and ans != mcq_nums:
                _mk(issues, "answer_key_mismatch", "warning",
                    f"answer key has {len(ans)} entries, page has {len(mcq_nums)} MCQs; unmatched: {sorted(ans ^ mcq_nums, key=lambda x: int(x) if x.isdigit() else 0)}", keys)
            for it in its:
                if it["kind"] == "mcq": it["answer"] = (keys.get("answers") or {}).get(it.get("number"))
    return issues

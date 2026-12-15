"""Automatic checks. Every problem becomes an issue record; nothing is silently 'fixed'."""
import re, difflib
from .bijoy import looks_legacy

OPT = ["ক", "খ", "গ", "ঘ"]
MARKS = {"ক": 1, "খ": 2, "গ": 3, "ঘ": 4}
BN = re.compile(r"[\u0980-\u09FF]")


def full_text(it):
    o = " ".join(str(v) for v in (it.get("options") or {}).values())
    ps = " ".join(str(p.get("text", "")) for p in (it.get("parts") or []) if isinstance(p, dict))
    st = " ".join(str(s) for s in (it.get("statements") or []))
    return "\n".join([str(it.get("text", "")), str(it.get("stem", "")), st, o, ps])


class Issues(list):
    def add(self, code, sev, msg, it=None, **kw):
        rec = {"id": f"I{len(self) + 1:04d}", "code": code, "severity": sev, "message": msg,
               "item_id": it["id"] if it else kw.get("item_id"), "page": (it or {}).get("page", kw.get("page")),
               "column": (it or {}).get("column", kw.get("column")), "section": (it or {}).get("section", kw.get("section")),
               "crop": (it or {}).get("crop") or kw.get("crop"), "tile_id": (it or {}).get("tile_id", kw.get("tile_id")),
               "best_guess": full_text(it)[:400] if it else "", "status": "open"}
        self.append(rec)
        if it is not None: it.setdefault("issue_ids", []).append(rec["id"])
        return rec


def latex_problems(text):
    probs = []
    if text.count("$") % 2: probs.append("odd number of $ delimiters")
    for m in re.findall(r"\$(.+?)\$", text, flags=re.S):
        if m.count("{") != m.count("}"): probs.append("unbalanced { } in a formula"); break
    for env in set(re.findall(r"\\begin\{(\w+\*?)\}", text)):
        if len(re.findall(r"\\begin\{%s\}" % re.escape(env), text)) != len(re.findall(r"\\end\{%s\}" % re.escape(env), text)):
            probs.append(f"\\begin/\\end mismatch for {env}")
    if len(re.findall(r"\\left\b", text)) != len(re.findall(r"\\right\b", text)): probs.append("\\left/\\right mismatch")
    return probs


def _letters(s):
    return "".join(BN.findall(re.sub(r"\$.+?\$", "", s or "", flags=re.S)))


def _num(n):
    return int(n) if str(n).isdigit() else None


def validate(items, tiles, sections, links, bad_tags, engine_kind):
    """engine_kind: 'model' (Claude/Gemini), 'text' (PDF text layer) or 'tesseract'."""
    iss = Issues()
    model = engine_kind == "model"
    if engine_kind == "text":
        iss.add("text_layer_only", "info", "read from the PDF's own text layer without a vision model: formulas, fractions and matrices may be broken into pieces, "
                "and answer-key grids and figures are not read. Use a Gemini key for full results.")
    for t in tiles:
        loc = dict(page=t["page"], column=t["col"], crop=t["crop"], tile_id=t["id"])
        if t.get("error"):
            if t["error"].startswith("skipped:") or t["error"].startswith("not read:"):
                iss.add("tile_not_read", "error", t["error"], **loc)
            else:
                iss.add("tile_failed", "error", f"the reader failed on this region: {t['error']}", **loc)
            continue
        if t.get("hard_cut"): iss.add("tile_hard_cut", "info", "region was cut without a clean whitespace gap; an item may be split across two regions", **loc)
        if t.get("ink", 0) > 0.012 and t.get("n_items", 0) == 0:
            iss.add("tile_empty", "error", "this region has print on it but nothing was read: add the missing questions by hand", **loc)
        h, got = _letters(t.get("hint", "")), _letters(t.get("text", ""))
        if model and len(h) > 60:
            r = difflib.SequenceMatcher(None, h[:2500], got[:2500], autojunk=False).quick_ratio()
            if r < 0.5: iss.add("hint_disagrees", "warning", f"the reading and the PDF's text layer differ strongly (similarity {r:.2f}); something may be missing", **loc)

    for s in sections:
        if s["source"]["type"] == "unknown":
            iss.add("source_unrecognized", "warning", f"section heading not recognised as a board / school / model test: '{s['title']}'",
                    page=s["pages"][0], section=s["id"])
        elif s["source"]["type"] == "board" and not s["source"].get("year"):
            iss.add("source_year_missing", "warning", f"board paper without a year: '{s['title']}'", page=s["pages"][0], section=s["id"])

    prev = {}
    for it in items:
        k = it["kind"]
        if k in ("header", "footer", "front_matter", "section_heading"): continue
        txt = full_text(it)
        if it.get("uncertain"): iss.add("uncertain", "warning", it.get("uncertain_reason") or "the reader marked this item uncertain", it)
        if "⟦?" in txt: iss.add("uncertain_span", "warning", "contains a doubtful word or formula marked ⟦?…⟧", it)
        if looks_legacy(txt) > 0.04: iss.add("legacy_encoding_garbage", "error", "text still contains legacy-font (Bijoy) garbage characters", it)
        if it.get("unknown_glyphs"): iss.add("legacy_glyph_unverified", "warning", "converted from the legacy font using unverified glyph codes: " + " ".join(it["unknown_glyphs"]), it)
        for pr in latex_problems(txt): iss.add("latex_syntax", "warning", pr, it)
        if k == "mcq":
            o = it.get("options") or {}
            miss = [x for x in OPT if not str(o.get(x) or "").strip()]
            if not str(it.get("stem") or "").strip(): iss.add("stem_missing", "error", "MCQ has no question text", it)
            if miss: iss.add("options_missing", "error", "missing or empty options: " + " ".join(miss), it)
            if it.get("answer") and it["answer"] not in OPT: iss.add("answer_invalid", "error", f"answer '{it['answer']}' is not one of ক খ গ ঘ", it)
        if k == "creative":
            parts = [p for p in it.get("parts") or [] if isinstance(p, dict)]
            labels = [p.get("label") for p in parts]
            miss = [x for x in OPT if x not in labels]
            if miss: iss.add("parts_incomplete", "warning", "creative question lacks parts: " + " ".join(miss), it)
            wrong = [f"{p.get('label')}={p.get('marks')}" for p in parts if p.get("label") in MARKS and str(p.get("marks")) not in ("", "None") and _num(str(p.get("marks"))) != MARKS[p["label"]]]
            if wrong: iss.add("marks_unexpected", "warning", "marks are usually ক=1 খ=2 গ=3 ঘ=4, found " + ", ".join(wrong), it)
        if k == "answer_key":
            bad = {n: v for n, v in (it.get("answers") or {}).items() if v not in OPT}
            if bad: iss.add("answer_invalid", "error", f"answer letters outside ক-ঘ: {bad}", it)
        if k in ("mcq", "creative") and _num(it.get("number")) is not None:
            key = (it.get("section"), k); n = _num(it["number"])
            p = prev.get(key)
            if p is not None and n != p + 1 and n != 1 and n > p:
                iss.add("number_gap", "warning", f"question numbers jump from {p} to {n}: a question may be missing or misread", it)
            elif p is not None and n <= p and n != 1:
                iss.add("number_repeat", "warning", f"question number {n} comes after {p}: misread number or a new paper without a heading", it)
            prev[key] = n
        if model and k in ("mcq", "creative") and not it.get("syllabus"):
            iss.add("syllabus_missing", "info", "no chapter/topic tag: pick one in the review page", it)

    for key, unmatched in links["key_unmatched"]:
        iss.add("answer_key_mismatch", "warning", f"answer key lists questions not found in this section: {sorted(unmatched, key=lambda x: _num(x) or 0)}", key)
    for it in items:
        if it["kind"] == "answer_key" and it.get("mcqs_without_key"):
            iss.add("answer_key_incomplete", "warning", f"MCQs with no entry in the answer key: {sorted(it['mcqs_without_key'], key=lambda x: _num(x) or 0)}", it)
    for q, msg in links["answer_conflict"]: iss.add("answer_conflict", "warning", msg, q)
    for ex in links["expl_unmatched"]: iss.add("explanation_unmatched", "warning", "explanation could not be matched to a question in this section", ex)
    for it, raw in bad_tags: iss.add("syllabus_unknown", "warning", f"chapter/topic id '{raw}' is not in the syllabus files", it)
    return iss

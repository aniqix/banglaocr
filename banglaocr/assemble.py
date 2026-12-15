"""Turn per-region reader output into the final item list: merge continuations, sections + sources, link answers/explanations, syllabus tags."""
import copy, re
from . import structure, syllabus as SY

KEEP = ("kind", "number", "column", "text", "stem", "options", "statements", "parts", "answer", "answers", "explanation_for",
        "source_tag", "section_title", "syllabus", "figure", "bbox", "uncertain", "uncertain_reason", "unknown_glyphs", "read_by")
QUESTION = ("mcq", "creative")
BODY = ("mcq", "creative", "explanation", "text", "answer_key")
LETTERS = "কখগঘ"
LATIN = {"a": "ক", "b": "খ", "c": "গ", "d": "ঘ", "1": "ক", "2": "খ", "3": "গ", "4": "ঘ"}


def _letter(v):
    v = str(v or "").strip().strip("().").strip()
    if v in LETTERS or not v: return v
    return LATIN.get(v.lower().translate(structure.TR), v)


def collect(tiles, results):
    """-> items in reading order with page/column/tile refs; continuations merged into the previous body item."""
    items = []
    for t in tiles:
        res, err = results.get(t["id"], (None, None))
        got = res[0] if res else {"items": []}
        for raw in got.get("items", []) or []:
            if not isinstance(raw, dict): continue
            it = {k: raw.get(k) for k in KEEP if raw.get(k) not in (None, "", [], {})}
            it.setdefault("kind", "text"); it.setdefault("text", "")
            it["number"] = str(it.get("number", "") or "").translate(structure.TR).strip(" .।")
            if it.get("answer"): it["answer"] = _letter(it["answer"])
            if it.get("answers"): it["answers"] = {str(k).translate(structure.TR).strip(" ."): _letter(v) for k, v in it["answers"].items()}
            if it.get("explanation_for"): it["explanation_for"] = str(it["explanation_for"]).translate(structure.TR).strip(" .")
            if isinstance(it.get("options"), dict): it["options"] = {_letter(k) or k: v for k, v in it["options"].items()}
            try: col = int(it.get("column") or 0)
            except Exception: col = 0
            it["column"] = col if t["kind"] == "page" and col else t["col"]
            it["uncertain"] = bool(it.get("uncertain"))
            it["page"], it["tile_id"], it["crop"] = t["page"], t["id"], t["crop"]
            items.append(it)
    merged = []
    for it in items:
        if it["kind"] == "continuation":
            prev = next((p for p in reversed(merged) if p["kind"] in BODY), None)
            if prev is not None:
                prev["text"] = (prev.get("text", "") + "\n" + it.get("text", "")).strip()
                if it.get("options"): prev.setdefault("options", {}).update(it["options"])
                if it.get("parts"): prev.setdefault("parts", []).extend(it["parts"])
                if it.get("answers"): prev.setdefault("answers", {}).update(it["answers"])
                if it.get("statements"): prev.setdefault("statements", []).extend(it["statements"])
                if it.get("uncertain"):
                    prev["uncertain"] = True
                    prev["uncertain_reason"] = (prev.get("uncertain_reason", "") + " " + it.get("uncertain_reason", "")).strip()
                prev.setdefault("continues_on", []).append({"page": it["page"], "tile_id": it["tile_id"]})
                continue
            it["kind"] = "text"; it["uncertain"] = True; it["uncertain_reason"] = "starts mid-item but no previous item was found"
        merged.append(it)
    counters = {}
    for it in merged:
        key = (it["page"], it["column"]); counters[key] = counters.get(key, 0) + 1
        it["id"] = f"p{it['page']:03d}-c{it['column']}-{counters[key]:02d}"
    return merged


def sectionize(items, page_heads, subject):
    """Assign items to exam-paper sections (board / school / model test) and give every question a `source`.
    page_heads: {page: heading text} found in the PDF text layer (native PDFs); used when the reader gave no section_heading on that page."""
    sections, cur = [], None
    pages_with_heading = {it["page"] for it in items if it["kind"] == "section_heading"}
    seen_pages = set()

    def start(title, page, how):
        nonlocal cur
        src = structure.parse_source(title) or {"type": "unknown", "label": title}
        if cur and cur["title"] == title and cur["pages"][1] >= page - 1:     # same heading repeated on the next page
            return cur
        cur = {"id": f"s{len(sections) + 1:02d}", "title": title, "source": src, "pages": [page, page], "detected_by": how,
               "subject": subject}
        sections.append(cur)
        return cur

    # An exam paper starts at the top of a page, but its centred heading may be read after the first column.
    # So the first heading on a page opens its section from the page's first item; later headings open mid-page.
    first_head = {}
    for it in items:
        if it["kind"] == "section_heading" and it["page"] not in first_head: first_head[it["page"]] = it
    title_of = lambda h: (h.get("section_title") or h.get("text") or "").strip()
    for it in items:
        p = it["page"]
        if p not in seen_pages:
            seen_pages.add(p)
            if p in first_head: start(title_of(first_head[p]), p, "reader")
            elif p in page_heads: start(page_heads[p], p, "text-layer")
        if it["kind"] == "section_heading" and it is not first_head.get(p):
            start(title_of(it), p, "reader")
        if cur:
            cur["pages"][1] = max(cur["pages"][1], p)
            it["section"] = cur["id"]
        elif it["kind"] not in QUESTION + ("explanation", "answer_key"):
            it["kind"] = "front_matter" if it["kind"] not in ("header", "footer") else it["kind"]
        if it["kind"] in QUESTION + ("explanation",):
            tag = it.get("source_tag")
            if tag:
                it["source"] = structure.parse_source(tag) or {"type": "unknown", "label": tag}
            elif cur:
                it["source"] = copy.deepcopy(cur["source"])
            else:
                it["source"] = {"type": "unknown", "label": ""}
    return sections


def link(items, sections):
    """Attach answer-key letters and explanations to their questions within the same section. Returns notes for validation."""
    notes = {"key_unmatched": [], "expl_unmatched": [], "answer_conflict": []}
    by_sec = {}
    for it in items: by_sec.setdefault(it.get("section"), []).append(it)
    for sid, its in by_sec.items():
        mcq = {}
        for it in its:
            if it["kind"] == "mcq" and it.get("number") and it["number"] not in mcq: mcq[it["number"]] = it
        qs = {}
        for it in its:
            if it["kind"] in QUESTION and it.get("number") and it["number"] not in qs: qs[it["number"]] = it
        for key in (i for i in its if i["kind"] == "answer_key"):
            unmatched = []
            for n, letter in (key.get("answers") or {}).items():
                q = mcq.get(n)
                if not q: unmatched.append(n); continue
                if q.get("answer") and q["answer"] != letter:
                    notes["answer_conflict"].append((q, f"printed answer {q['answer']} but answer key says {letter}"))
                    continue
                q["answer"] = letter; q["answer_from"] = key["id"]
            if unmatched: notes["key_unmatched"].append((key, unmatched))
            missing = [n for n in mcq if n not in (key.get("answers") or {})]
            if missing: key["mcqs_without_key"] = missing
        for ex in (i for i in its if i["kind"] == "explanation"):
            n = ex.get("explanation_for") or ex.get("number")
            q = qs.get(n) if n else None
            if not q: notes["expl_unmatched"].append(ex); continue
            q["explanation"] = (q.get("explanation", "") + "\n\n" + (ex.get("text") or "")).strip()
            q.setdefault("explanation_ids", []).append(ex["id"]); ex["explains"] = q["id"]
    return notes


def tag_syllabus(items, subject):
    """Resolve syllabus ids to names. Returns (items_with_bad_ids, majority_subject)."""
    bad, votes = [], {}
    for it in items:
        sid = it.get("syllabus")
        if not sid or isinstance(sid, dict): continue
        r = SY.resolve(sid)
        if r is None and subject and not str(sid).startswith(subject):          # model omitted the subject prefix
            r = SY.resolve(f"{subject}/{str(sid).strip('/')}")
        if r is None:
            bad.append((it, sid)); it["syllabus"] = {"id": None, "raw": sid}
            continue
        it["syllabus"] = r; votes[r["subject"]] = votes.get(r["subject"], 0) + 1
    major = max(votes, key=votes.get) if votes else None
    return bad, major

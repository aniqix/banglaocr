import json, csv, os
from . import syllabus as SY

TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "review.html")


def _src(s):
    if not s or s.get("type") in (None, "unknown"): return ""
    if s["type"] == "board": return f"{s.get('board', '')} বোর্ড {s.get('year') or ''}".strip()
    return s.get("school") or s.get("name") or s.get("label", "")


def to_markdown(doc):
    j = doc["job"]
    subj = f" — {j['subject']['level']} {j['subject']['name']}" if j.get("subject") else ""
    sev = lambda k: sum(i["severity"] == k for i in doc["issues"])
    L = [f"# {j.get('tag') or j['id']}{subj}", "",
         f"Pages: {j['pages']} · questions: {sum(i['kind'] in ('mcq', 'creative') for i in doc['items'])} · sections: {len(doc.get('sections', []))} · "
         f"errors {sev('error')} · warnings {sev('warning')} · engine: {j['engine']} {j.get('model', '')}", ""]
    secs = {s["id"]: s for s in doc.get("sections", [])}
    cur = object()
    for it in doc["items"]:
        if it["kind"] in ("header", "footer", "front_matter", "section_heading") or it.get("explains"): continue
        if it.get("section") != cur:
            cur = it.get("section")
            s = secs.get(cur)
            L += ["", "---", f"## {s['title']}" if s else "## (before the first section)", ""]
            if s and _src(s["source"]): L += [f"*Source: {_src(s['source'])} ({s['source']['type']}) · pages {s['pages'][0]}–{s['pages'][1]}*", ""]
        tag = f"`[{it['id']}]`"
        y = it.get("syllabus") or {}
        meta = []
        if y.get("chapter"): meta.append(f"অধ্যায় {y['chapter']['no']}: {y['chapter']['name']}" + (f" › {y['topic']}" if y.get("topic") else "") + (f" › {y['subtopic']}" if y.get("subtopic") else ""))
        if it.get("source_tag"): meta.append(it["source_tag"])
        if it["kind"] == "mcq":
            L.append(f"**{it.get('number', '')}.** {it.get('stem', '')}  {tag}")
            for s in it.get("statements") or []: L.append(f"   {s}")
            for k, v in (it.get("options") or {}).items(): L.append(f"- ({k}) {v}")
            if it.get("answer"): L.append(f"\n  *উত্তর: {it['answer']}*")
        elif it["kind"] == "creative":
            L.append(f"**{it.get('number', '')}.** {it.get('stem') or it.get('text', '')}  {tag}")
            for p in it.get("parts") or []: L.append(f"- {p.get('label', '')}. {p.get('text', '')} *({p.get('marks', '')})*")
        elif it["kind"] == "answer_key":
            L.append("**উত্তরমালা:** " + ", ".join(f"{k}→{v}" for k, v in (it.get("answers") or {}).items()) + f"  {tag}")
        else:
            L.append(f"{it.get('text', '')}  {tag}")
        if it.get("explanation"): L.append(f"\n  > **ব্যাখ্যা:** " + it["explanation"].replace("\n", "\n  > "))
        if meta: L.append("\n  " + " · ".join(f"_{m}_" for m in meta))
        if (it.get("figure") or {}).get("path"): L.append(f"\n![figure]({it['figure']['path']})")
        if it.get("issue_ids"):
            msgs = [i for i in doc["issues"] if i["id"] in it["issue_ids"]]
            L.append("\n> ⚠ **needs review** (" + ", ".join(i["id"] for i in msgs) + "): " + "; ".join(i["message"] for i in msgs))
        L.append("")
    return "\n".join(L)


def issues_csv(doc, path):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f); w.writerow(["id", "severity", "code", "page", "column", "section", "item_id", "message", "crop", "best_guess", "status"])
        for i in doc["issues"]:
            w.writerow([i["id"], i["severity"], i["code"], i["page"], i["column"], i.get("section"), i["item_id"], i["message"], i["crop"],
                        (i.get("best_guess") or "").replace("\n", " "), i.get("status", "open")])


def review_html(doc):
    page = open(TEMPLATE, encoding="utf-8").read()
    data = json.dumps(doc, ensure_ascii=False).replace("</", "<\\/")
    syl = json.dumps(SY.load(), ensure_ascii=False).replace("</", "<\\/")
    return page.replace("__DATA__", data, 1).replace("__SYLLABUS__", syl, 1)


def write_all(doc, out):
    with open(os.path.join(out, "result.json"), "w", encoding="utf-8") as f: json.dump(doc, f, ensure_ascii=False, indent=1)
    with open(os.path.join(out, "result.md"), "w", encoding="utf-8") as f: f.write(to_markdown(doc))
    issues_csv(doc, os.path.join(out, "issues.csv"))
    with open(os.path.join(out, "review.html"), "w", encoding="utf-8") as f: f.write(review_html(doc))

"""Load the editable syllabus files (../syllabus/*.txt) and match/validate chapter-topic tags."""
import glob, os, re

DIR = os.environ.get("BANGLAOCR_SYLLABUS") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "syllabus")
BN = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_cache = None


def load():
    """-> {subject_id: {id, name, level, name_en, aliases, chapters:[{id,no,name,topics:[{id,name,subtopics:[{id,name}]}]}]}}"""
    global _cache
    if _cache is not None: return _cache
    out = {}
    for path in sorted(glob.glob(os.path.join(DIR, "*.txt"))):
        subj, ch = None, None
        for raw in open(path, encoding="utf-8-sig"):
            line = raw.rstrip()
            if not line.strip() or line.lstrip().startswith("#"): continue
            if line.startswith("subject:"):
                p = [x.strip() for x in line[8:].split("|")] + ["", "", "", ""]
                subj = {"id": p[0], "name": p[1], "level": p[2], "name_en": p[3], "aliases": [], "chapters": []}
                out[subj["id"]] = subj
            elif line.startswith("aliases:") and subj:
                subj["aliases"] = [a.strip() for a in line[8:].split(",") if a.strip()]
            elif re.match(r"^\s*[0-9০-৯]+\s", line) and subj:
                no, name = line.strip().split(None, 1)
                no = int(no.translate(BN))
                ch = {"id": f"{subj['id']}/c{no}", "no": no, "name": name.strip(), "topics": []}
                subj["chapters"].append(ch)
            elif line.strip().startswith("-") and ch:
                body = line.strip()[1:].strip()
                name, _, subs = body.partition(":")
                t = {"id": f"{ch['id']}/t{len(ch['topics']) + 1}", "name": name.strip(), "subtopics": []}
                for k, s in enumerate([x.strip() for x in subs.split(";") if x.strip()], 1):
                    t["subtopics"].append({"id": f"{t['id']}/s{k}", "name": s})
                ch["topics"].append(t)
    _cache = out
    return out


def detect_subject(text):
    """Guess the subject from header text (running page header, cover). Longest matching alias wins; level must agree if printed."""
    subs = load()
    t = text or ""
    level = "HSC" if "HSC" in t or "এইচএসসি" in t else ("SSC" if "SSC" in t or "এসএসসি" in t else None)
    best, blen = None, 0
    for s in subs.values():
        if level and s["level"] and s["level"] != level: continue
        for a in s["aliases"] + [s["name"]]:
            if a and a in t and len(a) > blen: best, blen = s["id"], len(a)
    return best


def prompt_block(subject_id=None, max_chars=7000):
    """Compact syllabus listing for the model. With a subject: chapters+topics+subtopics. Without: every subject's chapters."""
    subs = load()
    if subject_id and subject_id in subs:
        s = subs[subject_id]
        L = [f"Subject {s['id']} ({s['name']}). Pick the most specific id that fits:"]
        for c in s["chapters"]:
            L.append(f"{c['id']} {c['name']}")
            for t in c["topics"]:
                L.append(f"  {t['id']} {t['name']}" + ("" if not t["subtopics"] else " [" + "; ".join(f"{x['id'].rsplit('/', 1)[1]} {x['name']}" for x in t["subtopics"]) + "]"))
        txt = "\n".join(L)
    else:
        L = ["Subject unknown. Chapters of all subjects (use the chapter id):"]
        for s in subs.values():
            L.append(f"{s['id']} ({s['level']} {s['name']}): " + "; ".join(f"c{c['no']} {c['name']}" for c in s["chapters"]))
        txt = "\n".join(L)
    return txt[:max_chars]


def resolve(tag_id):
    """'hsc_physics_1/c4/t2/s1' -> {subject, chapter{no,name}, topic, subtopic, id}  or None if the id is not in the syllabus."""
    if not tag_id or not isinstance(tag_id, str): return None
    tag_id = tag_id.strip().strip("/")
    parts = tag_id.split("/")
    s = load().get(parts[0])
    if not s: return None
    out = {"id": tag_id, "subject": s["id"], "subject_name": s["name"], "chapter": None, "topic": None, "subtopic": None}
    if len(parts) > 1:
        c = next((c for c in s["chapters"] if c["id"] == "/".join(parts[:2])), None)
        if not c: return None
        out["chapter"] = {"no": c["no"], "name": c["name"]}
        if len(parts) > 2:
            t = next((t for t in c["topics"] if t["id"] == "/".join(parts[:3])), None)
            if not t: return None
            out["topic"] = t["name"]
            if len(parts) > 3:
                x = next((x for x in t["subtopics"] if x["id"] == tag_id), None)
                if not x: return None
                out["subtopic"] = x["name"]
    return out

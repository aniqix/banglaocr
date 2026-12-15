import hashlib, json, os, datetime, concurrent.futures as cf
import cv2, numpy as np
import pymupdf as fitz
from . import pages as P, textlayer as T, engines as E, structure, validate as V, report, assemble as A, syllabus as SY

VERSION = "0.2"
SCHEMA_VERSION = "1.0"
CONFIRM_PAGES = 20


def parse_pages(spec, n):
    if not spec: return list(range(n))
    out = []
    for part in str(spec).split(","):
        part = part.strip()
        if not part: continue
        a, _, b = part.partition("-")
        out += list(range(int(a) - 1, int(b or a)))
    return sorted({p for p in out if 0 <= p < n})


def _valid_bbox(b):
    try:
        x0, y0, x1, y1 = [float(v) for v in b]
        return 0 <= x0 < x1 <= 1000 and 0 <= y0 < y1 <= 1000 and (x1 - x0) * (y1 - y0) >= 1500
    except Exception:
        return False


def _crop_norm(img, bbox, margin=14):
    h, w = img.shape[:2]
    x0, y0, x1, y1 = [float(v) / 1000 for v in bbox]
    return img[max(0, int(y0 * h) - margin):min(h, int(y1 * h) + margin), max(0, int(x0 * w) - margin):min(w, int(x1 * w) + margin)]


def _rel(path, out): return os.path.relpath(path, out).replace(os.sep, "/")


def prepare(doc, page_ids, columns, max_tile, out, fonts, text_kind, unit, log, progress=None):
    """Render + clean every page, cut it into reading units. unit='page': one unit per page (fewest API requests);
    unit='tile': columns cut into ~max_tile px tiles. Returns (tiles, page_meta, page_heads)."""
    tiles, page_meta, page_heads = [], [], {}
    for k, pi in enumerate(page_ids):
        if progress: progress("preparing", k, len(page_ids))
        page = doc[pi]
        lines = T.lines(page, fonts) if text_kind != "none" else []
        born_digital = len("".join(l["text"] for l in lines)) > 60
        for l in sorted(lines, key=lambda l: l["bbox"][1])[:14]:          # exam-paper heading near the top of a native page
            if len(l["text"]) < 70 and structure.parse_source(l["text"]) and not structure.NUM_RE.match(l["text"]):
                page_heads[pi + 1] = l["text"].strip(); break
        img = P.render_page(page)
        angle = 0.0
        if not born_digital:                       # photos/scans: clean up. Born-digital pages are already straight.
            img, _ = P.crop_page_border(img)
            img, angle = P.straighten(img)
        scale = img.shape[1] / page.rect.width
        regions = P.layout(img, columns, True, max_tile)
        body = [r for r in regions if r["kind"] == "body"]
        ncols = len({r["col"] for r in body})
        page_meta.append({"page": pi + 1, "pixels": [int(img.shape[1]), int(img.shape[0])], "rotation_applied_deg": round(angle, 2),
                          "text_layer": born_digital, "columns": ncols})
        def hint_for(box):
            x0, y0, x1, y1 = box
            return T.region_text(lines, (x0 / scale, y0 / scale, x1 / scale, y1 / scale)) if born_digital else ("", [])
        if unit == "page":
            path = os.path.join(out, "tiles", f"p{pi + 1:03d}_page.png"); cv2.imwrite(path, img)
            hint, unk = "", []
            if born_digital:                      # hint column by column so the draft keeps the printed reading order
                parts = []
                for r in sorted(regions, key=lambda r: ({"header": 0, "body": 1, "footer": 2}[r["kind"]], r["col"], r["tile"])):
                    h, u = hint_for(r["box"]); unk += u
                    if h: parts.append((f"--- column {r['col']} ---\n" if r["kind"] == "body" and ncols > 1 and r["tile"] == 0 else "") + h)
                hint = "\n".join(parts); unk = sorted(set(unk))
            ink = float((P._ink(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)) > 0).mean())
            tiles.append({"id": f"p{pi + 1:03d}_page", "page": pi + 1, "col": 0, "tile": 0, "kind": "page", "box": [0, 0, int(img.shape[1]), int(img.shape[0])],
                          "crop": _rel(path, out), "hint": hint, "unknown_glyphs": unk, "ink": ink, "hard_cut": False,
                          "_path": path, "_size": [int(img.shape[1]), int(img.shape[0])]})
            continue
        prev = {}
        for r in regions:
            x0, y0, x1, y1 = [int(v) for v in r["box"]]
            tile = img[y0:y1, x0:x1]
            tid = f"p{pi + 1:03d}_c{r['col']}_t{r['tile']}"
            path = os.path.join(out, "tiles", tid + ".png"); cv2.imwrite(path, tile)
            hint, unk = hint_for((x0, y0, x1, y1))
            ink = float((P._ink(cv2.cvtColor(tile, cv2.COLOR_BGR2GRAY)) > 0).mean())
            key = (r["kind"], r["col"])
            hard = r["tile"] > 0 and key in prev and y0 < prev[key]
            prev[key] = y1
            tiles.append({"id": tid, "page": pi + 1, "col": r["col"], "tile": r["tile"], "kind": r["kind"], "box": [x0, y0, x1, y1],
                          "crop": _rel(path, out), "hint": hint, "unknown_glyphs": unk, "ink": ink, "hard_cut": hard,
                          "_path": path, "_size": [int(tile.shape[1]), int(tile.shape[0])]})
    return tiles, page_meta, page_heads


def estimate(tiles, engine):
    px = sum(min(t["_size"][0] * t["_size"][1], 3072 * 3072) for t in tiles)
    return {"pages": len({t["page"] for t in tiles}), "requests": len(tiles) if engine not in ("text", "tesseract") else 0,
            "approx_input_image_tokens": int(px / 750), "assumed_output_tokens": len(tiles) * (6000 if tiles and tiles[0]["kind"] == "page" else 1500)}


def read_tile(eng, t, name, model, cache_dir, use_hint, subject, tikz):
    hint = t["hint"] if use_hint else ""
    png = open(t["_path"], "rb").read()
    if name == "text":
        res = structure.parse_text(t["hint"], source="text-layer")
        for it in res["items"]:
            if t["unknown_glyphs"]: it["unknown_glyphs"] = t["unknown_glyphs"]
        return res, False
    prompt = E.user_prompt(hint, t["kind"], SY.prompt_block(subject) if name in ("claude", "gemini", "gemini-pro") else "", tikz)
    h = hashlib.sha1(png + f"{name}|{model}|{prompt}|{E.SYSTEM}".encode()).hexdigest()[:24]
    cp = os.path.join(cache_dir, h + ".json")
    if os.path.exists(cp):
        return json.load(open(cp, encoding="utf-8")), True
    res = eng.read(cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR), prompt)
    with open(cp, "w", encoding="utf-8") as f: json.dump(res, f, ensure_ascii=False)
    return res, False


def _subject_from_items(res_list):
    txt = []
    for res in res_list:
        for it in (res or {}).get("items", []) or []:
            if isinstance(it, dict) and it.get("kind") in ("header", "footer", "section_heading", "heading", "front_matter", "text"):
                txt.append(str(it.get("text", "")))
    return SY.detect_subject("\n".join(txt))


def run(pdf, out_root="out", engine="auto", model=None, tag=None, pages=None, workers=None, columns="auto",
        max_tile=1300, use_hint=True, dry_run=False, log=print, job=None, progress=None,
        unit="auto", subject="auto", tikz=False, confirm=None):
    """progress(stage, done, total): stage = preparing | reading | writing | done.
    confirm(estimate) -> bool is asked before reading more than CONFIRM_PAGES pages with an API engine (None = do not ask)."""
    raw = open(pdf, "rb").read()
    sha = hashlib.sha256(raw).hexdigest()[:12]
    job = job or f"job-{datetime.datetime.now():%Y%m%d-%H%M%S}-{sha[:6]}"       # never derived from the file name
    out = os.path.join(out_root, job)
    for d in ("tiles", "crops", "figures"): os.makedirs(os.path.join(out, d), exist_ok=True)
    cache_dir = os.path.join(out_root, "_cache"); os.makedirs(cache_dir, exist_ok=True)
    doc = fitz.open(stream=raw, filetype="pdf")
    ids = parse_pages(pages, len(doc))
    sample = sorted(set(ids[:8]) | set(range(min(len(doc), 12))))
    fonts = T.classify_fonts(doc, sample) if ids else {}
    text_kind = T.doc_text_kind(doc, fonts) if ids else "none"
    if engine == "auto":
        engine = E.pick_auto() or ("text" if text_kind != "none" else "tesseract")
        log(f"engine auto -> {engine}")
    model_engine = engine in ("claude", "gemini", "gemini-pro")
    if unit == "auto": unit = "page" if engine in ("gemini", "gemini-pro") else "tile"
    if subject in (None, "", "auto"):
        heads = "\n".join(l["text"] for i in sample for l in T.lines(doc[i], fonts)[:6]) if text_kind != "none" else ""
        subject = SY.detect_subject(heads)
    elif subject not in SY.load():
        raise ValueError(f"unknown subject '{subject}'; known: {', '.join(SY.load())}")
    log(f"{len(doc)} pages in file, processing {len(ids)}; text layer: {text_kind}; subject: {subject or 'not detected yet'}; unit: {unit}")
    tiles, page_meta, page_heads = prepare(doc, ids, columns, max_tile, out, fonts, text_kind, unit, log, progress)
    est = estimate(tiles, engine)
    if dry_run:
        log(json.dumps(est)); return {"job": job, "estimate": est, "regions": len(tiles)}
    if model_engine and confirm is not None and est["pages"] > CONFIRM_PAGES and not confirm(est):
        log("cancelled."); return {"job": job, "estimate": est, "cancelled": True}
    eng = E.make(engine, model) if engine != "text" else None
    mname = getattr(eng, "model", "") if eng else ""
    if mname: log(f"model: {mname}")
    if workers is None: workers = 2 if engine.startswith("gemini") else 4
    if not model_engine: log("NOTE: offline mode. Results are best-effort; use a Gemini key for formulas, answer grids and figures.")

    results, stop, done_n = {}, [], [0]
    if progress: progress("reading", 0, len(tiles))
    def work(t, subj):
        if stop: return t["id"], None, ("not read: " if stop[0][0] == "quota" else "skipped: ") + stop[0][1][:200]
        try: return t["id"], read_tile(eng, t, engine, mname, cache_dir, use_hint, subj, tikz), None
        except E.QuotaExhausted as e: stop.append(("quota", str(e))); return t["id"], None, f"not read: {e}"[:300]
        except E.FatalEngineError as e: stop.append(("fatal", str(e))); return t["id"], None, f"{e}"[:300]
        except Exception as e: return t["id"], None, f"{type(e).__name__}: {e}"[:300]
    def batch(ts, subj):
        with cf.ThreadPoolExecutor(max_workers=workers if model_engine else 1) as ex:
            for tid, res, err in ex.map(lambda t: work(t, subj), ts):
                results[tid] = (res, err); done_n[0] += 1
                if progress: progress("reading", done_n[0], len(tiles))
                log(f"[{done_n[0]}/{len(tiles)}] {tid}: " + (f"FAILED {err}" if err else f"{len(res[0].get('items', []))} items{' (cached)' if res[1] else ''}"))
    first = []
    if model_engine and not subject:                 # read a few pages first to learn the subject, then use its full topic list
        first = tiles[:min(3, len(tiles))]
        for t in first:
            batch([t], None)
            subject = _subject_from_items([results[t["id"]][0][0] for t in first if results.get(t["id"], (None,))[0]])
            if subject: log(f"subject detected: {subject}"); break
        first = [t for t in tiles if t["id"] in results]
    batch([t for t in tiles if t["id"] not in results], subject)
    status = "complete"
    if stop:
        kind, msg = stop[0]
        status = "paused_quota" if kind == "quota" else "engine_failed"
        log(("\nPAUSED: " if kind == "quota" else f"\nSTOPPED: the {engine} engine cannot work, so the remaining regions were skipped.\n") + msg)

    for t in tiles:
        res, err = results.get(t["id"], (None, "not read"))
        t["error"] = err
        got = res[0] if res else {"items": []}
        t["n_items"] = len(got.get("items", []) or [])
        t["text"] = "\n".join(str(i.get("text", "")) for i in got.get("items", []) or [] if isinstance(i, dict))
        if res and got.get("notes"): t["reader_notes"] = str(got["notes"])[:500]
    items = A.collect(tiles, results)
    bad_tags, major = A.tag_syllabus(items, subject)
    subject = subject or major
    sections = A.sectionize(items, page_heads, subject)
    links = A.link(items, sections)
    tiles_pub = [{k: v for k, v in t.items() if not k.startswith("_")} for t in tiles]
    issues = V.validate(items, tiles_pub, sections, links, bad_tags, "model" if model_engine else ("text" if engine == "text" else "tesseract"))

    paths = {t["id"]: t["_path"] for t in tiles}
    byid = {i["id"]: i for i in issues}
    img_cache = {}
    def tile_img(tid):
        if tid not in img_cache: img_cache.clear(); img_cache[tid] = cv2.imread(paths[tid])
        return img_cache[tid]
    for it in items:
        if _valid_bbox(it.get("bbox")) and (it.get("issue_ids") or it["kind"] in ("mcq", "creative", "explanation", "answer_key")):
            cp = os.path.join(out, "crops", it["id"] + ".png"); cv2.imwrite(cp, _crop_norm(tile_img(it["tile_id"]), it["bbox"]))
            it["crop"] = _rel(cp, out)
            for iid in it.get("issue_ids", []): byid[iid]["crop"] = it["crop"]
        fig = it.get("figure")
        if isinstance(fig, dict) and _valid_bbox(fig.get("bbox")):
            fp = os.path.join(out, "figures", it["id"] + ".png"); cv2.imwrite(fp, _crop_norm(tile_img(it["tile_id"]), fig["bbox"], 6))
            fig["path"] = _rel(fp, out)
            if fig.get("tikz"): fig["tikz_verified"] = False
    subj = SY.load().get(subject) if subject else None
    if progress: progress("writing", 0, 1)
    doc_out = {"schema_version": SCHEMA_VERSION,
               "job": {"id": job, "tag": tag, "created": datetime.datetime.now().isoformat(timespec="seconds"), "tool": f"banglaocr {VERSION}",
                       "engine": engine, "model": mname, "pages": len(ids), "page_numbers": [i + 1 for i in ids], "source_sha256_12": sha,
                       "text_layer": text_kind, "status": status, "subject": ({"id": subj["id"], "name": subj["name"], "level": subj["level"], "name_en": subj["name_en"]} if subj else None),
                       "settings": {"columns": columns, "unit": unit, "max_tile_px": max_tile, "text_layer_hint": use_hint, "tikz": bool(tikz)}},
               "pages": page_meta, "sections": sections, "regions": tiles_pub, "items": items, "issues": issues,
               "syllabus": subj or {"subjects": {k: {"name": v["name"], "level": v["level"]} for k, v in SY.load().items()}}}
    report.write_all(doc_out, out)
    if progress: progress("done", 1, 1)
    sev = lambda s: sum(i["severity"] == s for i in issues)
    q = sum(it["kind"] in ("mcq", "creative") for it in items)
    log(f"\nDone: {q} questions in {len(sections)} sections, {len(items)} items, {sev('error')} errors, {sev('warning')} warnings, {sev('info')} info"
        f"{' (PARTIAL: run the same command again later to finish)' if status == 'paused_quota' else ''}\nOutput: {out}\nOpen {os.path.join(out, 'review.html')} to review flagged items.")
    return doc_out

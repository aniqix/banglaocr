import hashlib, json, os, re, time, datetime, concurrent.futures as cf
import cv2, numpy as np
import pymupdf as fitz
from . import pages as P, textlayer as T, engines as E, structure, validate as V, report

VERSION = "0.1"


def parse_pages(spec, n):
    if not spec: return list(range(n))
    out = []
    for part in spec.split(","):
        a, _, b = part.strip().partition("-")
        out += list(range(int(a) - 1, int(b or a)))
    return [p for p in out if 0 <= p < n]


def _valid_bbox(b):
    try:
        x0, y0, x1, y1 = [float(v) for v in b]
        return 0 <= x0 < x1 <= 1000 and 0 <= y0 < y1 <= 1000 and (x1 - x0) * (y1 - y0) >= 3000
    except Exception:
        return False


def _crop_norm(tile_img, bbox, margin=14):
    h, w = tile_img.shape[:2]
    x0, y0, x1, y1 = [float(v) / 1000 for v in bbox]
    return tile_img[max(0, int(y0 * h) - margin):min(h, int(y1 * h) + margin), max(0, int(x0 * w) - margin):min(w, int(x1 * w) + margin)]


def prepare(doc, page_ids, columns, max_tile, out, fonts, text_kind, log, progress=None):
    tiles, page_meta = [], []
    for k, pi in enumerate(page_ids):
        if progress: progress("preparing", k, len(page_ids))
        page = doc[pi]
        lines = T.lines(page, fonts) if text_kind != "none" else []
        born_digital = len("".join(l["text"] for l in lines)) > 60
        img = P.render_page(page)
        angle = 0.0
        if not born_digital:                       # photos/scans: clean up. Born-digital pages are already straight.
            img, _ = P.crop_page_border(img)
            img, angle = P.straighten(img)
        scale = img.shape[1] / page.rect.width
        regions = P.layout(img, columns, True, max_tile)
        page_meta.append({"page": pi + 1, "pixels": [int(img.shape[1]), int(img.shape[0])], "rotation_applied_deg": round(angle, 2),
                          "text_layer": born_digital, "columns": len({r["col"] for r in regions if r["kind"] == "body"})})
        prev = {}
        for r in regions:
            x0, y0, x1, y1 = [int(v) for v in r["box"]]
            tile = img[y0:y1, x0:x1]
            tid = f"p{pi + 1:03d}_c{r['col']}_t{r['tile']}"
            path = os.path.join(out, "tiles", tid + ".png"); cv2.imwrite(path, tile)
            hint, unk = "", []
            if born_digital: hint, unk = T.region_text(lines, (x0 / scale, y0 / scale, x1 / scale, y1 / scale))
            ink = float((P._ink(cv2.cvtColor(tile, cv2.COLOR_BGR2GRAY)) > 0).mean())
            key = (r["kind"], r["col"])
            hard = r["tile"] > 0 and key in prev and y0 < prev[key]
            prev[key] = y1
            tiles.append({"id": tid, "page": pi + 1, "col": r["col"], "tile": r["tile"], "kind": r["kind"], "box": [x0, y0, x1, y1],
                          "crop": os.path.relpath(path, out).replace(os.sep, "/"), "hint": hint, "unknown_glyphs": unk, "ink": ink, "hard_cut": hard,
                          "_path": path, "_size": [int(tile.shape[1]), int(tile.shape[0])]})
    return tiles, page_meta


def estimate(tiles):
    px = sum(min(t["_size"][0] * t["_size"][1], 1568 * 1568) for t in tiles)
    return {"regions": len(tiles), "approx_input_image_tokens": int(px / 750), "assumed_output_tokens": len(tiles) * 1500}


def read_tile(eng, t, name, model, cache_dir, use_hint):
    hint = t["hint"] if use_hint else ""
    png = open(t["_path"], "rb").read()
    h = hashlib.sha1(png + f"{name}|{model}|{hint}|{E.SCHEMA}".encode()).hexdigest()[:20]
    cp = os.path.join(cache_dir, h + ".json")
    if os.path.exists(cp):
        return json.load(open(cp, encoding="utf-8")), True
    if name == "text":
        res = structure.parse_text(hint, source="text-layer")
        for it in res["items"]:
            it["uncertain"] = True
            it["uncertain_reason"] = "read from the PDF text layer only: formulas, symbols drawn as images and option letters are not captured"
            if t["unknown_glyphs"]: it["unknown_glyphs"] = t["unknown_glyphs"]
    else:
        res = eng.read(cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR), hint, t["kind"])
    json.dump(res, open(cp, "w", encoding="utf-8"), ensure_ascii=False)
    return res, False


def run(pdf, out_root="out", engine="auto", model=None, tag=None, pages=None, workers=4, columns="auto",
        max_tile=1300, use_hint=True, dry_run=False, log=print, job=None, progress=None):
    """progress(stage, done, total) is called as work advances (stage: preparing | reading | writing | done)."""
    raw = open(pdf, "rb").read()
    sha = hashlib.sha256(raw).hexdigest()[:12]
    job = job or f"job-{datetime.datetime.now():%Y%m%d-%H%M%S}-{sha[:6]}"       # never derived from the file name
    out = os.path.join(out_root, job)
    for d in ("tiles", "crops", "figures"): os.makedirs(os.path.join(out, d), exist_ok=True)
    cache_dir = os.path.join(out_root, "_cache"); os.makedirs(cache_dir, exist_ok=True)
    doc = fitz.open(stream=raw, filetype="pdf")
    ids = parse_pages(pages, len(doc))
    fonts = T.classify_fonts(doc, ids[:6]) if ids else {}
    text_kind = T.doc_text_kind(doc, fonts) if ids else "none"
    log(f"{len(doc)} pages in file, processing {len(ids)}; text layer: {text_kind}")
    tiles, page_meta = prepare(doc, ids, columns, max_tile, out, fonts, text_kind, log, progress)
    est = estimate(tiles)
    if engine == "auto":
        engine = E.pick_auto() or ("text" if text_kind != "none" else "tesseract")
        log(f"engine auto -> {engine}")
    if progress: progress("reading", 0, len(tiles))
    if dry_run:
        log(json.dumps(est)); return {"job": job, "estimate": est, "regions": len(tiles)}
    eng = None if engine == "text" else E.make(engine, model)
    mname = getattr(eng, "model", "") if eng else ""
    if engine in ("tesseract", "text"): log("NOTE: offline mode. Results are best-effort and every item is flagged for review.")

    results = {}
    fatal = []
    def work(t):
        if fatal: return t["id"], None, "skipped: " + fatal[0][:200]
        try: return t["id"], read_tile(eng, t, engine, mname, cache_dir, use_hint), None
        except E.FatalEngineError as e:
            fatal.append(str(e)); return t["id"], None, f"{e}"[:300]
        except Exception as e: return t["id"], None, f"{type(e).__name__}: {e}"[:300]
    with cf.ThreadPoolExecutor(max_workers=workers if engine in ("claude", "gemini") else 1) as ex:
        for k, (tid, res, err) in enumerate(ex.map(work, tiles), 1):
            results[tid] = (res, err)
            if progress: progress("reading", k, len(tiles))
            log(f"[{k}/{len(tiles)}] {tid}: " + (f"FAILED {err}" if err else f"{len(res[0].get('items', []))} items{' (cached)' if res[1] else ''}"))

    if fatal:
        log(f"\nSTOPPED: the {engine} engine cannot work, so the remaining regions were skipped.\n{fatal[0]}\nRun 'python ocr.py doctor' after fixing it.")
    items, counters = [], {}
    for t in tiles:
        res, err = results[t["id"]]
        t["error"] = err
        got = (res[0] if res else {"items": []})
        t["n_items"] = len(got.get("items", []))
        t["text"] = "\n".join(str(i.get("text", "")) for i in got.get("items", []))
        for raw_it in got.get("items", []):
            it = {k: raw_it.get(k) for k in ("kind", "number", "text", "stem", "options", "statements", "parts", "answers", "figure", "bbox", "uncertain", "uncertain_reason", "unknown_glyphs") if raw_it.get(k) not in (None, "", [], {})}
            it.setdefault("kind", "text"); it.setdefault("text", ""); it["number"] = str(it.get("number", "") or "").translate(structure.TR).strip(" .")
            it["uncertain"] = bool(it.get("uncertain"))
            it["page"], it["column"], it["tile_id"], it["crop"] = t["page"], t["col"], t["id"], t["crop"]
            it["_tile"] = t
            items.append(it)
    # merge items that continue across a tile/column boundary
    merged = []
    for it in items:
        if it["kind"] == "continuation" and merged:
            p = merged[-1]
            p["text"] += "\n" + it["text"]
            for k in ("options",): 
                if it.get(k): p.setdefault(k, {}).update(it[k])
            if it.get("parts"): p.setdefault("parts", []).extend(it["parts"])
            if it.get("answers"): p.setdefault("answers", {}).update(it["answers"])
            if it.get("uncertain"): p["uncertain"] = True; p["uncertain_reason"] = (p.get("uncertain_reason", "") + " " + it.get("uncertain_reason", "")).strip()
            p["merged_continuation"] = True
        else:
            if it["kind"] == "continuation": it["kind"] = "text"; it["uncertain"] = True; it["uncertain_reason"] = "starts mid-item but no previous item was found"
            merged.append(it)
    for it in merged:
        key = (it["page"], it["column"]); counters[key] = counters.get(key, 0) + 1
        it["id"] = f"p{it['page']:03d}-c{it['column']}-{counters[key]:02d}"
    tiles_pub = [{k: v for k, v in t.items() if not k.startswith("_")} for t in tiles]
    issues = V.validate(merged, tiles_pub, hints_ok=(engine in ("claude", "gemini")))
    paths = {t["id"]: t["_path"] for t in tiles}
    byid = {i["id"]: i for i in issues}
    for it in merged:
        tile_img = None
        need = (it.get("issue_ids") and _valid_bbox(it.get("bbox"))) or (isinstance(it.get("figure"), dict) and _valid_bbox(it["figure"].get("bbox")))
        if need: tile_img = cv2.imread(paths[it["tile_id"]])
        if it.get("issue_ids") and _valid_bbox(it.get("bbox")):
            cp = os.path.join(out, "crops", it["id"] + ".png"); cv2.imwrite(cp, _crop_norm(tile_img, it["bbox"]))
            it["crop"] = os.path.relpath(cp, out).replace(os.sep, "/")
            for iid in it["issue_ids"]: byid[iid]["crop"] = it["crop"]
        fig = it.get("figure")
        if isinstance(fig, dict) and _valid_bbox(fig.get("bbox")):
            fp = os.path.join(out, "figures", it["id"] + ".png"); cv2.imwrite(fp, _crop_norm(tile_img, fig["bbox"], 6))
            fig["path"] = os.path.relpath(fp, out).replace(os.sep, "/")
        it.pop("_tile", None)
    doc_out = {"job": {"id": job, "tag": tag, "created": datetime.datetime.now().isoformat(timespec="seconds"), "tool": f"banglaocr {VERSION}",
                       "engine": engine, "model": mname, "pages": len(ids), "source_sha256_12": sha, "text_layer": text_kind,
                       "settings": {"columns": columns, "max_tile_px": max_tile, "text_layer_hint": use_hint}},
               "pages": page_meta, "regions": tiles_pub, "items": merged, "issues": issues}
    if progress: progress("writing", 0, 1)
    report.write_all(doc_out, out)
    if progress: progress("done", 1, 1)
    sev = lambda s: sum(i["severity"] == s for i in issues)
    log(f"\nDone: {len(merged)} items, {sev('error')} errors, {sev('warning')} warnings, {sev('info')} info\nOutput: {out}\nOpen {os.path.join(out, 'review.html')} to review flagged items.")
    return doc_out

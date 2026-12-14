"""Password-protected web front end: upload a PDF, watch progress, open review.html, download results.

Environment:
  BANGLAOCR_PASSWORD   required: the one password that opens the site
  BANGLAOCR_DATA       where uploads, jobs and the cache live (default ./data)
  ANTHROPIC_API_KEY / GEMINI_API_KEY   the reading engine (same as the CLI)

Run locally:  python ocr.py web            (then open http://127.0.0.1:8000)
"""
import datetime, hashlib, hmac, html, io, json, os, queue, shutil, threading, time, traceback, zipfile
from pathlib import Path

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse

from . import engines as E

DATA = Path(os.environ.get("BANGLAOCR_DATA", "data")).resolve()
JOBS = DATA / "jobs"
UPLOADS = DATA / "uploads"
MAX_UPLOAD = int(os.environ.get("BANGLAOCR_MAX_UPLOAD_MB", "400")) * 1024 * 1024
COOKIE = "banglaocr_auth"

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
_q: "queue.Queue[str]" = queue.Queue()
_lock = threading.Lock()


# ---------------------------------------------------------------- auth
def _password():
    return os.environ.get("BANGLAOCR_PASSWORD", "")


def _token():
    # changes whenever the password changes, so changing it logs every browser out
    return hmac.new(_password().encode(), b"banglaocr-session-v1", hashlib.sha256).hexdigest()


def _authed(req: Request):
    return bool(_password()) and hmac.compare_digest(req.cookies.get(COOKIE, ""), _token())


@app.middleware("http")
async def guard(req: Request, call_next):
    if req.url.path in ("/login", "/healthz") or _authed(req):
        resp = await call_next(req)
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        return resp
    if req.url.path.startswith("/api/"):
        return JSONResponse({"error": "login required"}, 401)
    return RedirectResponse("/login", 303)


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/login", response_class=HTMLResponse)
def login_page(err: str = ""):
    msg = ""
    if not _password(): msg = "<p class=err>BANGLAOCR_PASSWORD is not set on the server, so nobody can log in.</p>"
    elif err: msg = "<p class=err>Wrong password.</p>"
    return _page("Log in", f"""<form method=post action=/login class="card narrow">
<h1>banglaocr</h1>{msg}
<label>Password<input type=password name=password autofocus required autocomplete=current-password></label>
<button>Log in</button></form>""")


@app.post("/login")
def login(req: Request, password: str = Form(...)):
    if not _password() or not hmac.compare_digest(password.encode(), _password().encode()):
        time.sleep(1.5)                                  # slows down guessing
        return RedirectResponse("/login?err=1", 303)
    r = RedirectResponse("/", 303)
    secure = req.headers.get("x-forwarded-proto", req.url.scheme) == "https"
    r.set_cookie(COOKIE, _token(), max_age=60 * 60 * 24 * 30, httponly=True, samesite="lax", secure=secure)
    return r


@app.post("/logout")
def logout():
    r = RedirectResponse("/login", 303); r.delete_cookie(COOKIE); return r


# ---------------------------------------------------------------- job state
def _status_path(jid): return JOBS / jid / "status.json"


def _read(jid):
    try: return json.loads(_status_path(jid).read_text(encoding="utf-8"))
    except Exception: return None


def _write(st):
    p = _status_path(st["id"]); p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp"); tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8"); os.replace(tmp, p)


def _update(jid, **kw):
    with _lock:
        st = _read(jid) or {"id": jid}
        st.update(kw); _write(st)
        return st


def _all_jobs():
    if not JOBS.exists(): return []
    out = [s for d in JOBS.iterdir() if d.is_dir() and not d.name.startswith("_") for s in [_read(d.name)] if s]
    return sorted(out, key=lambda s: s.get("created", ""), reverse=True)


def _safe_id(jid):
    return jid.startswith("job-") and all(c.isalnum() or c == "-" for c in jid) and (JOBS / jid).is_dir()


# ---------------------------------------------------------------- worker
def _worker():
    while True:
        jid = _q.get()
        try: _do_job(jid)
        except Exception: traceback.print_exc()          # never let one bad job stop the queue


def _do_job(jid):
    from .run import run
    if True:
        st = _read(jid)
        if not st or st.get("state") not in ("queued",):
            return
        logs = []
        def log(*a):
            line = " ".join(str(x) for x in a)
            logs.append(line); del logs[:-200]
            _update(jid, log=logs[-200:])
        def progress(stage, done, total):
            _update(jid, stage=stage, done=done, total=total)
        _update(jid, state="running", started=_now(), stage="preparing", done=0, total=0, error=None)
        o = st["options"]
        try:
            res = run(str(UPLOADS / f"{jid}.pdf"), str(JOBS), o["engine"], o.get("model") or None, st.get("tag") or None,
                      o.get("pages") or None, int(o.get("workers", 4)), o.get("columns", "auto"), 1300,
                      not o.get("no_hint"), bool(o.get("dry_run")), log=log, job=jid, progress=progress)
            if o.get("dry_run"):
                _update(jid, state="estimated", finished=_now(), summary={"estimate": res.get("estimate")})
            else:
                iss = res["issues"]
                _update(jid, state="done", finished=_now(), stage="done", summary={
                    "pages": res["job"]["pages"], "items": len(res["items"]), "engine": res["job"]["engine"],
                    "errors": sum(i["severity"] == "error" for i in iss), "warnings": sum(i["severity"] == "warning" for i in iss)})
        except Exception as e:
            _update(jid, state="failed", finished=_now(), error=f"{type(e).__name__}: {e}"[:600], trace=traceback.format_exc()[-3000:])


def _now(): return datetime.datetime.now().isoformat(timespec="seconds")


@app.on_event("startup")
def _start():
    for d in (JOBS, UPLOADS): d.mkdir(parents=True, exist_ok=True)
    # jobs that were queued or running when the server stopped are resumed (finished regions come from the cache)
    for st in sorted(_all_jobs(), key=lambda s: s.get("created", "")):
        if st.get("state") in ("queued", "running"):
            _update(st["id"], state="queued", note="resumed after a server restart"); _q.put(st["id"])
    threading.Thread(target=_worker, daemon=True).start()


# ---------------------------------------------------------------- pages
@app.get("/", response_class=HTMLResponse)
def home():
    auto = E.pick_auto()
    keys = (f"Reading engine: <b>{auto}</b> (API key found)" if auto else
            "<span class=err>No ANTHROPIC_API_KEY or GEMINI_API_KEY on the server.</span> Only the PDF's own text layer can be used, and scanned image-only PDFs cannot be read.")
    return _page("banglaocr", f"""
<header><h1>banglaocr</h1><form method=post action=/logout><button class=link>Log out</button></form></header>
<form class=card method=post action=/jobs enctype=multipart/form-data id=up>
  <h2>New job</h2>
  <p class=mut>{keys}</p>
  <label>PDF<input type=file name=file accept="application/pdf,.pdf" required></label>
  <div class=grid>
    <label>Your label (optional)<input name=tag maxlength=60 placeholder="e.g. physics-1st-board"></label>
    <label>Pages (blank = all)<input name=pages placeholder="e.g. 1-5,8" pattern="[0-9,\\- ]*"></label>
    <label>Engine<select name=engine><option value=auto>auto</option><option value=claude>claude</option><option value=gemini>gemini</option><option value=text>text layer only</option></select></label>
    <label>Columns<select name=columns><option>auto</option><option>1</option><option>2</option><option>3</option></select></label>
  </div>
  <label class=check><input type=checkbox name=dry_run value=1> Estimate only (split pages and estimate size, read nothing)</label>
  <button id=go>Upload and start</button> <span id=upmsg class=mut></span>
</form>
<h2>Jobs</h2><div id=jobs class=mut>loading…</div>
<script>
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}}[c]));
document.getElementById('up').addEventListener('submit',()=>{{document.getElementById('go').disabled=true;document.getElementById('upmsg').textContent='uploading…'}});
function bar(j){{if(!j.total)return '';const p=Math.round(100*j.done/j.total);return `<div class=bar><i style="width:${{p}}%"></i></div><span class=mut>${{esc(j.stage)}} ${{j.done}}/${{j.total}}</span>`}}
async function load(){{
  const r=await fetch('/api/jobs'); if(r.status===401){{location='/login';return}}
  const J=await r.json();
  document.getElementById('jobs').innerHTML=J.length?J.map(j=>{{
    const s=j.summary||{{}}, o=j.options||{{}};
    let body='';
    if(j.state==='done') body=`<div>${{s.pages}} pages · ${{s.items}} items · <span class=err>${{s.errors}} errors</span> · <span class=warn>${{s.warnings}} warnings</span> · ${{esc(s.engine)}}</div>
      <div class=actions><a class=btn href="/jobs/${{j.id}}/review.html" target=_blank>Open review</a><a href="/jobs/${{j.id}}/result.json" target=_blank>result.json</a><a href="/jobs/${{j.id}}/result.md" target=_blank>result.md</a><a href="/jobs/${{j.id}}/issues.csv">issues.csv</a><a href="/jobs/${{j.id}}/download.zip">download all (zip)</a></div>`;
    else if(j.state==='estimated') body=`<div>Estimate: <code>${{esc(JSON.stringify(s.estimate))}}</code></div>`;
    else if(j.state==='failed') body=`<div class=err>${{esc(j.error)}}</div>`;
    else body=bar(j)+(j.log&&j.log.length?`<div class="mut small">${{esc(j.log[j.log.length-1])}}</div>`:'');
    const again=['done','failed','estimated'].includes(j.state)?`<form method=post action="/jobs/${{j.id}}/rerun"><button class=link title="finished regions are reused from the cache">${{j.state==='estimated'?'Run for real':'Run again'}}</button></form>`:'';
    const del=j.state!=='running'?`<form method=post action="/jobs/${{j.id}}/delete" onsubmit="return confirm('Delete this job and its files?')"><button class="link err">Delete</button></form>`:'';
    return `<div class=card><div class=row><b>${{esc(j.tag||j.id)}}</b><span class="pill ${{j.state}}">${{j.state}}</span><span class=mut>${{esc(j.created)}} · pages ${{esc(o.pages||'all')}} · ${{esc(o.engine)}}</span><span class=sp></span>${{again}}${{del}}</div>${{body}}
      ${{j.log&&j.log.length?`<details><summary class=mut>log</summary><pre>${{esc(j.log.join('\\n'))}}</pre></details>`:''}}</div>`}}).join(''):'No jobs yet.';
  if(J.some(j=>j.state==='queued'||j.state==='running')) setTimeout(load,2000);
}}
load();
</script>""")


@app.get("/api/jobs")
def api_jobs():
    return [{k: v for k, v in s.items() if k != "trace"} for s in _all_jobs()]


@app.post("/jobs")
async def create_job(file: UploadFile = File(...), tag: str = Form(""), pages: str = Form(""), engine: str = Form("auto"),
                     columns: str = Form("auto"), dry_run: str = Form("")):
    if engine not in ("auto", "claude", "gemini", "text"): engine = "auto"
    if columns not in ("auto", "1", "2", "3"): columns = "auto"
    pages = "".join(c for c in pages if c.isdigit() or c in ",-")
    UPLOADS.mkdir(parents=True, exist_ok=True)
    tmp = UPLOADS / f"incoming-{os.getpid()}-{time.time_ns()}.part"
    h, size = hashlib.sha256(), 0
    with open(tmp, "wb") as f:
        while chunk := await file.read(1 << 20):
            size += len(chunk)
            if size > MAX_UPLOAD:
                f.close(); tmp.unlink(missing_ok=True)
                return HTMLResponse(_page("Too large", f"<p class=card>File is larger than {MAX_UPLOAD >> 20} MB. <a href=/>Back</a></p>"), 413)
            h.update(chunk); f.write(chunk)
    with open(tmp, "rb") as f:
        if f.read(5) != b"%PDF-":
            tmp.unlink(missing_ok=True)
            return HTMLResponse(_page("Not a PDF", "<p class=card>That file is not a PDF. <a href=/>Back</a></p>"), 400)
    # the job id is a timestamp + content hash; the uploaded file name is never stored or shown
    jid = f"job-{datetime.datetime.now():%Y%m%d-%H%M%S}-{h.hexdigest()[:6]}"
    while (JOBS / jid).exists(): jid += "x"
    os.replace(tmp, UPLOADS / f"{jid}.pdf")
    _update(jid, created=_now(), state="queued", tag=tag.strip()[:60],
            options={"engine": engine, "pages": pages, "columns": columns, "dry_run": bool(dry_run), "workers": 4})
    _q.put(jid)
    return RedirectResponse("/", 303)


@app.post("/jobs/{jid}/rerun")
def rerun(jid: str):
    st = _read(jid) if _safe_id(jid) else None
    if st and st.get("state") in ("done", "failed", "estimated") and (UPLOADS / f"{jid}.pdf").exists():
        st["options"]["dry_run"] = False
        _update(jid, state="queued", options=st["options"], error=None, log=[], done=0, total=0); _q.put(jid)
    return RedirectResponse("/", 303)


@app.post("/jobs/{jid}/delete")
def delete(jid: str):
    st = _read(jid) if _safe_id(jid) else None
    if st and st.get("state") != "running":
        _update(jid, state="deleted")                         # the worker skips it if it is still queued
        shutil.rmtree(JOBS / jid, ignore_errors=True); (UPLOADS / f"{jid}.pdf").unlink(missing_ok=True)
    return RedirectResponse("/", 303)


@app.get("/jobs/{jid}/download.zip")
def download(jid: str):
    if not _safe_id(jid): return JSONResponse({"error": "not found"}, 404)
    root = JOBS / jid
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in root.rglob("*"):
            rel = p.relative_to(root).as_posix()
            if p.is_file() and rel != "status.json":
                z.write(p, f"{jid}/{rel}")
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{jid}.zip"'})


@app.get("/jobs/{jid}/{path:path}")
def job_file(jid: str, path: str):
    if not _safe_id(jid): return JSONResponse({"error": "not found"}, 404)
    root = (JOBS / jid).resolve()
    p = (root / (path or "review.html")).resolve()
    if not p.is_relative_to(root) or not p.is_file() or p.name == "status.json":
        return JSONResponse({"error": "not found"}, 404)
    return FileResponse(p)


# ---------------------------------------------------------------- shell
CSS = """:root{--bg:#fbfaf7;--fg:#1d1b18;--mut:#6b665e;--card:#fff;--bd:#e3ded4;--acc:#1f5f4a;--err:#b23a2b;--warn:#9a6a0b}
@media (prefers-color-scheme:dark){:root{--bg:#161514;--fg:#ece8e1;--mut:#a39d93;--card:#1f1e1c;--bd:#34312d;--acc:#7fc4a8;--err:#ff8a78;--warn:#e9b65a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.55 system-ui,"Noto Sans Bengali",sans-serif}
main{max-width:920px;margin:0 auto;padding:24px 20px 60px}header{display:flex;justify-content:space-between;align-items:center}
h1{font-size:22px;margin:0 0 12px}h2{font-size:17px;margin:28px 0 10px}
.card{background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:16px;margin-bottom:12px}.narrow{max-width:360px;margin:12vh auto}
label{display:block;margin:10px 0;font-weight:500}label.check{font-weight:400;display:flex;gap:8px;align-items:center}
input,select{display:block;width:100%;margin-top:4px;padding:8px 10px;border:1px solid var(--bd);border-radius:7px;background:var(--bg);color:var(--fg);font:inherit}
input[type=checkbox]{display:inline;width:auto;margin:0}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:0 14px}
button,.btn{padding:8px 16px;border:0;border-radius:7px;background:var(--acc);color:var(--bg);font:inherit;font-weight:600;cursor:pointer;text-decoration:none;display:inline-block}
button:disabled{opacity:.5}button.link{background:none;color:var(--mut);padding:0;font-weight:400;text-decoration:underline}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.sp{flex:1}.row form{margin:0}
.actions{display:flex;gap:14px;align-items:center;flex-wrap:wrap;margin-top:10px}.actions a{color:var(--acc)}.actions a.btn{color:var(--bg)}
.mut{color:var(--mut)}.small{font-size:13px}.err{color:var(--err)}.warn{color:var(--warn)}
.pill{font-size:12px;padding:1px 9px;border-radius:10px;border:1px solid var(--bd)}.pill.done{border-color:var(--acc);color:var(--acc)}.pill.failed{border-color:var(--err);color:var(--err)}
.bar{height:6px;background:var(--bd);border-radius:3px;margin:10px 0 4px;overflow:hidden}.bar i{display:block;height:100%;background:var(--acc);transition:width .4s}
pre{white-space:pre-wrap;font-size:12px;max-height:300px;overflow:auto;background:var(--bg);padding:8px;border-radius:6px}code{font-size:12px}"""


def _page(title, body):
    return f"""<!doctype html><html lang=bn><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<meta name=robots content="noindex,nofollow"><title>{html.escape(title)}</title><style>{CSS}</style></head><body><main>{body}</main></body></html>"""


def serve(host="127.0.0.1", port=8000):
    import uvicorn
    if not _password():
        print("Set BANGLAOCR_PASSWORD first, e.g. in PowerShell:  $env:BANGLAOCR_PASSWORD = 'choose-a-long-password'")
        raise SystemExit(1)
    print(f"banglaocr web on http://{host}:{port}  (data in {DATA})")
    uvicorn.run(app, host=host, port=port, proxy_headers=True, forwarded_allow_ips="*")

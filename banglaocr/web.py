"""Password-protected web front end: upload a PDF, watch progress, review and correct, download results.

Environment:
  BANGLAOCR_PASSWORD   required: the one password that opens the site
  BANGLAOCR_DATA       where uploads, jobs and the cache live (default ./data)
  GEMINI_API_KEY (or ANTHROPIC_API_KEY)   the reading engine (same as the CLI)

Run locally:  python ocr.py web            (then open http://127.0.0.1:8000)
"""
import datetime, hashlib, hmac, html, io, json, os, queue, shutil, threading, time, traceback, zipfile
from pathlib import Path

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse

from . import engines as E, syllabus as SY

DATA = Path(os.environ.get("BANGLAOCR_DATA", "data")).resolve()
JOBS = DATA / "jobs"
UPLOADS = DATA / "uploads"
MAX_UPLOAD = int(os.environ.get("BANGLAOCR_MAX_UPLOAD_MB", "400")) * 1024 * 1024
RESUME_EVERY_S = int(os.environ.get("BANGLAOCR_RESUME_MINUTES", "60")) * 60
COOKIE = "banglaocr_auth"
ENGINES = ("auto", "gemini", "gemini-pro", "claude", "text")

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
    if req.url.path.startswith("/api/") or req.method == "POST":
        return JSONResponse({"error": "login required"}, 401)
    return RedirectResponse("/login", 303)


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/login", response_class=HTMLResponse)
def login_page(err: str = ""):
    msg = ""
    if not _password(): msg = "<p class=err>সার্ভারে BANGLAOCR_PASSWORD সেট করা নেই, তাই কেউ লগইন করতে পারবে না।<br><span class=mut>BANGLAOCR_PASSWORD is not set on the server.</span></p>"
    elif err: msg = "<p class=err>ভুল পাসওয়ার্ড। <span class=mut>Wrong password.</span></p>"
    return _page("লগইন", f"""<form method=post action=/login class="card narrow">
<h1>banglaocr</h1>{msg}
<label>পাসওয়ার্ড <span class=mut>Password</span><input type=password name=password autofocus required autocomplete=current-password></label>
<button>লগইন</button></form>""")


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
    out = [s for d in JOBS.iterdir() if d.is_dir() and not d.name.startswith("_") for s in [_read(d.name)] if s and s.get("state") != "deleted"]
    return sorted(out, key=lambda s: s.get("created", ""), reverse=True)


def _safe_id(jid):
    return jid.startswith("job-") and all(c.isalnum() or c == "-" for c in jid) and (JOBS / jid).is_dir()


def _now(): return datetime.datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------------- worker
def _worker():
    while True:
        jid = _q.get()
        try: _do_job(jid)
        except Exception: traceback.print_exc()          # never let one bad job stop the queue


def _do_job(jid):
    from .run import run, CONFIRM_PAGES
    st = _read(jid)
    if not st or st.get("state") != "queued": return
    logs = []
    def log(*a):
        logs.append(" ".join(str(x) for x in a)); del logs[:-200]
        _update(jid, log=logs[-200:])
    def progress(stage, done, total): _update(jid, stage=stage, done=done, total=total)
    _update(jid, state="running", started=_now(), stage="preparing", done=0, total=0, error=None)
    o = st["options"]
    # big jobs with an API engine: estimate first and wait for the user's go-ahead
    dry = bool(o.get("dry_run")) or (not o.get("confirmed") and o.get("engine") != "text")
    try:
        res = run(str(UPLOADS / f"{jid}.pdf"), str(JOBS), o["engine"], o.get("model") or None, st.get("tag") or None,
                  o.get("pages") or None, None, o.get("columns", "auto"), 1300, True, dry, log=log, job=jid, progress=progress,
                  subject=o.get("subject") or "auto", tikz=bool(o.get("tikz")))
        if dry:
            est = res.get("estimate") or {}
            if o.get("dry_run"):
                _update(jid, state="estimated", finished=_now(), summary={"estimate": est})
            elif est.get("pages", 0) > CONFIRM_PAGES:
                _update(jid, state="awaiting_confirm", finished=_now(), summary={"estimate": est})
            else:
                o["confirmed"] = True; _update(jid, state="queued", options=o); _q.put(jid)
            return
        iss = res["issues"]
        j = res["job"]
        summary = {"pages": j["pages"], "items": len(res["items"]), "engine": j["engine"], "model": j.get("model"),
                   "questions": sum(i["kind"] in ("mcq", "creative") for i in res["items"]), "sections": len(res.get("sections", [])),
                   "subject": (j.get("subject") or {}).get("name"), "errors": sum(i["severity"] == "error" for i in iss),
                   "warnings": sum(i["severity"] == "warning" for i in iss)}
        if j.get("status") == "paused_quota":
            _update(jid, state="paused", finished=_now(), resume_at=time.time() + RESUME_EVERY_S, summary=summary)
        else:
            _update(jid, state="done", finished=_now(), stage="done", summary=summary)
    except Exception as e:
        _update(jid, state="failed", finished=_now(), error=f"{type(e).__name__}: {e}"[:600], trace=traceback.format_exc()[-3000:])


def _resumer():
    """Jobs paused by the daily free quota are retried every RESUME_EVERY_S (finished pages come from the cache)."""
    while True:
        time.sleep(60)
        for st in _all_jobs():
            if st.get("state") == "paused" and time.time() >= st.get("resume_at", 0):
                _update(st["id"], state="queued", note="automatic resume after the quota pause"); _q.put(st["id"])


@app.on_event("startup")
def _start():
    for d in (JOBS, UPLOADS): d.mkdir(parents=True, exist_ok=True)
    for st in sorted(_all_jobs(), key=lambda s: s.get("created", "")):
        if st.get("state") in ("queued", "running"):
            _update(st["id"], state="queued", note="resumed after a server restart"); _q.put(st["id"])
    threading.Thread(target=_worker, daemon=True).start()
    threading.Thread(target=_resumer, daemon=True).start()


# ---------------------------------------------------------------- pages
@app.get("/", response_class=HTMLResponse)
def home():
    auto = E.pick_auto()
    subs = SY.load()
    subj_opts = "".join(f'<option value="{html.escape(k)}">{html.escape(v["level"] + " " + v["name"])}</option>' for k, v in subs.items())
    return _page("banglaocr", f"""
<header><h1>banglaocr</h1><span><button class=link id=lang></button> · <form method=post action=/logout style="display:inline"><button class=link data-t=logout></button></form></span></header>
<form class=card method=post action=/jobs enctype=multipart/form-data id=up>
  <h2 data-t=new></h2>
  <p class=mut id=keyline data-auto="{html.escape(auto or '')}"></p>
  <label><span data-t=pdf></span><input type=file name=file accept="application/pdf,.pdf" required></label>
  <div class=grid>
    <label><span data-t=tag></span><input name=tag maxlength=60 data-ph=tagph></label>
    <label><span data-t=pages></span><input name=pages placeholder="1-5,8" pattern="[0-9,\\- ]*"></label>
    <label><span data-t=subject></span><select name=subject><option value=auto data-t=autodetect></option>{subj_opts}</select></label>
    <label><span data-t=engine></span><select name=engine><option value=auto>auto</option><option value=gemini>Gemini Flash</option><option value=gemini-pro>Gemini Pro</option><option value=claude>Claude</option><option value=text data-t=textonly></option></select></label>
    <label><span data-t=columns></span><select name=columns><option>auto</option><option>1</option><option>2</option><option>3</option></select></label>
  </div>
  <label class=check><input type=checkbox name=tikz value=1> <span data-t=tikz></span></label>
  <label class=check><input type=checkbox name=dry_run value=1> <span data-t=dry></span></label>
  <button id=go data-t=start></button> <span id=upmsg class=mut></span>
</form>
<h2 data-t=jobs></h2><div id=jobs class=mut>…</div>
<script>
const T={{bn:{{lang:'English',logout:'লগ আউট',new:'নতুন কাজ',pdf:'PDF ফাইল',tag:'আপনার লেবেল (ঐচ্ছিক)',tagph:'যেমন physics-1st-board',pages:'পৃষ্ঠা (খালি = সব)',subject:'বিষয়',autodetect:'নিজে শনাক্ত করুক',
 engine:'পড়ার ইঞ্জিন',textonly:'শুধু PDF-এর লেখা (API ছাড়া)',columns:'কলাম',tikz:'চিত্রগুলো TikZ দিয়ে আঁকার চেষ্টা (যাচাই করা হয় না, বেশি কোটা খরচ)',dry:'শুধু হিসাব দেখাও (কিছু পড়বে না)',start:'আপলোড করে শুরু করুন',
 jobs:'কাজগুলো',none:'এখনো কোনো কাজ নেই।',uploading:'আপলোড হচ্ছে…',review:'যাচাই ও সংশোধন',zip:'সব ডাউনলোড (zip)',reviewed:'সংশোধিত JSON',again:'আবার চালান',real:'আসলে চালান',del:'মুছুন',confirmdel:'এই কাজ ও এর সব ফাইল মুছবেন?',
 go:'শুরু করুন',estimate:'হিসাব',pagesn:'পৃষ্ঠা',requests:'API অনুরোধ',confirm:'পৃষ্ঠা অনেক বেশি। শুরু করার আগে নিশ্চিত করুন:',paused:'ফ্রি দৈনিক সীমা শেষ। শেষ হওয়া পৃষ্ঠাগুলো সংরক্ষিত; প্রতি ঘণ্টায় নিজে থেকে আবার চেষ্টা করবে।',resumenow:'এখনই আবার চেষ্টা',
 q:'প্রশ্ন',sec:'বিভাগ',err:'ত্রুটি',warn:'সতর্কতা',log:'লগ',
 key_ok:'পড়ার ইঞ্জিন: ',key_ok2:' (API key পাওয়া গেছে)',key_no:'সার্ভারে GEMINI_API_KEY নেই। শুধু PDF-এর নিজস্ব লেখা পড়া যাবে; স্ক্যান করা ছবির PDF পড়া যাবে না।',
 st_queued:'অপেক্ষায়',st_running:'চলছে',st_done:'শেষ',st_failed:'ব্যর্থ',st_estimated:'হিসাব',st_awaiting_confirm:'নিশ্চিতকরণ বাকি',st_paused:'বিরতি'}},
 en:{{lang:'বাংলা',logout:'Log out',new:'New job',pdf:'PDF file',tag:'Your label (optional)',tagph:'e.g. physics-1st-board',pages:'Pages (blank = all)',subject:'Subject',autodetect:'detect automatically',
 engine:'Reading engine',textonly:'PDF text layer only (no API)',columns:'Columns',tikz:'Try to redraw figures as TikZ (unverified, uses more quota)',dry:'Estimate only (reads nothing)',start:'Upload and start',
 jobs:'Jobs',none:'No jobs yet.',uploading:'uploading…',review:'Review & correct',zip:'Download all (zip)',reviewed:'Corrected JSON',again:'Run again',real:'Run for real',del:'Delete',confirmdel:'Delete this job and its files?',
 go:'Start',estimate:'Estimate',pagesn:'pages',requests:'API requests',confirm:'Many pages. Confirm before starting:',paused:'Free daily limit reached. Finished pages are saved; it retries by itself every hour.',resumenow:'Retry now',
 q:'questions',sec:'sections',err:'errors',warn:'warnings',log:'log',
 key_ok:'Reading engine: ',key_ok2:' (API key found)',key_no:'No GEMINI_API_KEY on the server. Only the PDF\\'s own text layer can be read; scanned image PDFs cannot.',
 st_queued:'queued',st_running:'running',st_done:'done',st_failed:'failed',st_estimated:'estimate',st_awaiting_confirm:'needs confirmation',st_paused:'paused'}}}};
let lang=localStorage.getItem('banglaocr-lang')||'bn'; const t=k=>T[lang][k]??k;
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}}[c]));
const N=n=>lang==='bn'?String(n??'').replace(/\\d/g,d=>'০১২৩৪৫৬৭৮৯'[d]):String(n??'');
function labels(){{document.querySelectorAll('[data-t]').forEach(e=>e.textContent=t(e.dataset.t));document.querySelectorAll('[data-ph]').forEach(e=>e.placeholder=t(e.dataset.ph));
  document.getElementById('lang').textContent=t('lang');const a=document.getElementById('keyline').dataset.auto;
  document.getElementById('keyline').innerHTML=a?t('key_ok')+'<b>'+esc(a)+'</b>'+t('key_ok2'):'<span class=err>'+t('key_no')+'</span>';document.documentElement.lang=lang}}
document.getElementById('lang').onclick=()=>{{lang=lang==='bn'?'en':'bn';localStorage.setItem('banglaocr-lang',lang);labels();load()}};
document.getElementById('up').addEventListener('submit',()=>{{document.getElementById('go').disabled=true;document.getElementById('upmsg').textContent=t('uploading')}});
function bar(j){{if(!j.total)return '';const p=Math.round(100*j.done/j.total);return `<div class=bar><i style="width:${{p}}%"></i></div><span class=mut>${{esc(j.stage)}} ${{N(j.done)}}/${{N(j.total)}}</span>`}}
const post=(u)=>`<form method=post action="${{u}}" style="display:inline">`;
async function load(){{
  const r=await fetch('/api/jobs'); if(r.status===401){{location='/login';return}}
  const J=await r.json();
  document.getElementById('jobs').innerHTML=J.length?J.map(j=>{{
    const s=j.summary||{{}}, o=j.options||{{}}, e=s.estimate||{{}};
    let body='';
    if(j.state==='done'||j.state==='paused') body=`<div>${{s.subject?esc(s.subject)+' · ':''}}${{N(s.pages)}} ${{t('pagesn')}} · ${{N(s.questions)}} ${{t('q')}} · ${{N(s.sections)}} ${{t('sec')}} · <span class=err>${{N(s.errors)}} ${{t('err')}}</span> · <span class=warn>${{N(s.warnings)}} ${{t('warn')}}</span> · ${{esc(s.model||s.engine)}}</div>
      ${{j.state==='paused'?`<div class=warn>${{t('paused')}} ${{post('/jobs/'+j.id+'/rerun')}}<button class=link>${{t('resumenow')}}</button></form></div>`:''}}
      <div class=actions><a class=btn href="/jobs/${{j.id}}/review.html" target=_blank>${{t('review')}}</a><a href="/jobs/${{j.id}}/result.json" target=_blank>result.json</a><a href="/jobs/${{j.id}}/result.md" target=_blank>result.md</a><a href="/jobs/${{j.id}}/issues.csv">issues.csv</a>${{j.reviewed?`<a href="/jobs/${{j.id}}/result.reviewed.json" target=_blank>${{t('reviewed')}}</a>`:''}}<a href="/jobs/${{j.id}}/download.zip">${{t('zip')}}</a></div>`;
    else if(j.state==='estimated') body=`<div>${{t('estimate')}}: ${{N(e.pages)}} ${{t('pagesn')}} · ${{N(e.requests)}} ${{t('requests')}}</div>`;
    else if(j.state==='awaiting_confirm') body=`<div class=warn>${{t('confirm')}} <b>${{N(e.pages)}} ${{t('pagesn')}} = ${{N(e.requests)}} ${{t('requests')}}</b></div><div class=actions>${{post('/jobs/'+j.id+'/confirm')}}<button>${{t('go')}}</button></form></div>`;
    else if(j.state==='failed') body=`<div class=err>${{esc(j.error)}}</div>`;
    else body=bar(j)+(j.log&&j.log.length?`<div class="mut small">${{esc(j.log[j.log.length-1])}}</div>`:'');
    const again=['done','failed','estimated'].includes(j.state)?`${{post('/jobs/'+j.id+'/rerun')}}<button class=link>${{j.state==='estimated'?t('real'):t('again')}}</button></form>`:'';
    const del=j.state!=='running'?`<form method=post action="/jobs/${{j.id}}/delete" onsubmit="return confirm(t('confirmdel'))" style="display:inline"><button class="link err">${{t('del')}}</button></form>`:'';
    return `<div class=card><div class=row><b>${{esc(j.tag||j.id)}}</b><span class="pill ${{j.state}}">${{t('st_'+j.state)}}</span><span class=mut>${{esc(j.created)}} · ${{t('pagesn')}} ${{esc(o.pages||'all')}} · ${{esc(o.engine)}}</span><span class=sp></span>${{again}}${{del}}</div>${{body}}
      ${{j.log&&j.log.length?`<details><summary class=mut>${{t('log')}}</summary><pre>${{esc(j.log.join('\\n'))}}</pre></details>`:''}}</div>`}}).join(''):t('none');
  if(J.some(j=>j.state==='queued'||j.state==='running')) setTimeout(load,2000);
}}
labels(); load();
</script>""")


@app.get("/api/jobs")
def api_jobs():
    out = []
    for s in _all_jobs():
        s = {k: v for k, v in s.items() if k != "trace"}
        s["reviewed"] = (JOBS / s["id"] / "result.reviewed.json").exists()
        out.append(s)
    return out


@app.post("/jobs")
async def create_job(file: UploadFile = File(...), tag: str = Form(""), pages: str = Form(""), engine: str = Form("auto"),
                     columns: str = Form("auto"), subject: str = Form("auto"), tikz: str = Form(""), dry_run: str = Form("")):
    if engine not in ENGINES: engine = "auto"
    if columns not in ("auto", "1", "2", "3"): columns = "auto"
    if subject != "auto" and subject not in SY.load(): subject = "auto"
    pages = "".join(c for c in pages if c.isdigit() or c in ",-")
    UPLOADS.mkdir(parents=True, exist_ok=True)
    tmp = UPLOADS / f"incoming-{os.getpid()}-{time.time_ns()}.part"
    h, size = hashlib.sha256(), 0
    with open(tmp, "wb") as f:
        while chunk := await file.read(1 << 20):
            size += len(chunk)
            if size > MAX_UPLOAD:
                f.close(); tmp.unlink(missing_ok=True)
                return HTMLResponse(_page("Too large", f"<p class=card>ফাইলটি {MAX_UPLOAD >> 20} MB-এর বেশি। File is larger than {MAX_UPLOAD >> 20} MB. <a href=/>Back</a></p>"), 413)
            h.update(chunk); f.write(chunk)
    with open(tmp, "rb") as f:
        if f.read(5) != b"%PDF-":
            tmp.unlink(missing_ok=True)
            return HTMLResponse(_page("Not a PDF", "<p class=card>এটি PDF ফাইল নয়। That file is not a PDF. <a href=/>Back</a></p>"), 400)
    # the job id is a timestamp + content hash; the uploaded file name is never stored or shown
    jid = f"job-{datetime.datetime.now():%Y%m%d-%H%M%S}-{h.hexdigest()[:6]}"
    while (JOBS / jid).exists(): jid += "x"
    os.replace(tmp, UPLOADS / f"{jid}.pdf")
    _update(jid, created=_now(), state="queued", tag=tag.strip()[:60],
            options={"engine": engine, "pages": pages, "columns": columns, "subject": subject, "tikz": bool(tikz), "dry_run": bool(dry_run)})
    _q.put(jid)
    return RedirectResponse("/", 303)


@app.post("/jobs/{jid}/confirm")
def confirm(jid: str):
    st = _read(jid) if _safe_id(jid) else None
    if st and st.get("state") in ("awaiting_confirm", "estimated"):
        o = st["options"]; o["confirmed"] = True; o["dry_run"] = False
        _update(jid, state="queued", options=o); _q.put(jid)
    return RedirectResponse("/", 303)


@app.post("/jobs/{jid}/rerun")
def rerun(jid: str):
    st = _read(jid) if _safe_id(jid) else None
    if st and st.get("state") in ("done", "failed", "estimated", "paused") and (UPLOADS / f"{jid}.pdf").exists():
        o = st["options"]; o["dry_run"] = False; o["confirmed"] = True
        _update(jid, state="queued", options=o, error=None, log=[], done=0, total=0); _q.put(jid)
    return RedirectResponse("/", 303)


@app.post("/jobs/{jid}/delete")
def delete(jid: str):
    st = _read(jid) if _safe_id(jid) else None
    if st and st.get("state") != "running":
        _update(jid, state="deleted")                         # the worker skips it if it is still queued
        shutil.rmtree(JOBS / jid, ignore_errors=True); (UPLOADS / f"{jid}.pdf").unlink(missing_ok=True)
    return RedirectResponse("/", 303)


@app.post("/jobs/{jid}/review-state")
async def save_review_state(jid: str, req: Request):
    """Autosave of the review page (edits + issue statuses), so work survives closing the browser."""
    if not _safe_id(jid): return JSONResponse({"error": "not found"}, 404)
    body = await req.body()
    if len(body) > 20 * 1024 * 1024: return JSONResponse({"error": "too large"}, 413)
    try: data = json.loads(body)
    except Exception: return JSONResponse({"error": "bad json"}, 400)
    p = JOBS / jid / "review-state.json"; tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8"); os.replace(tmp, p)
    return {"ok": True}


@app.post("/jobs/{jid}/reviewed")
async def save_reviewed(jid: str, req: Request):
    """The corrected result, written next to the original as result.reviewed.json (the original is never changed)."""
    if not _safe_id(jid): return JSONResponse({"error": "not found"}, 404)
    body = await req.body()
    if len(body) > 100 * 1024 * 1024: return JSONResponse({"error": "too large"}, 413)
    try: data = json.loads(body)
    except Exception: return JSONResponse({"error": "bad json"}, 400)
    if data.get("job", {}).get("id") != jid: return JSONResponse({"error": "job id mismatch"}, 400)
    p = JOBS / jid / "result.reviewed.json"; tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8"); os.replace(tmp, p)
    return {"ok": True}


@app.get("/jobs/{jid}/download.zip")
def download(jid: str):
    if not _safe_id(jid): return JSONResponse({"error": "not found"}, 404)
    root = JOBS / jid
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in root.rglob("*"):
            rel = p.relative_to(root).as_posix()
            if p.is_file() and rel not in ("status.json",) and not rel.endswith(".tmp"):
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
    return FileResponse(p, headers={"Cache-Control": "no-store"} if p.suffix == ".json" else None)


# ---------------------------------------------------------------- shell
CSS = """:root{--bg:#fbfaf7;--fg:#1d1b18;--mut:#6b665e;--card:#fff;--bd:#e3ded4;--acc:#1f5f4a;--err:#b23a2b;--warn:#9a6a0b}
@media (prefers-color-scheme:dark){:root{--bg:#161514;--fg:#ece8e1;--mut:#a39d93;--card:#1f1e1c;--bd:#34312d;--acc:#7fc4a8;--err:#ff8a78;--warn:#e9b65a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.6 "Noto Sans Bengali","Hind Siliguri",system-ui,sans-serif}
main{max-width:920px;margin:0 auto;padding:24px 20px 60px}header{display:flex;justify-content:space-between;align-items:center}
h1{font-size:22px;margin:0 0 12px}h2{font-size:17px;margin:28px 0 10px}
.card{background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:16px;margin-bottom:12px}.narrow{max-width:380px;margin:12vh auto}
label{display:block;margin:10px 0;font-weight:500}label.check{font-weight:400;display:flex;gap:8px;align-items:center}
input,select{display:block;width:100%;margin-top:4px;padding:8px 10px;border:1px solid var(--bd);border-radius:7px;background:var(--bg);color:var(--fg);font:inherit}
input[type=checkbox]{display:inline;width:auto;margin:0}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:0 14px}
button,.btn{padding:8px 16px;border:0;border-radius:7px;background:var(--acc);color:var(--bg);font:inherit;font-weight:600;cursor:pointer;text-decoration:none;display:inline-block}
button:disabled{opacity:.5}button.link{background:none;color:var(--mut);padding:0;font-weight:400;text-decoration:underline}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.sp{flex:1}
.actions{display:flex;gap:14px;align-items:center;flex-wrap:wrap;margin-top:10px}.actions a{color:var(--acc)}.actions a.btn{color:var(--bg)}
.mut{color:var(--mut)}.small{font-size:13px}.err{color:var(--err)}.warn{color:var(--warn)}
.pill{font-size:12px;padding:1px 9px;border-radius:10px;border:1px solid var(--bd)}.pill.done{border-color:var(--acc);color:var(--acc)}.pill.failed{border-color:var(--err);color:var(--err)}
.pill.paused,.pill.awaiting_confirm{border-color:var(--warn);color:var(--warn)}
.bar{height:6px;background:var(--bd);border-radius:3px;margin:10px 0 4px;overflow:hidden}.bar i{display:block;height:100%;background:var(--acc);transition:width .4s}
pre{white-space:pre-wrap;font-size:12px;max-height:300px;overflow:auto;background:var(--bg);padding:8px;border-radius:6px}"""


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

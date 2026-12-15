import argparse, os, shutil, sys


def doctor(a):
    ok = True
    def line(good, msg):
        nonlocal ok; ok &= good; print(("  OK   " if good else "  FAIL ") + msg)
    print("Environment")
    for mod in ("pymupdf", "cv2", "numpy", "pytesseract", "anthropic"):
        try: __import__(mod); line(True, f"python module {mod}")
        except Exception as e: line(mod in ("pytesseract", "anthropic"), f"python module {mod} missing ({e.__class__.__name__}) -> pip install -r requirements.txt")
    t = shutil.which("tesseract"); print(("  OK   " if t else "  --   ") + ("tesseract: " + t if t else "tesseract not installed (only needed for --engine tesseract)"))
    if t:
        try:
            import pytesseract; langs = pytesseract.get_languages(config=f"--tessdata-dir {os.environ['TESSDATA_PREFIX']}" if os.environ.get("TESSDATA_PREFIX") else "")
            print("  " + ("OK   " if "ben" in langs else "--   ") + ("Bangla (ben) language data present" if "ben" in langs else "Bangla data missing: install tesseract-data-ben / tesseract-langpack-ben"))
        except Exception as e: print("  --   could not list tesseract languages:", e)
    from . import engines as E
    print("API keys")
    for name in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        v = os.environ.get(name) or (os.environ.get("GOOGLE_API_KEY") if name == "GEMINI_API_KEY" else None)
        if not v: print(f"  --   {name} not set")
        elif not E.real_key(name) and not E.real_key("GOOGLE_API_KEY" if name == "GEMINI_API_KEY" else name):
            print(f"  --   {name} looks like a placeholder, ignored (remove it: Remove-Item Env:{name})")
        else: print(f"  OK   {name} set")
    eng = a.engine if a.engine != "auto" else E.pick_auto()
    if eng in ("claude", "gemini"):
        print(f"Live test of engine '{eng}' ...")
        try:
            e = E.make(eng, a.model); r = e.ping(); line(True, f"{eng} ({getattr(e, 'model', '')}) replied: {r!r}")
        except Exception as ex: line(False, f"{eng} call failed: {type(ex).__name__}: {str(ex)[:300]}")
    else: print("No API engine selected/available; offline modes only.")
    sys.exit(0 if ok else 1)


def main():
    ap = argparse.ArgumentParser(prog="banglaocr", description="Scanned Bangla question-bank PDF -> structured JSON/Markdown with an issues list.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="process a PDF")
    r.add_argument("pdf"); r.add_argument("--out", default="out"); r.add_argument("--tag", help="your own label (the file name is never used)")
    r.add_argument("--engine", default="auto", choices=["auto", "claude", "gemini", "tesseract", "text"])
    r.add_argument("--model"); r.add_argument("--pages", help="e.g. 1-5,8"); r.add_argument("--workers", type=int, default=4)
    r.add_argument("--columns", default="auto", help="auto | 1 | 2 | 3"); r.add_argument("--max-tile", type=int, default=1300)
    r.add_argument("--no-hint", action="store_true", help="do not give the PDF text layer to the vision model")
    r.add_argument("--dry-run", action="store_true", help="only split pages and print a size/cost estimate")
    d = sub.add_parser("doctor", help="check the setup and test the API key"); d.add_argument("--engine", default="auto"); d.add_argument("--model")
    w = sub.add_parser("web", help="start the password-protected web app (needs BANGLAOCR_PASSWORD)")
    w.add_argument("--host", default="127.0.0.1"); w.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8000)))
    a = ap.parse_args()
    if a.cmd == "doctor": doctor(a)
    if a.cmd == "web":
        from .web import serve; serve(a.host, a.port); return
    from .run import run
    run(a.pdf, a.out, a.engine, a.model, a.tag, a.pages, a.workers, a.columns, a.max_tile, not a.no_hint, a.dry_run)

"""OCR engines. All return {"items":[...], "notes": str} in the schema described in PROMPT."""
import base64, json, os, re, subprocess, tempfile, time
import cv2
from . import structure

SYSTEM = """You are a meticulous OCR transcriber for Bangladeshi HSC/SSC textbooks and question banks (Bangla + English + mathematics).
Transcribe EXACTLY what is printed. Never solve, translate, summarise, shorten or "fix" the source, and never invent text you cannot see.
Rules:
1. Bangla in Unicode. Keep the printed Bangla/English wording and punctuation.
2. Mathematics as LaTeX inside $...$ (matrices: \\begin{pmatrix}..\\end{pmatrix} or bmatrix as printed with brackets, determinants: vmatrix, vectors \\vec{A}, unit vectors \\hat{i}, fractions \\frac{a}{b}, degrees ^\\circ, units in \\text{}).
3. Ignore watermarks (e.g. "Educationalpdf.com"), publisher logos, stray finger/shadow marks and scan borders. Keep real page headers/footers as kind header/footer.
4. If the image holds several printed columns, finish the left column before the next. The image may begin or end in the middle of an item: mark such items "continuation".
5. Never guess silently. If any word, symbol, number or formula is not clearly readable, set uncertain=true, say why in uncertain_reason, and wrap the doubtful part as ⟦?best guess⟧ inside the text.
6. If a text-layer draft is supplied it is a noisy hint (math and option labels are often missing). The image is authoritative.
Return ONLY one JSON object, no prose, no code fence."""

SCHEMA = """Schema:
{"items":[{
 "kind":"mcq|creative|stimulus|explanation|answer_key|header|footer|heading|text|continuation",
 "number":"question number as ASCII digits, or ''",
 "text":"the complete item text in reading order (Markdown + LaTeX), options included",
 "stem":"question stem (mcq/creative parts) or ''",
 "options":{"ক":"","খ":"","গ":"","ঘ":""},
 "statements":["roman-numeral statements i., ii., iii. if any"],
 "parts":[{"label":"ক","marks":1,"text":""}],
 "answers":{"1":"খ"},
 "figure":null or {"description":"what is drawn","bbox":[x0,y0,x1,y1]},
 "bbox":[x0,y0,x1,y1],
 "uncertain":false,"uncertain_reason":""}],
 "notes":"anything odd about the image"}
bbox values are integers 0-1000 relative to THIS image (x0,y0 top-left). "options" only for mcq. "parts" only for creative (marks = the printed number at the right edge). "answers" only for answer_key (the উত্তরমালা table: question number -> option letter). One item per question / per explanation block / per table."""


class FatalEngineError(Exception):
    """The engine cannot work at all (bad/missing API key, no access, unknown model). Retrying other regions is pointless."""


def _png(img, max_side=2000):
    h, w = img.shape[:2]
    s = min(1.0, max_side / max(h, w))
    if s < 1: img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".png", img)
    return buf.tobytes()


def parse_json(txt):
    t = txt.strip()
    t = re.sub(r"^```(?:json)?|```$", "", t, flags=re.M).strip()
    a, b = t.find("{"), t.rfind("}")
    if a < 0 or b < 0: raise ValueError("no JSON object in reply")
    return json.loads(t[a:b + 1])


def user_prompt(hint, kind):
    p = f"Region type: {kind}.\n" + SCHEMA
    if hint: p += "\n\nText-layer draft (noisy hint, may be incomplete):\n<<<\n" + hint[:6000] + "\n>>>"
    return p


class Claude:
    name = "claude"
    def __init__(self, model=None, api_key=None):
        import anthropic
        self.model = model or os.environ.get("BANGLAOCR_CLAUDE_MODEL", "claude-sonnet-5-5")
        self.client = anthropic.Anthropic(api_key=api_key or os.environ.get("ANTHROPIC_API_KEY"), max_retries=6, timeout=180)
    def read(self, img, hint="", kind="body"):
        msg = [{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(_png(img)).decode()}},
            {"type": "text", "text": user_prompt(hint, kind)}]}]
        last = None
        for attempt in range(2):
            r = self._create(model=self.model, max_tokens=8000, system=SYSTEM, messages=msg)
            txt = "".join(b.text for b in r.content if b.type == "text")
            try: return parse_json(txt)
            except Exception as e:
                last = e
                msg = msg + [{"role": "assistant", "content": txt}, {"role": "user", "content": "That was not valid JSON. Reply again with ONLY the JSON object."}]
        raise ValueError(f"model returned invalid JSON twice: {last}")
    def _create(self, **kw):
        import anthropic
        try: return self.client.messages.create(**kw)
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError, anthropic.NotFoundError) as e:
            raise FatalEngineError(f"Claude rejected the request ({type(e).__name__}): {e}. Check ANTHROPIC_API_KEY and --model.") from e
    def ping(self):
        r = self._create(model=self.model, max_tokens=20, messages=[{"role": "user", "content": "Reply with the single word OK"}])
        return "".join(b.text for b in r.content if b.type == "text").strip()


class Gemini:
    """Google Gemini via REST (set GEMINI_API_KEY, pick a vision model with --model or BANGLAOCR_GEMINI_MODEL)."""
    name = "gemini"
    def __init__(self, model=None, api_key=None):
        self.model = model or os.environ.get("BANGLAOCR_GEMINI_MODEL", "gemini-2.5-flash")
        self.key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    def _post(self, parts):
        import urllib.request, urllib.error
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        body = json.dumps({"systemInstruction": {"parts": [{"text": SYSTEM}]}, "contents": [{"role": "user", "parts": parts}],
                           "generationConfig": {"temperature": 0, "responseMimeType": "application/json", "maxOutputTokens": 16000}}).encode()
        for attempt in range(5):
            try:
                req = urllib.request.Request(url, body, {"Content-Type": "application/json", "x-goog-api-key": self.key})
                with urllib.request.urlopen(req, timeout=180) as r:
                    d = json.load(r)
                return "".join(p.get("text", "") for p in d["candidates"][0]["content"]["parts"])
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "replace")[:400]
                if e.code in (400, 401, 403, 404):
                    raise FatalEngineError(f"Gemini rejected the request (HTTP {e.code}): {detail}. Check GEMINI_API_KEY and --model.") from e
                if attempt == 4: raise RuntimeError(f"Gemini HTTP {e.code}: {detail}") from e
                time.sleep(2 ** attempt)
            except Exception as e:
                if attempt == 4: raise
                time.sleep(2 ** attempt)
    def read(self, img, hint="", kind="body"):
        txt = self._post([{"inline_data": {"mime_type": "image/png", "data": base64.b64encode(_png(img)).decode()}}, {"text": user_prompt(hint, kind)}])
        return parse_json(txt)
    def ping(self): return self._post([{"text": "Reply with the single word OK"}]).strip()


class Tesseract:
    """Offline fallback. Bangla+English text only: no math, so everything is flagged uncertain."""
    name = "tesseract"
    def __init__(self, tessdata=None):
        self.tessdata = tessdata or os.environ.get("TESSDATA_PREFIX")
    def read(self, img, hint="", kind="body"):
        import pytesseract
        cfg = "--oem 1 --psm 6" + (f" --tessdata-dir {self.tessdata}" if self.tessdata else "")
        g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        d = pytesseract.image_to_data(g, lang="ben+eng", config=cfg, output_type=pytesseract.Output.DICT)
        confs = [float(c) for c, t in zip(d["conf"], d["text"]) if t.strip() and float(c) >= 0]
        text = pytesseract.image_to_string(g, lang="ben+eng", config=cfg)
        res = structure.parse_text(text, source="tesseract")
        mean = sum(confs) / len(confs) if confs else 0
        for it in res["items"]:
            it["uncertain"] = True
            it["uncertain_reason"] = f"offline Tesseract OCR (mean word confidence {mean:.0f}%); math and symbols are not supported"
        res["notes"] = f"tesseract mean confidence {mean:.0f}"
        return res

    def ping(self):
        import pytesseract; return pytesseract.get_languages(config=f"--tessdata-dir {self.tessdata}" if self.tessdata else "")


def make(name, model=None):
    if name == "claude": return Claude(model)
    if name == "gemini": return Gemini(model)
    if name == "tesseract": return Tesseract()
    raise ValueError(name)


def real_key(name):
    """The key in env var `name`, or '' if it is missing or an obvious placeholder such as 'sk-ant-...'."""
    v = (os.environ.get(name) or "").strip()
    return "" if not v or "..." in v or "<" in v or len(v) < 20 else v


def pick_auto():
    if real_key("ANTHROPIC_API_KEY"): return "claude"
    if real_key("GEMINI_API_KEY") or real_key("GOOGLE_API_KEY"): return "gemini"
    return None

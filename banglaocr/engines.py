"""OCR engines. All return {"items":[...], "notes": str} in the schema described in SCHEMA."""
import base64, json, os, re, time
import cv2
from . import structure

SYSTEM = """You are a meticulous OCR transcriber for Bangladeshi SSC/HSC question banks (Bangla + English + mathematics/physics).
Transcribe EXACTLY what is printed. Never solve, translate, summarise, shorten or "fix" the source, and never invent text you cannot see.
Rules:
1. Bangla in Unicode, with the printed wording, punctuation and Bangla digits as printed. Only "number" and "answers" keys use ASCII digits.
2. Mathematics as LaTeX inside $...$ (matrices \\begin{pmatrix}/bmatrix as printed, determinants vmatrix, vectors \\vec{A}, unit vectors \\hat{i}, fractions \\frac{a}{b}, roots \\sqrt{}, degrees ^\\circ, units in \\text{}).
3. Ignore watermarks, publisher logos, scan borders, finger marks, and the empty "Self test" answer-bubble grid. Read the উত্তরমালা (answer key) grid as kind answer_key.
4. Read columns left to right, finishing each column top to bottom. An item that begins before the top of the image or runs past its bottom is kind "continuation" (for the start) or is completed as far as visible.
5. Exam-paper headings such as "ঢাকা বোর্ড ২০২২", a school/college name such as "রংপুর জিলা স্কুল, রংপুর", or "মডেল টেস্ট ০৩" are kind section_heading with the exact heading in section_title.
   A source printed beside a single question, e.g. [ঢা. বো. '২২] or [নটর ডেম কলেজ], goes into that question's source_tag exactly as printed (and stays out of the stem).
6. Never guess silently. If any word, symbol, number or formula is not clearly readable, set uncertain=true, give the reason in uncertain_reason, and wrap the doubtful part as ⟦?best guess⟧ in the text.
7. A text-layer draft, if supplied, is a noisy hint (math and option letters are often broken). The image is authoritative.
Return ONLY one JSON object, no prose, no code fence."""

SCHEMA = """Schema:
{"items":[{
 "kind":"mcq|creative|explanation|answer_key|section_heading|header|footer|front_matter|text|continuation",
 "number":"question number in ASCII digits, or ''",
 "column": 1,
 "text":"the complete item text in reading order (Markdown + LaTeX), options included",
 "stem":"mcq: the question; creative: the উদ্দীপক/stimulus; else ''",
 "options":{"ক":"","খ":"","গ":"","ঘ":""},
 "statements":["i. ...","ii. ...","iii. ..."],
 "parts":[{"label":"ক","marks":1,"text":""}],
 "answer":"option letter if the answer is printed with the question, else ''",
 "answers":{"1":"খ"},
 "explanation_for":"for kind explanation (ব্যাখ্যা/সমাধান): the question number it explains",
 "source_tag":"source printed beside this question, or ''",
 "section_title":"for kind section_heading only",
 "syllabus":"the most specific syllabus id that fits (see list), or ''",
 "figure":null or {"description":"what is drawn","bbox":[x0,y0,x1,y1]__TIKZ__},
 "bbox":[x0,y0,x1,y1],
 "uncertain":false,"uncertain_reason":""}],
 "notes":"anything odd about the image"}
bbox values are integers 0-1000 relative to THIS image (x0,y0 top-left). "options" only for mcq; "statements" only when the mcq has i./ii./iii. statements.
"parts" only for creative (marks = the number printed at the right edge). "answers" only for answer_key (question number -> option letter).
"column" = which printed column the item starts in (1 = leftmost). One item per question / explanation block / answer table / heading.
front_matter = cover, contents (সূচিপত্র), preface, advertisement pages. "syllabus" only for mcq, creative and explanation."""

TIKZ_FIELD = ',"tikz":"a standalone \\\\begin{tikzpicture}...\\\\end{tikzpicture} that redraws the figure, or \'\' if it cannot be redrawn faithfully"'


class FatalEngineError(Exception):
    """The engine cannot work at all (bad/missing API key, no access, unknown model). Retrying other regions is pointless."""


class QuotaExhausted(Exception):
    """The daily free quota is used up. Stop now; finished regions are cached, so running again later resumes."""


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


def user_prompt(hint, kind, syllabus="", tikz=False):
    p = f"Region type: {kind}.\n" + SCHEMA.replace("__TIKZ__", TIKZ_FIELD if tikz else "")
    if syllabus: p += "\n\nSyllabus ids:\n" + syllabus
    if hint: p += "\n\nText-layer draft (noisy hint, may be incomplete):\n<<<\n" + hint[:8000] + "\n>>>"
    return p


def real_key(name):
    """The key in env var `name`, or '' if it is missing or an obvious placeholder such as 'sk-ant-...'."""
    v = (os.environ.get(name) or "").strip()
    return "" if not v or "..." in v or "<" in v or len(v) < 20 else v


class Claude:
    name = "claude"
    max_side = 2000
    def __init__(self, model=None, api_key=None):
        import anthropic
        self.model = model or os.environ.get("BANGLAOCR_CLAUDE_MODEL", "claude-sonnet-5-5")
        self.client = anthropic.Anthropic(api_key=api_key or os.environ.get("ANTHROPIC_API_KEY"), max_retries=6, timeout=300)
    def read(self, img, prompt):
        msg = [{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(_png(img, self.max_side)).decode()}},
            {"type": "text", "text": prompt}]}]
        last = None
        for attempt in range(2):
            r = self._create(model=self.model, max_tokens=16000, system=SYSTEM, messages=msg)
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


def _gemini_error(code, detail, key):
    """Short, human message for a Gemini HTTP error instead of a cut-off JSON dump."""
    try:
        e = json.loads(detail).get("error", {})
        msg, reasons = e.get("message", ""), [d.get("reason") for d in e.get("details", []) if d.get("reason")]
    except Exception:
        msg, reasons = detail[:200], []
    out = f"Gemini refused the request (HTTP {code}: {msg}{' / ' + ', '.join(reasons) if reasons else ''})."
    if code in (401, 403) or "API_KEY" in " ".join(reasons) or "API key" in msg:
        if key and not key.startswith("AIza"):
            out += (" Your key does not look like a Gemini API key from Google AI Studio (those start with 'AIza'). "
                    "Create one at https://aistudio.google.com/apikey and set GEMINI_API_KEY to it.")
        else:
            out += " Check GEMINI_API_KEY (create or re-copy it at https://aistudio.google.com/apikey); the Gemini API may also be unavailable for this account or region."
    elif code == 404:
        out += " The model name may be wrong: run 'ocr.py doctor --engine gemini' to see the models your key can use, then pass --model."
    return out


class Gemini:
    """Google Gemini via REST. model: an exact name, or 'auto' (newest Flash) / 'auto-pro' (newest Pro) picked from the key's model list."""
    name = "gemini"
    max_side = 3072
    BASE = "https://generativelanguage.googleapis.com/v1beta"
    def __init__(self, model=None, api_key=None):
        self.key = api_key or real_key("GEMINI_API_KEY") or real_key("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY", "")
        want = model or os.environ.get("BANGLAOCR_GEMINI_MODEL") or "auto"
        self.model = self.pick_model(want) if want.startswith("auto") else want.removeprefix("models/")
        self.max_out = 32768

    # ---- model choice
    def list_models(self):
        d = self._get(f"{self.BASE}/models?pageSize=200")
        return [m for m in d.get("models", []) if "generateContent" in m.get("supportedGenerationMethods", [])]

    def pick_model(self, want="auto"):
        family = "pro" if want == "auto-pro" else "flash"
        skip = ("lite", "image", "tts", "audio", "live", "embedding", "aqa", "learnlm", "gemma", "robotics", "computer", "native")
        best, best_key = None, None
        for m in self.list_models():
            n = m["name"].removeprefix("models/")
            if not n.startswith("gemini") or family not in n or any(s in n for s in skip): continue
            ver = tuple(int(x) for x in re.findall(r"\d+", n.split(family)[0])[:3]) or (0,)
            stable = 0 if re.search(r"preview|exp|latest", n) else 1
            k = (ver, stable, -len(n))
            if best_key is None or k > best_key: best, best_key = n, k
        if not best: raise FatalEngineError(f"no Gemini {family} model is available to this key; pass --model explicitly (see 'ocr.py doctor --engine gemini')")
        return best

    # ---- HTTP
    def _get(self, url):
        import urllib.request, urllib.error
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"x-goog-api-key": self.key}), timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")
            if e.code in (400, 401, 403, 404): raise FatalEngineError(_gemini_error(e.code, detail, self.key)) from e
            raise

    def _post(self, parts):
        import urllib.request, urllib.error
        url = f"{self.BASE}/models/{self.model}:generateContent"
        waited = 0
        for attempt in range(12):
            body = json.dumps({"systemInstruction": {"parts": [{"text": SYSTEM}]}, "contents": [{"role": "user", "parts": parts}],
                               "generationConfig": {"temperature": 0, "responseMimeType": "application/json", "maxOutputTokens": self.max_out}}).encode()
            try:
                req = urllib.request.Request(url, body, {"Content-Type": "application/json", "x-goog-api-key": self.key})
                with urllib.request.urlopen(req, timeout=300) as r:
                    d = json.load(r)
                cands = d.get("candidates") or []
                if not cands: raise RuntimeError(f"Gemini returned no answer (blocked?): {json.dumps(d.get('promptFeedback', {}))[:200]}")
                return "".join(p.get("text", "") for p in cands[0].get("content", {}).get("parts", []) if not p.get("thought"))
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "replace")
                if e.code == 400 and re.search(r"max_?output_?tokens", detail, re.I) and self.max_out > 8192:
                    self.max_out = 8192; continue
                if e.code == 429:
                    if re.search(r"PerDay|per day|daily", detail, re.I):
                        raise QuotaExhausted(f"Gemini daily quota for {self.model} is used up. Finished regions are cached: run the same job again after the quota resets.")
                    m = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', detail)
                    delay = float(m.group(1)) + 1 if m else min(60, 5 * 2 ** min(attempt, 4))
                    waited += delay
                    if waited > 900: raise RuntimeError(f"Gemini kept rate-limiting for 15 minutes: {detail[:200]}")
                    time.sleep(delay); continue
                if e.code in (400, 401, 403, 404):
                    raise FatalEngineError(_gemini_error(e.code, detail, self.key)) from e
                if attempt >= 5: raise RuntimeError(f"Gemini HTTP {e.code}: {detail[:300]}") from e
                time.sleep(2 ** attempt)
            except (FatalEngineError, QuotaExhausted): raise
            except Exception:
                if attempt >= 5: raise
                time.sleep(2 ** attempt)
        raise RuntimeError("Gemini: too many retries")

    def read(self, img, prompt):
        parts = [{"inline_data": {"mime_type": "image/png", "data": base64.b64encode(_png(img, self.max_side)).decode()}}, {"text": prompt}]
        txt = self._post(parts)
        try: return parse_json(txt)
        except Exception:
            txt = self._post(parts + [{"text": "Your previous reply was not valid or was cut off. Reply with ONLY the complete JSON object; keep text fields concise but complete."}])
            return parse_json(txt)

    def ping(self): return self._post([{"text": "Reply with the JSON object {\"ok\": true}"}]).strip()


class Tesseract:
    """Offline fallback. Bangla+English text only: no math, so every item is flagged."""
    name = "tesseract"
    max_side = 4000
    def __init__(self, tessdata=None):
        self.tessdata = tessdata or os.environ.get("TESSDATA_PREFIX")
    def read(self, img, prompt=""):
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
    if name == "gemini-pro": return Gemini(model or "auto-pro")
    if name == "tesseract": return Tesseract()
    raise ValueError(name)


def pick_auto():
    if real_key("ANTHROPIC_API_KEY"): return "claude"
    if real_key("GEMINI_API_KEY") or real_key("GOOGLE_API_KEY"): return "gemini"
    return None

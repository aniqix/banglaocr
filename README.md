# banglaocr

Scanned (or legacy-font) Bangla question-bank PDF -> `result.json` + `result.md` + `issues.csv` + `review.html`.
Anything it cannot read confidently is **kept as best-guess text, marked uncertain, and listed in the issues list with a cropped image of the exact spot.**
Output folders are named `job-<date>-<time>-<hash>`; the PDF's file name is never used (use `--tag` for your own label).

## Setup

Windows (PowerShell):
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:ANTHROPIC_API_KEY = "sk-ant-..."      # or: $env:GEMINI_API_KEY = "..."
python ocr.py doctor                       # checks setup AND makes one tiny live API call
```

Linux (CachyOS):
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-...        # or: export GEMINI_API_KEY=...
python ocr.py doctor
```
Offline fallback only: `sudo pacman -S tesseract tesseract-data-ben` (and `export TESSDATA_PREFIX=/usr/share/tessdata` if needed).

Without an API key only PDFs with a text layer (e.g. old Bijoy/SutonnyMJ PDFs) can be read, and every item is flagged.
Image-only scans need Claude or Gemini.

## Web app (password-protected, for one person)
```powershell
$env:BANGLAOCR_PASSWORD = "a-long-password-only-you-know"
python ocr.py web                          # http://127.0.0.1:8000
```
Upload a PDF, pick pages / engine, watch progress, then open the review page or download everything as a zip.
Jobs run one at a time in the background; if the server restarts, unfinished jobs resume (finished regions come from the cache).
"Run again" re-reads a job cheaply for the same reason. "Estimate only" splits the pages and reports the size without calling any API.
Data lives in `./data` (override with `BANGLAOCR_DATA`). The uploaded file name is never stored.

### Put it online
The repo has a `Dockerfile` that runs the web app on port 7860. Any Docker host works; the simplest free one is **Hugging Face Spaces**:
1. Create a new Space, choose **Docker** (blank), and set it to **Private** (then only your Hugging Face login can even reach it; the app password is a second lock).
2. Push this repo's files to the Space (or link the GitHub repo). The Space's `README.md` needs this header at the top:
   ```yaml
   ---
   title: banglaocr
   sdk: docker
   app_port: 7860
   ---
   ```
3. In the Space's **Settings → Variables and secrets**, add secrets `BANGLAOCR_PASSWORD` and `ANTHROPIC_API_KEY` (or `GEMINI_API_KEY`).

Free Spaces have no permanent disk: results disappear when the Space restarts or sleeps, so download the zip when a job finishes
(or attach persistent storage / use a small VPS with `docker run -p 80:7860 -v /srv/banglaocr:/data -e BANGLAOCR_PASSWORD=... -e ANTHROPIC_API_KEY=... <image>`).
Never commit the password or API key to the repo.

## Tests
```powershell
python tests/test_fake_vlm.py              # fake vision model, no API key needed
```

## CLI use
```bash
python ocr.py run book.pdf --dry-run                 # splits pages, prints size estimate, calls nothing
python ocr.py run book.pdf --pages 1-3 --tag math1   # try 3 pages first
python ocr.py run book.pdf --tag math1               # whole book (resumable: finished regions are cached in out/_cache)
```
Options: `--engine auto|claude|gemini|tesseract|text`, `--model`, `--workers 4`, `--columns auto|1|2|3`, `--no-hint`, `--out DIR`.
`auto` = Claude if ANTHROPIC_API_KEY is set, else Gemini if GEMINI_API_KEY is set, else the PDF's own text layer, else Tesseract.

## Pipeline
1. Render page (native resolution for scans) -> crop photo borders -> straighten (aligns to the printed column rule, else text lines).
2. Layout: header/footer bands (long rules), columns (printed rule or whitespace valley), tiles cut only at whitespace between questions (~1300 px high).
3. If the PDF has a legacy **Bijoy/SutonnyMJ** text layer it is converted to Unicode (font-aware) and passed to the vision model as a *hint*.
4. Each tile goes to the vision model (Bangla + LaTeX math, strict JSON schema). Bad JSON is retried once; API failures are recorded, never fatal.
5. Items are merged across tile/column breaks, then validated.
6. Writers: JSON (source of truth), Markdown, issues CSV, review.html.

## result.json
`job{...}`, `pages[...]`, `regions[...]`, `items[...]`, `issues[...]`.
An item: `id, page, column, kind (mcq|creative|explanation|answer_key|header|footer|heading|text), number, text, stem, options{ক..ঘ}, statements, parts[{label,marks,text}], answer, answers, figure{path,...}, uncertain, uncertain_reason, issue_ids, crop`.
Math is LaTeX inside `$...$`. Doubtful words/formulas are wrapped as `⟦?guess⟧`.

## Issue codes
error: `tile_failed`, `tile_empty`, `options_missing`, `stem_missing`, `answer_invalid`, `legacy_encoding_garbage`
warning: `uncertain`, `uncertain_span`, `latex_syntax`, `number_gap`, `answer_key_mismatch`, `parts_incomplete`, `hint_disagrees`, `legacy_glyph_unverified`
info: `tile_hard_cut`

## Known limits
* Scans like the messy math photos need a vision model; offline Tesseract on them is unusable (measured ~32% mean confidence) and is flagged wholesale.
* A page whose columns are not detected is read as one wide region; re-run it with `--pages N --columns 2`.
* Figures are cropped only when the model returns a usable bounding box.
* The Bijoy table was verified against the sample physics PDF; a few rare conjunct codes are guesses and get `legacy_glyph_unverified`.

# banglaocr

Bangla SSC/HSC question-bank PDF -> `result.json` + `result.md` + `issues.csv` + a review page where you fix what it could not read.
Works on both kinds of PDF: **scanned / photographed pages** (read by a vision model) and **native PDFs with a legacy Bijoy/SutonnyMJ text layer**
(converted to Unicode, and given to the vision model as a hint).

Every question gets its **source** (board + year, school/college name, or model test), its **chapter / topic / subtopic** from editable
syllabus files, its answer from the উত্তরমালা and its ব্যাখ্যা when printed. Anything doubtful is **kept as best-guess text, marked,
and listed as an issue with a crop of the exact spot**. Output folders are named `job-<date>-<time>-<hash>`; the PDF's file name is never used.
Field-by-field description: [docs/schema.md](docs/schema.md).

## Setup

Windows (PowerShell):
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:GEMINI_API_KEY = "..."                # free key from aistudio.google.com (or ANTHROPIC_API_KEY for Claude)
python ocr.py doctor                       # checks setup, lists your Gemini models, makes one tiny live call
```

Linux (CachyOS):
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export GEMINI_API_KEY=...                  # or ANTHROPIC_API_KEY
python ocr.py doctor
```
Offline fallback only: `sudo pacman -S tesseract tesseract-data-ben` (and `export TESSDATA_PREFIX=/usr/share/tessdata` if needed).

Without an API key only PDFs with a text layer (old Bijoy/SutonnyMJ PDFs) can be read: questions, options, sections and sources
come out well, but formulas are broken into pieces and answer grids/figures are not read. Image-only scans need Gemini (or Claude).

**Gemini free tier:** limits are counted in requests per day (check yours in AI Studio). With Gemini the tool sends **one request per page**,
picks the newest Flash model your key offers (`--engine gemini-pro` for Pro, `--model` for an exact name), waits when it is rate-limited,
and when the daily limit is used up it **stops cleanly**: run the same command again the next day and finished pages come from the cache.

## Web app (password-protected, for one person)
```powershell
$env:BANGLAOCR_PASSWORD = "a-long-password-only-you-know"
python ocr.py web                          # http://127.0.0.1:8000
```
The interface is in Bangla (English switch at the top). Upload a PDF, pick pages / subject / engine, watch progress, then open the review page
or download everything as a zip. Jobs over 20 pages show the number of API requests first and wait for "শুরু করুন".
A job paused by the daily free limit retries by itself every hour.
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
3. In the Space's **Settings → Variables and secrets**, add secrets `BANGLAOCR_PASSWORD` and `GEMINI_API_KEY` (or `ANTHROPIC_API_KEY`).

Free Spaces have no permanent disk: results disappear when the Space restarts or sleeps, so download the zip when a job finishes
(or attach persistent storage / use a small VPS with `docker run -p 80:7860 -v /srv/banglaocr:/data -e BANGLAOCR_PASSWORD=... -e ANTHROPIC_API_KEY=... <image>`).
Never commit the password or API key to the repo.

## Tests
```powershell
python tests/test_fake_vlm.py              # fake vision model, no API key needed
```

## CLI use
```bash
python ocr.py run book.pdf --dry-run                 # prepares pages, prints pages / API requests, calls nothing
python ocr.py run book.pdf --pages 5-7 --tag math1   # try 3 pages first
python ocr.py run book.pdf --tag math1               # whole book (asks before >20 pages; --yes to skip; resumable via out/_cache)
```
Options: `--engine auto|gemini|gemini-pro|claude|text|tesseract`, `--model`, `--subject auto|ssc_math|ssc_higher_math|hsc_physics_1|…`,
`--unit auto|page|tile`, `--columns auto|1|2|3`, `--tikz`, `--no-hint`, `--workers`, `--out DIR`, `--yes`.
`auto` engine = Claude key, else Gemini key, else the PDF's own text layer, else Tesseract.

## Reviewing (review.html)
Open `review.html` from the job folder (or "যাচাই ও সংশোধন" in the web app). The **queue** shows one problem at a time: the scan crop on
the left, the fields on the right (question, options ক–ঘ, answer, parts and marks, ব্যাখ্যা, source, chapter/topic/subtopic) with a live
math preview. `Ctrl+Enter` save & next · `Alt+R` looks fine · `Alt+→` skip · `Alt+←` previous. Regions where nothing was read get
"নতুন প্রশ্ন যোগ করুন" (add the missing question). Section headings that were not understood can be fixed in the queue too.
Progress is kept in the browser (and on the server in the web app). **সংশোধিত JSON ডাউনলোড** writes `result.reviewed.json`
(same shape as `result.json`, with your edits and each issue marked `fixed` / `resolved`); the original file is never changed.

## Syllabus (chapters, topics, subtopics)
`syllabus/*.txt`, one plain-text file per subject paper: SSC গণিত, SSC উচ্চতর গণিত, HSC পদার্থবিজ্ঞান ১ম ও ২য় পত্র, HSC উচ্চতর গণিত ১ম ও ২য় পত্র.
Chapters follow the NCTB books; **topics and subtopics are a draft, edit them freely** (format in [syllabus/README.md](syllabus/README.md)).
Add a new subject by adding a file. The subject of a book is detected from its running header (or pass `--subject`).

## Pipeline
1. Render each page (native resolution for scans) -> crop photo borders -> straighten. Native pages are left as they are.
2. Layout: header/footer bands, columns (printed rule or whitespace valley). With Gemini the whole page is one request; otherwise columns are cut into tiles.
3. Native PDFs: the Bijoy/SutonnyMJ text layer is converted to Unicode font by font (option circles, Symbol-font math, dingbats mapped) and
   passed to the model column by column as a hint; exam-paper headings found in it mark the sections.
4. The vision model returns strict JSON: questions, options, parts/marks, answer grid, ব্যাখ্যা, section headings, source tags, syllabus ids, figure boxes.
5. Assembly: continuations merged, sections + sources assigned, answer keys and explanations linked to their questions, syllabus ids resolved.
6. Validation -> issues. Writers: JSON (source of truth), Markdown, issues CSV, review page.

## Known limits
* Scans like the messy math photos need a vision model; offline Tesseract on them is unusable (measured ~32% mean confidence) and is flagged wholesale.
* Answers/explanations are linked only within the same section (exam paper). An answer key printed in a different part of the book is flagged, not guessed.
* Figures are cropped only when the model returns a usable bounding box. TikZ redraws (`--tikz`) are never verified.
* The Bijoy table was checked against the four demo books; rare conjunct codes that were not seen there are flagged `legacy_glyph_unverified`.

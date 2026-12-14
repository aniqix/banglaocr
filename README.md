# banglaocr

Scanned (or legacy-font) Bangla question-bank PDF -> `result.json` + `result.md` + `issues.csv` + `review.html`.
Anything it cannot read confidently is **kept as best-guess text, marked uncertain, and listed in the issues list with a cropped image of the exact spot.**
Output folders are named `job-<date>-<time>-<hash>`; the PDF's file name is never used (use `--tag` for your own label).

## Setup (CachyOS / Linux)
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-...        # or: export GEMINI_API_KEY=...
python ocr.py doctor                       # checks setup AND makes one tiny live API call
```
Offline fallback only: `sudo pacman -S tesseract tesseract-data-ben` (and `export TESSDATA_PREFIX=/usr/share/tessdata` if needed).

## Use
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

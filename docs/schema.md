# result.json — schema 1.0

`result.json` is the source of truth; `result.md`, `issues.csv` and `review.html` are generated from it.
`result.reviewed.json` (made by the review page) has the **same shape** plus your corrections.

**Stability promise:** within `schema_version` 1.x fields are only *added*, never renamed or removed.
A rename or removal would bump the version to 2.0. Programs should ignore fields they do not know.

## Top level
| field | type | meaning |
|---|---|---|
| `schema_version` | `"1.0"` | |
| `job` | object | run info (below) |
| `pages[]` | object | per processed page: `page`, `pixels`, `rotation_applied_deg`, `text_layer` (native text found), `columns` |
| `sections[]` | object | one per exam paper in the book (below) |
| `regions[]` | object | what was sent to the reader (a whole page, or a column tile): `id`, `page`, `crop` (image path), `error`, `n_items` |
| `items[]` | object | questions and other printed blocks, in reading order (below) |
| `issues[]` | object | everything that needs a human look (below) |
| `syllabus` | object | the subject's chapter/topic list used for tagging (copy of `syllabus/<subject>.txt`) |

## job
`id` (`job-<date>-<time>-<hash>`, never the PDF name), `tag` (your label), `created`, `tool`, `engine` (`gemini`, `gemini-pro`, `claude`, `text`, `tesseract`), `model`,
`pages` (count), `page_numbers[]`, `source_sha256_12`, `text_layer` (`bijoy` | `unicode` | `none`),
`status` (`complete` | `paused_quota` = daily free limit hit, run again to finish | `engine_failed`),
`subject` (`{id, name, level, name_en}` or null), `settings`, and after review `reviewed` (`{at, fixed, resolved, open}`).

## sections[]
| field | meaning |
|---|---|
| `id` | `s01`, `s02` … |
| `title` | heading exactly as printed, e.g. `ঢাকা বোর্ড ২০২২`, `রংপুর জিলা স্কুল, রংপুর` |
| `source` | parsed source (see **source**) |
| `pages` | `[first, last]` |
| `detected_by` | `reader` (vision model / text split) or `text-layer` |

## items[]
| field | when | meaning |
|---|---|---|
| `id` | always | `p005-c2-03` = page 5, column 2, 3rd item (`-x-` = added by a reviewer) |
| `kind` | always | `mcq`, `creative`, `explanation`, `answer_key`, `text`, `section_heading`, `header`, `footer`, `front_matter` |
| `page`, `column` | always | where it starts |
| `section` | in a paper | section id |
| `number` | questions | question number in ASCII digits (`"12"`); the text keeps the printed Bangla digits |
| `text` | always | full item text in reading order; math as LaTeX in `$…$`; doubtful parts as `⟦?guess⟧` |
| `stem` | mcq, creative | mcq: the question; creative: the উদ্দীপক (stimulus) |
| `statements[]` | mcq | `i.`, `ii.`, `iii.` statements |
| `options` | mcq | `{"ক": "...", "খ": "...", "গ": "...", "ঘ": "..."}` |
| `answer` | mcq | `ক`–`ঘ`, from the answer key (`answer_from` = key item id) or printed beside the question |
| `explanation` | mcq, creative | ব্যাখ্যা text attached from an explanation item (`explanation_ids[]`) |
| `parts[]` | creative | `{label: "ক", marks: 1, text}` … for ক খ গ ঘ |
| `answers` | answer_key | `{"1": "খ", "2": "ক"}` |
| `explains` | explanation | id of the question it was attached to |
| `source` | questions | where the question comes from (below). From a tag printed beside the question (`source_tag`) if any, else from its section |
| `source_tag` | optional | the printed tag, e.g. `[ঢা. বো. '২২]` |
| `syllabus` | questions | `{id, subject, subject_name, chapter: {no, name}, topic, subtopic}`; `id` like `hsc_physics_1/c4/t2/s1`; null if not tagged |
| `figure` | optional | `{description, bbox, path}` (cropped image); with `--tikz` also `tikz` and `tikz_verified: false` |
| `bbox` | optional | position in the region image, 0–1000 |
| `crop` | always | image of this item (or of its region) for checking |
| `uncertain`, `uncertain_reason` | always | the reader's own doubt |
| `issue_ids[]` | optional | issues about this item |
| `reviewed`, `added_by_reviewer` | after review | true when a person edited / added it |

### source
```json
{"type": "board", "board": "ঢাকা", "board_en": "Dhaka", "year": 2022, "label": "ঢাকা বোর্ড ২০২২"}
{"type": "school", "school": "রংপুর জিলা স্কুল, রংপুর", "location": "রংপুর", "year": null, "label": "..."}
{"type": "model_test", "name": "স্পেশাল মডেল টেস্ট ০৮", "label": "..."}
{"type": "unknown", "label": "..."}
```
`board` is one of ঢাকা, রাজশাহী, যশোর, কুমিল্লা, চট্টগ্রাম, সিলেট, বরিশাল, দিনাজপুর, ময়মনসিংহ, মাদ্রাসা, কারিগরি, সকল (all boards).

## issues[]
`id`, `code`, `severity` (`error` | `warning` | `info`), `message`, `item_id`, `page`, `column`, `section`, `crop`, `best_guess`,
`status` (`open` | `fixed` | `resolved` after review).

| code | severity | meaning |
|---|---|---|
| `tile_failed` | error | the reader crashed on a region |
| `tile_not_read` | error | skipped (daily quota / engine stopped): run again |
| `tile_empty` | error | print on the page but nothing read: add the questions by hand |
| `stem_missing`, `options_missing` | error | incomplete MCQ |
| `answer_invalid` | error | answer letter not ক–ঘ |
| `legacy_encoding_garbage` | error | Bijoy garbage left in text |
| `uncertain`, `uncertain_span` | warning | the reader was not sure |
| `latex_syntax` | warning | broken formula |
| `number_gap`, `number_repeat` | warning | question numbering broken within a section |
| `parts_incomplete`, `marks_unexpected` | warning | creative question parts/marks |
| `answer_key_mismatch`, `answer_key_incomplete`, `answer_conflict` | warning | key and questions disagree |
| `explanation_unmatched` | warning | ব্যাখ্যা without a matching question |
| `source_unrecognized`, `source_year_missing` | warning | section heading not understood |
| `syllabus_unknown` | warning | tag not in the syllabus files |
| `hint_disagrees` | warning | vision reading and the PDF text layer differ strongly |
| `legacy_glyph_unverified` | warning | converted with an unverified Bijoy code |
| `syllabus_missing`, `text_layer_only`, `tile_hard_cut` | info | hidden in the review queue by default |

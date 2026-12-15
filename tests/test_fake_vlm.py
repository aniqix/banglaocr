"""Exercise the vision-model path with a fake engine (no API key needed): parsing, merging, validation, outputs.

Run:  python tests/test_fake_vlm.py
"""
import json, os, sys, tempfile, shutil
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pymupdf
from banglaocr import run as R


class Fake:
    name = "claude"; model = "fake"
    n = 0
    def read(self, img, prompt=""):
        Fake.n += 1
        if Fake.n == 2: raise RuntimeError("simulated API outage")
        if Fake.n == 3: return {"items": []}
        items = [
          {"kind": "section_heading", "text": "ঢাকা বোর্ড ২০২২", "section_title": "ঢাকা বোর্ড ২০২২"},
          {"kind": "mcq", "number": "১", "syllabus": "hsc_higher_math_1/c1/t2", "text": "...", "stem": "ম্যাট্রিক্স $A=\\begin{pmatrix}1&2\\\\3&4\\end{pmatrix}$ হলে |A| = ?", "options": {"ক": "-2", "খ": "2", "গ": "10", "ঘ": "$\\frac{1}{2}$"}, "bbox": [50, 50, 950, 300]},
          {"kind": "mcq", "number": "৩", "text": "...", "stem": "অস্পষ্ট প্রশ্ন ⟦?এখানে⟧", "options": {"ক": "1", "খ": "2"}, "source_tag": "[রা. বো. '১৯]", "uncertain": True, "uncertain_reason": "smudged", "bbox": [50, 320, 950, 520]},
          {"kind": "mcq", "number": "4", "text": "...", "stem": "$x^{2$ বাঁকা", "options": {"ক": "a", "খ": "b", "গ": "c", "ঘ": "d"}},
          {"kind": "answer_key", "number": "", "text": "key", "answers": {"1": "খ", "3": "গ", "4": "ঙ", "9": "ক"}},
          {"kind": "explanation", "explanation_for": "1", "text": "ব্যাখ্যা: $|A| = 4-6 = -2$"},
          {"kind": "creative", "number": "২", "stem": "উদ্দীপক", "parts": [{"label": "ক", "marks": 1, "text": "a"}, {"label": "খ", "marks": 3, "text": "b"}]},
          {"kind": "continuation", "text": "বাকি অংশ"}]
        return {"items": items}


def make_pdf(path):
    """A tall page of dense 'text' blocks separated by gaps, so the layout makes several tiles that all contain ink."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    y = 40
    while y < 800:
        for k in range(6):
            page.insert_text((40, y + k * 11), "x" * 95, fontsize=9)
        y += 6 * 11 + 26
    doc.save(path)


def main():
    tmp = tempfile.mkdtemp(prefix="banglaocr-test-")
    try:
        pdf = os.path.join(tmp, "Secret_Book_Name.pdf")
        make_pdf(pdf)
        R.E.make = lambda name, model=None: Fake()
        seen = []
        doc = R.run(pdf, os.path.join(tmp, "out"), engine="claude", pages="1", workers=1, max_tile=300,
                    log=lambda *a: None, progress=lambda *a: seen.append(a[0]))
        codes = sorted({i["code"] for i in doc["issues"]})
        print("regions:", len(doc["regions"]), "issue codes:", codes)
        need = {"tile_failed", "tile_empty", "uncertain", "uncertain_span", "options_missing", "latex_syntax",
                "number_gap", "answer_invalid", "answer_key_mismatch"}
        assert need <= set(codes), need - set(codes)
        job_dir = os.path.join(tmp, "out", doc["job"]["id"])
        for f in ("result.json", "result.md", "issues.csv", "review.html"):
            assert os.path.exists(os.path.join(job_dir, f)), f
        assert "Secret_Book_Name" not in json.dumps(doc, ensure_ascii=False), "file name leaked into output"
        assert all("\\" not in (i.get("crop") or "") for i in doc["issues"]), "crop paths must use /"
        assert seen[-1] == "done" and "reading" in seen, seen
        assert {"parts_incomplete", "marks_unexpected"} <= set(codes), codes
        s0 = doc["sections"][0]
        assert s0["source"]["type"] == "board" and s0["source"]["board"] == "ঢাকা" and s0["source"]["year"] == 2022, s0
        q1 = next(i for i in doc["items"] if i["kind"] == "mcq" and i["number"] == "1")
        assert q1["answer"] == "খ" and "-2" in q1.get("explanation", ""), q1
        assert q1["syllabus"]["chapter"]["name"] == "ম্যাট্রিক্স ও নির্ণায়ক" and q1["source"]["board"] == "ঢাকা", q1
        q3 = next(i for i in doc["items"] if i["kind"] == "mcq" and i["number"] == "3")
        assert q3["source"]["board"] == "রাজশাহী" and q3["source"]["year"] == 2019, q3["source"]
        html = open(os.path.join(job_dir, "review.html"), encoding="utf-8").read()
        assert "__DATA__" not in html and "__SYLLABUS__" not in html
        print("OK")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()

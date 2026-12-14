"""Exercise the vision-model path (prompting-independent) with a fake engine: parsing, merging, validation, outputs."""
import json, os, sys, shutil
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from banglaocr import run as R, engines as E

class Fake:
    name = "claude"; model = "fake"
    n = 0
    def read(self, img, hint="", kind="body"):
        Fake.n += 1
        if Fake.n == 2: raise RuntimeError("simulated API outage")
        if Fake.n == 3: return {"items": []}
        items = [
          {"kind": "mcq", "number": "১", "text": "...", "stem": "ম্যাট্রিক্স $A=\\begin{pmatrix}1&2\\\\3&4\\end{pmatrix}$ হলে |A| = ?", "options": {"ক": "-2", "খ": "2", "গ": "10", "ঘ": "$\\frac{1}{2}$"}, "bbox": [50, 50, 950, 300]},
          {"kind": "mcq", "number": "৩", "text": "...", "stem": "অস্পষ্ট প্রশ্ন ⟦?এখানে⟧", "options": {"ক": "1", "খ": "2"}, "uncertain": True, "uncertain_reason": "smudged", "bbox": [50, 320, 950, 520]},
          {"kind": "mcq", "number": "4", "text": "...", "stem": "$x^{2$ বাঁকা", "options": {"ক": "a", "খ": "b", "গ": "c", "ঘ": "d"}},
          {"kind": "answer_key", "number": "", "text": "key", "answers": {"1": "খ", "3": "গ", "4": "ঙ", "9": "ক"}},
          {"kind": "continuation", "text": "বাকি অংশ"}]
        return {"items": items}

R.E.make = lambda name, model=None: Fake()
pdf = "/mnt/user-data/uploads/hm_split.pdf"
shutil.rmtree("/tmp/o3", ignore_errors=True)
doc = R.run(pdf, "/tmp/o3", engine="claude", pages="1", workers=1, log=lambda *a: None)
codes = sorted({i["code"] for i in doc["issues"]})
print(codes)
need = {"tile_failed", "tile_empty", "uncertain", "uncertain_span", "options_missing", "latex_syntax", "number_gap", "answer_invalid", "answer_key_mismatch"}
assert need <= set(codes), need - set(codes)
assert os.path.exists(os.path.join("/tmp/o3", doc["job"]["id"], "review.html"))
assert pdf.split("/")[-1].replace(".pdf", "") not in json.dumps(doc["job"]), "file name leaked into output"
print("OK", len(doc["items"]), "items")

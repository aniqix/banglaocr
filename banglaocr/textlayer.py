"""Read the PDF's own text layer (when there is one), font-aware, converting legacy Bijoy."""
import collections
import pymupdf as fitz
from .bijoy import convert, looks_legacy

BANGLA = range(0x0980, 0x09FF)
# Symbol-font private-use glyphs (U+F0xx) that appear for math/Greek in many Bangladeshi PDFs
# Adobe Symbol font encoding (also used via the U+F0xx private-use range) -> Unicode
_GREEK = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
                  "ΑΒΧΔΕΦΓΗΙϑΚΛΜΝΟΠΘΡΣΤΥςΩΞΨΖαβχδεφγηιϕκλμνοπθρστυϖωξψζ"))
PUA = {ord(k): v for k, v in _GREEK.items()}
PUA.update({0x22: "∀", 0x24: "∃", 0x27: "∋", 0x2a: "∗", 0x2b: "+", 0x2d: "−", 0x3d: "=", 0x40: "≅", 0x5c: "∴", 0x5e: "⊥", 0x7c: "|", 0x7e: "∼",
    0x28: "(", 0x29: ")", 0x5b: "[", 0x5d: "]", 0x7b: "{", 0x7d: "}", 0x2c: ",", 0x2e: ".", 0x2f: "/", 0x3a: ":", 0x3b: ";", 0x3c: "<", 0x3e: ">",
    0xa1: "ϒ", 0xa2: "′", 0xa3: "≤", 0xa4: "⁄", 0xa5: "∞", 0xa6: "ƒ", 0xab: "↔", 0xac: "←", 0xad: "↑", 0xae: "→", 0xaf: "↓",
    0xb0: "°", 0xb1: "±", 0xb2: "″", 0xb3: "≥", 0xb4: "×", 0xb5: "∝", 0xb6: "∂", 0xb7: "·", 0xb8: "÷", 0xb9: "≠", 0xba: "≡", 0xbb: "≈",
    0xbc: "…", 0xbd: "|", 0xbe: "—", 0xc0: "ℵ", 0xc4: "⊗", 0xc5: "⊕", 0xc6: "∅", 0xc7: "∩", 0xc8: "∪", 0xc9: "⊃", 0xca: "⊇", 0xcb: "⊄",
    0xcc: "⊂", 0xcd: "⊆", 0xce: "∈", 0xcf: "∉", 0xd0: "∠", 0xd1: "∇", 0xd5: "∏", 0xd6: "√", 0xd7: "⋅", 0xd8: "¬", 0xd9: "∧", 0xda: "∨",
    0xdb: "⇔", 0xdc: "⇐", 0xdd: "⇑", 0xde: "⇒", 0xdf: "⇓", 0xe0: "◊", 0xe1: "〈", 0xe5: "∑", 0xf1: "〉", 0xf2: "∫", 0xf3: "⌠", 0xf4: "⎮", 0xf5: "⌡"})
# pieces of tall brackets (matrices, cases) -> the plain bracket
PUA.update({c: "(" for c in (0xe6, 0xe7, 0xe8)} | {c: "[" for c in (0xe9, 0xea, 0xeb)} | {c: "{" for c in (0xec, 0xed, 0xee, 0xef)}
           | {c: ")" for c in (0xf6, 0xf7, 0xf8)} | {c: "]" for c in (0xf9, 0xfa, 0xfb)} | {c: "}" for c in (0xfc, 0xfd, 0xfe)})


def fix_pua(t, unknown=None):
    out = []
    for c in t:
        if 0xF000 <= ord(c) <= 0xF0FF:
            m = PUA.get(ord(c) - 0xF000)
            if m is None and unknown is not None: unknown.append(f"U+{ord(c):04X}")
            out.append(m or c)
        else: out.append(c)
    return "".join(out)


# fonts that are never Bijoy, whatever their byte codes look like
SULSYM = {"K": "(ক)", "L": "(খ)", "M": "(গ)", "N": "(ঘ)", "O": "(ঙ)"}     # circled option letters
SORTS = {"n": "■", "l": "●", "u": "◆", "o": "□", "q": "❑", "v": "❖", "Ø": "➢", "ü": "✓"}


def font_role(name):
    n = name.lower()
    if "sulsym" in n: return "sulsym"
    if "symbol" in n: return "symbol"
    if "sorts" in n or "wingding" in n or "dingbat" in n: return "sorts"
    if any(k in n for k in ("times", "arial", "math", "helvetica", "cambria", "calibri", "euclid", "mtextra")): return "other"
    return None


def map_font_text(t, role, unknown=None):
    if role == "sulsym": return "".join(SULSYM.get(c, c) for c in t)
    if role == "sorts": return "".join(SORTS.get(c, c) for c in t)
    if role == "symbol":
        out = []
        for c in t:
            o = ord(c) - 0xF000 if 0xF000 <= ord(c) <= 0xF0FF else ord(c)
            m = PUA.get(o) if (o > 0x7f or chr(o).isalpha() or 0xF000 <= ord(c)) else None
            out.append(m or c)
        return "".join(out)
    return t


def classify_fonts(doc, sample_pages=None):
    st = collections.defaultdict(lambda: [0, 0])
    pages = range(len(doc)) if sample_pages is None else sample_pages
    for i in pages:
        for b in doc[i].get_text("dict")["blocks"]:
            for l in b.get("lines", []):
                for s in l["spans"]:
                    t = s["text"].strip()
                    st[s["font"]][0] += len(t)
                    st[s["font"]][1] += sum(1 for c in t if looks_legacy(c))
    return {f: (font_role(f) or ("bijoy" if n and k / n >= 0.03 else "other")) for f, (n, k) in st.items()}


def doc_text_kind(doc, fonts=None):
    """'bijoy' | 'unicode' | 'none' for the document's text layer."""
    fonts = fonts or classify_fonts(doc, range(min(len(doc), 6)))
    if sum(1 for v in fonts.values() if v == "bijoy"):
        return "bijoy"
    n = sum(1 for i in range(min(len(doc), 4)) for c in doc[i].get_text() if ord(c) in BANGLA)
    return "unicode" if n > 80 else "none"


def lines(page, fonts):
    """-> list of {bbox:(x0,y0,x1,y1) in PDF points, text, unknown:[...]}  in reading order of the file."""
    out = []
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            parts, unk = [], []
            for s in l["spans"]:
                t = s["text"]
                role = fonts.get(s["font"]) or font_role(s["font"])
                if role is None:                      # font not seen while sampling: decide from this span
                    role = "bijoy" if looks_legacy(t.strip()) >= 0.03 else None
                if role == "bijoy":
                    t, bad = convert(t); unk += bad
                elif role in ("sulsym", "symbol", "sorts"):
                    t = map_font_text(t, role)
                parts.append(t)
            txt = fix_pua("".join(parts).strip(), unk)
            if txt:
                out.append({"bbox": tuple(l["bbox"]), "text": txt, "unknown": unk})
    return out


def region_text(lns, region):
    """text of lines whose centre lies in region (x0,y0,x1,y1) in PDF points, top-to-bottom."""
    x0, y0, x1, y1 = region
    sel = [l for l in lns if x0 <= (l["bbox"][0] + l["bbox"][2]) / 2 <= x1 and y0 <= (l["bbox"][1] + l["bbox"][3]) / 2 <= y1]
    sel.sort(key=lambda l: (round(l["bbox"][1] / 4), l["bbox"][0]))
    return "\n".join(l["text"] for l in sel), sorted({u for l in sel for u in l["unknown"]})

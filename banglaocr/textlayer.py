"""Read the PDF's own text layer (when there is one), font-aware, converting legacy Bijoy."""
import collections
import pymupdf as fitz
from .bijoy import convert, looks_legacy

BANGLA = range(0x0980, 0x09FF)
# Symbol-font private-use glyphs (U+F0xx) that appear for math/Greek in many Bangladeshi PDFs
PUA = {0x2d: "−", 0x2b: "+", 0x3d: "=", 0xb0: "°", 0xb1: "±", 0xb4: "×", 0xae: "→", 0xac: "←", 0xd7: "⋅", 0xb7: "·", 0xa5: "∞",
       0x61: "α", 0x62: "β", 0x67: "γ", 0x64: "δ", 0x65: "ε", 0x71: "θ", 0x6c: "λ", 0x6d: "μ", 0x70: "π", 0x72: "ρ", 0x73: "σ",
       0x74: "τ", 0x66: "φ", 0x77: "ω", 0x44: "Δ", 0x46: "Φ", 0x57: "Ω", 0x53: "Σ", 0x7b: "{", 0x7d: "}", 0x28: "(", 0x29: ")", 0x5b: "[", 0x5d: "]"}


def fix_pua(t, unknown=None):
    out = []
    for c in t:
        if 0xF000 <= ord(c) <= 0xF0FF:
            m = PUA.get(ord(c) - 0xF000)
            if m is None and unknown is not None: unknown.append(f"U+{ord(c):04X}")
            out.append(m or c)
        else: out.append(c)
    return "".join(out)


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
    return {f: ("bijoy" if n and k / n >= 0.03 else "other") for f, (n, k) in st.items()}


def doc_text_kind(doc, fonts=None):
    """'bijoy' | 'unicode' | 'none' for the document's text layer."""
    fonts = fonts or classify_fonts(doc, range(min(len(doc), 6)))
    if any(v == "bijoy" for v in fonts.values()):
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
                if fonts.get(s["font"]) == "bijoy":
                    t, bad = convert(t); unk += bad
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

"""Bijoy/SutonnyMJ (legacy ANSI) -> Unicode Bangla converter.

Many Bangladeshi PDFs carry a text layer in the legacy Bijoy encoding, which looks
like garbage ("†mU-N", "c`v_©weÁvb") when copied. This converts it. Any character
that is not in the table is reported (never silently dropped) so callers can flag it.
"""
import re

CONS = {
 'K':'ক','L':'খ','M':'গ','N':'ঘ','O':'ঙ','P':'চ','Q':'ছ','R':'জ','S':'ঝ','T':'ঞ',
 'U':'ট','V':'ঠ','W':'ড','X':'ঢ','Y':'ণ','Z':'ত','_':'থ','`':'দ','a':'ধ','b':'ন',
 'c':'প','d':'ফ','e':'ব','f':'ভ','g':'ম','h':'য','i':'র','j':'ল','k':'শ','l':'ষ',
 'm':'স','n':'হ','o':'ড়','p':'ঢ়','q':'য়','r':'ৎ','s':'ং','t':'ঃ','u':'ঁ','ú':'প','^':'ব',
}
VOW = {'A':'অ','B':'ই','C':'ঈ','D':'উ','E':'ঊ','F':'ঋ','G':'এ','H':'ঐ','I':'ও','J':'ঔ'}
KAR = {'v':'া','x':'ী','y':'ু','z':'ু','~':'ূ','…':'ৃ','‚':'ূ','„':'ৃ','Š':'ৗ','æ':'ু','ö':'ু'}
PRE = {'w':'ি','†':'ে','‡':'ে','ˆ':'ৈ','‰':'ৈ'}
# glyphs that start with a hasant: they attach to the preceding consonant
JOIN = {'¨':'্য','ª':'্র','Ö':'্র','«':'্র','œ':'্ন','¬':'্ব','²':'্ব','‹':'্ব','Ÿ':'্ভ','¡':'্ব'}
# ready-made conjunct / half-form glyphs
CONJ = {
 'ÿ':'ক্ষ','°':'ক্ক','±':'ক্ট','³':'ক্ত','´':'ক্ম','µ':'ক্র','¶':'ক্ষ','·':'ক্ষ',
 '¸':'ক্স','»':'ক্স','¼':'গ্ধ','½':'ঙ্ক','¾':'ঙ্খ','¿':'ঙ্গ','À':'ঙ্ঘ','Á':'চ্চ',
 'Â':'চ্ছ','Ã':'চ্ঞ','Ä':'জ্জ','Å':'জ্ঝ','Æ':'ট্ট','Ç':'ড্ড','È':'ণ্ট','É':'ণ্ঠ',
 'Ê':'ণ্ড','Ë':'ত্ত','Ì':'ত্থ','Í':'ত্ম','Î':'ত্র','Ï':'দ্দ','Ð':'ণ্ড','Ñ':'ঙ্গ',
 'Ò':'“','Ó':'”','Ô':'‘','Õ':'’','×':'দ্ধ','Ø':'দ্ব','Ù':'দ্ভ','Ú':'দ্ম','Û':'ন্ড',
 'Ü':'ন্ত','Ý':'ন্ত','Þ':'ন্দ','ß':'ন্ধ','à':'ন্ন','á':'ন্ম','â':'প্ট','ã':'প্ত',
 'ä':'প্প','å':'প্ল','ç':'ব্জ','è':'ব্দ','é':'ব্ধ','ê':'ব্ব','ë':'ভ্র','ì':'ম্ন',
 'í':'ম্প','î':'ম্ব','ï':'ম্ভ','ð':'ম্ম','ñ':'ল্ক','ò':'ল্গ','ó':'ল্ট','ô':'ষ্ঠ',
 'õ':'ল্প','÷':'ল্ল','ø':'শ্চ','ù':'শ্ছ','û':'হু','ü':'হ্ন','ý':'হ্ম','þ':'ষ্ক',
 'Á':'জ্ঞ','ó':'ষ্ট','¯':'স্','’':'থ','‘':'তু','¤':'ম্','•':'ম্ফ','–':'ঙ্ক','—':'ঙ্খ',
 '˜':'জ্ঞ','™':'ড্র','š':'ন্ত','›':'ন্','œ':'্ন','ž':'শ্ন','Œ':'ক্ষ',
 '£':'ল্ম','¥':'র','¦':'ব','§':'ম','®':'ষ্','¹':'ক্ষ','º':'ক্ষ','Ž':'ঞ্চ','“':'“','”':'”',
}
# Verified-by-eye overrides (kept last so they win)
CONJ.update({'Á':'জ্ঞ','Ë':'ত্ত','Î':'ত্র','Û':'ন্ড','ó':'ষ্ট','ÿ':'ক্ষ','³':'ক্ত','Ø':'দ্ব','û':'হু','Ð':'ণ্ড'})
for _k in "•–—˜™šžŒ¢£¥¦§¹ºŽ“·»": CONJ.pop(_k, None)
CONJ.update({'›':'ন্','ô':'ষ্ঠ','¸':'গু','¼':'ঙ্ক','½':'ঙ্খ','÷':'স্ট','ø':'শ্ল','”':'চ্','¡':'ন্'})
JOIN['¡'] = '্ব'; CONJ.pop('¡', None)
CONJ.update({'Í':'ত','š':'ন্','å':'ভ্র','¢':'ভ','ï':'শু','é':'ষ্ক','Œ':'ক্র','Ä':'ঞ্জ','í':'ল্প','§':'ম','±':'ক্ট','Ï':'দ্দ','È':'ণ্ট','×':'দ্ধ','Æ':'ট্ট','µ':'ক্র'})
CONS['‹'] = 'ক'; JOIN.pop('‹', None)
JOIN.update({'¦':'্ব','¥':'্ম'}); CONJ.pop('¥', None); CONJ.pop('¦', None)
# Fixes confirmed on the Newton demo PDFs (Mathematics/Physics, 2026-12): la-phala, ksa ligature, ru-kar
JOIN.update({'ø':'্ল', '¬':'্ল'}); CONJ.pop('ø', None)
CONJ['·'] = 'ক্স'
KAR['ƒ'] = 'ূ'
CONJ.update({'ß':'প্ত', '½':'ঙ্গ', '²':'ক্ষ্ম', 'ò':'ষ্ণ', 'Â':'ঞ্চ', 'ë':'ল্ট', 'Ü':'ন্ধ', 'ð':'শ্চ', 'ä':'ব্ধ', '°':'ক্ক'}); JOIN.pop('²', None)
# codes whose mapping was confirmed against the real pages; the rest are best-effort guesses
VERIFIED = set("ÿ³ÎËÁØÛûÐóô¯’‘¤›®¸¼÷ø¡…‚^æúŠ„~©¨ªÖœ”Íšå¢ïéŒÄí§±ÏÈ×Æµ¦¥‹·¬ƒß½²òÂëÜðä°ÒÓÔÕ") | set(CONS) | set(VOW) | set(KAR) | set(PRE)
PUNCT = {'|':'।','\\':'৳','`':'দ'}
DIGITS = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")
VSIGNS = set("ািীুূৃেৈোৌৗ")
REPH = '©'

LEGACY_RE = re.compile(r"[\u0080-\u00ff\u0152\u0153\u0160\u0161\u017d\u017e\u0178\u02c6\u02dc\u2018-\u201e\u2020-\u2022\u2026\u2030\u2039\u203a\u2122]")
KNOWN = set(CONS)|set(VOW)|set(KAR)|set(PRE)|set(JOIN)|set(CONJ)|{REPH}|set(PUNCT)


def looks_legacy(text: str) -> float:
    """Share of characters that are legacy-glyph codes (0..1)."""
    t = [c for c in text if not c.isspace()]
    return sum(1 for c in t if LEGACY_RE.match(c)) / len(t) if t else 0.0


def _unit(c):
    if c in CONS: return CONS[c]
    if c in CONJ: return CONJ[c]
    if c in VOW: return VOW[c]
    return None


def convert(s: str, digits: bool = True):
    """Return (unicode_text, sorted_list_of_unmapped_chars)."""
    out, unknown, i, n = [], set(), 0, len(s)

    def cluster(i):
        """read consonant cluster starting at i -> (text, next_i)."""
        buf = ""
        while i < n:
            c = s[i]
            u = _unit(c)
            if u is None: break
            buf += u; i += 1
            while i < n and s[i] in JOIN:           # ya/ra/na phala etc.
                buf += JOIN[s[i]]; i += 1
            if not buf.endswith('্'): break
        return buf, i

    while i < n:
        c = s[i]
        if c in CONJ and c not in VERIFIED: unknown.add(c)
        if c in JOIN and c not in VERIFIED: unknown.add(c)
        if c in PRE:
            pre = PRE[c]; i += 1
            # a second pre-kar (e.g. 'ে' typed twice for ো) is rare: ignore
            buf, j = cluster(i)
            if buf: out.append(buf + pre); i = j
            else: out.append(pre)
        elif c == REPH:
            txt = "".join(out); k = len(txt)
            while k > 0 and txt[k-1] in VSIGNS: k -= 1
            if k == 0:
                out.append('র্'); i += 1; continue
            k -= 1
            while k >= 2 and txt[k-1] == '্': k -= 2
            out = [txt[:k] + 'র্' + txt[k:]]; i += 1
        elif c in KAR: out.append(KAR[c]); i += 1
        elif c in JOIN: out.append(JOIN[c]); i += 1
        elif _unit(c) is not None:
            buf, i = cluster(i); out.append(buf)
        elif c in PUNCT: out.append(PUNCT[c]); i += 1
        elif c.isdigit() and digits: out.append(c.translate(DIGITS)); i += 1
        else:
            if LEGACY_RE.match(c): unknown.add(c)
            out.append(c); i += 1
    t = "".join(out)
    t = re.sub('ঁ([ািীুূৃেৈোৌ])', r'\1ঁ', t)
    t = t.replace('অা', 'আ').replace('েো', 'ো').replace('ৈা', 'ো').replace('ৈৗ', 'ৌ')   # some fonts use the ৈ glyph as a second ে
    t = re.sub('ে(া|ৗ)', lambda m: 'ো' if m.group(1) == 'া' else 'ৌ', t)
    return t, sorted(unknown)

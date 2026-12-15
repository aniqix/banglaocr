"""Render pages, clean up photos, split into bands / columns / tiles at whitespace."""
import cv2, numpy as np
import pymupdf as fitz


def render_page(page, target_long=3000):
    """Native image if the page is one big scan, else a render. Returns BGR ndarray."""
    imgs = page.get_images(full=True)
    pr = page.rect
    if len(imgs) >= 1:
        xref = imgs[0][0]
        w, h = imgs[0][2], imgs[0][3]
        if w >= 1000 and h >= 1000 and len(imgs) <= 2:
            try:
                pix = fitz.Pixmap(page.parent, xref)
                if pix.n - pix.alpha != 3:
                    pix = fitz.Pixmap(fitz.csRGB, pix)
                a = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, pix.n)[:, :, :3]
                return cv2.cvtColor(a, cv2.COLOR_RGB2BGR)
            except Exception:
                pass
    zoom = target_long / max(pr.width, pr.height)
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    a = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, 3)
    return cv2.cvtColor(a, cv2.COLOR_RGB2BGR)


def _ink(gray):
    bw = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 41, 15)
    return cv2.morphologyEx(bw, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))


def crop_page_border(img):
    """Remove dark photo borders / fingers around a scanned sheet (conservative)."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    h, w = g.shape
    _, m = cv2.threshold(cv2.GaussianBlur(g, (21, 21), 0), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((25, 25), np.uint8))
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts: return img, (0, 0, w, h)
    x, y, ww, hh = cv2.boundingRect(max(cnts, key=cv2.contourArea))
    if ww * hh < 0.6 * w * h: return img, (0, 0, w, h)
    pad = 6
    x0, y0, x1, y1 = max(0, x - pad), max(0, y - pad), min(w, x + ww + pad), min(h, y + hh + pad)
    return img[y0:y1, x0:x1], (x0, y0, x1, y1)


def deskew(img, max_angle=6.0):
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    bw = _ink(g)
    small = cv2.resize(bw, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
    best, best_s = 0.0, -1
    for a in np.arange(-max_angle, max_angle + 0.01, 0.25):
        M = cv2.getRotationMatrix2D((small.shape[1] / 2, small.shape[0] / 2), a, 1)
        r = cv2.warpAffine(small, M, (small.shape[1], small.shape[0]), flags=cv2.INTER_NEAREST)
        s = np.var(r.sum(axis=1, dtype=np.float64))
        if s > best_s: best, best_s = a, s
    if abs(best) < 0.15: return img, 0.0
    h, w = img.shape[:2]
    M = cv2.getRotationMatrix2D((w / 2, h / 2), best, 1)
    return cv2.warpAffine(img, M, (w, h), flags=cv2.INTER_CUBIC, borderValue=(255, 255, 255)), float(best)


def straighten(img):
    """Rotate so printed column rules are vertical; else fall back to text-line deskew."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    small = cv2.resize(_ink(g), None, fx=0.4, fy=0.4, interpolation=cv2.INTER_AREA)
    h, w = small.shape
    best, best_s = 0.0, 0.0
    for a in np.arange(-2.5, 2.51, 0.25):
        M = cv2.getRotationMatrix2D((w / 2, h / 2), a, 1)
        r = cv2.warpAffine(small, M, (w, h), flags=cv2.INTER_NEAREST)
        k = cv2.morphologyEx(r, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, int(h * 0.30))))
        c = k.sum(axis=0)[int(w * 0.15):int(w * 0.85)] / 255.0
        sc = float(c.max()) if len(c) else 0.0
        if sc > best_s: best, best_s = float(a), sc
    if best_s > 0.35 * h:
        if abs(best) < 0.1: return img, 0.0
        H, W = img.shape[:2]
        M = cv2.getRotationMatrix2D((W / 2, H / 2), best, 1)
        return cv2.warpAffine(img, M, (W, H), flags=cv2.INTER_CUBIC, borderValue=(255, 255, 255)), best
    return deskew(img)


def enhance(img):
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    g = cv2.createCLAHE(2.0, (8, 8)).apply(g)
    return cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)


def _runs(mask, min_len):
    """[(start,end)] of True runs at least min_len long."""
    out, s = [], None
    for i, v in enumerate(list(mask) + [False]):
        if v and s is None: s = i
        if not v and s is not None:
            if i - s >= min_len: out.append((s, i))
            s = None
    return out


def full_width_rules(img):
    """y positions of long horizontal rules (>= 75% width)."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    bw = _ink(g)
    h, w = bw.shape
    k = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (int(w * 0.35), 1)))
    rows = np.where(k.sum(axis=1) > 0.6 * w * 255 * 0.75)[0]
    ys, last = [], -99
    for y in rows:
        if y - last > 12: ys.append(int(y))
        last = y
    return ys


def vertical_rules(bw):
    h, w = bw.shape
    k = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, int(h * 0.30))))
    cols = k.sum(axis=0) / 255.0
    xs = [x for x in np.where(cols > 0.30 * h)[0] if 0.15 * w < x < 0.85 * w]
    out, last = [], -99
    for x in xs:
        if x - last > 10: out.append([x, x])
        else: out[-1][1] = x
        last = x
    return [(a + b) // 2 for a, b in out], k


def split_columns(img, band, n_cols="auto"):
    """-> [(x0,x1)] columns inside band (y0,y1): uses printed column rules, else whitespace valleys."""
    g = cv2.cvtColor(img[band[0]:band[1]], cv2.COLOR_BGR2GRAY)
    bw = _ink(g)
    h, w = bw.shape
    rules, lines = vertical_rules(bw)
    cuts = list(rules)
    if not cuts:
        body = cv2.subtract(bw, cv2.dilate(lines, np.ones((1, 5), np.uint8)))[int(h * 0.08):int(h * 0.94)]
        dens = cv2.GaussianBlur(body.sum(axis=0).astype(np.float32)[None], (0, 0), sigmaX=w * 0.004)[0]
        valley = dens < max(dens.max() * 0.04, float(np.median(dens)) * 0.17, 1)
        prev = 0
        for a, b in _runs(valley, max(5, int(w * 0.004))):
            c = (a + b) // 2
            if 0.12 * w < c < 0.88 * w and c - prev >= 0.18 * w: cuts.append(c); prev = c
    cuts = [c for i, c in enumerate(sorted(cuts)) if (c - (sorted(cuts)[i - 1] if i else 0)) >= 0.18 * w]
    if n_cols not in ("auto", None):
        n = int(n_cols)
        if n == 1: cuts = []
        elif len(cuts) != n - 1: cuts = [int(w * i / n) for i in range(1, n)]
    xs = [0] + cuts + [w]
    return [(xs[i], xs[i + 1]) for i in range(len(xs) - 1)]


def split_tiles(img, box, max_h=1300):
    """Cut a region at horizontal whitespace so tiles are <= max_h tall. -> [(y0,y1)] absolute."""
    x0, y0, x1, y1 = box
    g = cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    bw = _ink(g)
    prof = cv2.GaussianBlur(bw.sum(axis=1).astype(np.float32)[None], (0, 0), sigmaX=2)[0]
    H = y1 - y0
    if H <= max_h: return [(y0, y1)]
    thr = max(prof.max() * 0.02, 1)
    cuts, start = [], 0
    while H - start > max_h:
        lo, hi = start + int(max_h * 0.55), start + max_h
        seg = prof[lo:hi]
        blank = np.where(seg < thr)[0]
        if len(blank):
            runs = _runs(prof[lo:hi] < thr, 3)
            if runs:
                a, b = max(runs, key=lambda r: r[1] - r[0])   # widest gap = between questions
                cut = lo + (a + b) // 2
            else: cut = lo + int(blank[-1])
        else:
            cut = hi          # no clean gap: hard cut (flagged by caller)
        cuts.append((cut, bool(len(blank))))
        start = cut
    pts = [0] + [c for c, _ in cuts] + [H]
    if len(pts) > 2 and pts[-1] - pts[-2] < 0.25 * max_h:
        pts.pop(-2); cuts.pop()
    hard = [False] + [not ok for _, ok in cuts] + [False]
    return [(y0 + max(0, pts[i] - (70 if hard[i] else 0)), y0 + pts[i + 1]) for i in range(len(pts) - 1)]


def layout(img, n_cols="auto", bands=True, max_h=1300):
    """-> list of regions: dict(kind='header'|'body'|'footer', col, box=(x0,y0,x1,y1)), reading order."""
    h, w = img.shape[:2]
    top, bot = 0, h
    regions = []
    rules = full_width_rules(img) if bands else []
    head_end = next((y for y in rules if y < 0.22 * h and y > 0.04 * h), None)
    foot_start = next((y for y in reversed(rules) if y > 0.85 * h), None)
    if head_end: regions.append(dict(kind="header", col=0, box=(0, 0, w, head_end + 4))); top = head_end + 4
    if foot_start: bot = foot_start - 2
    for ci, (a, b) in enumerate(split_columns(img, (top, bot), n_cols)):
        regions.append(dict(kind="body", col=ci + 1, box=(a, top, b, bot)))
    if foot_start: regions.append(dict(kind="footer", col=0, box=(0, bot, w, h)))
    out, used = [], {}
    for r in regions:
        tiles = split_tiles(img, r["box"], max_h) if r["kind"] == "body" else [(r["box"][1], r["box"][3])]
        for ya, yb in tiles:
            ti = used.get(r["col"], 0); used[r["col"]] = ti + 1     # header and footer share col 0: number tiles per column so ids stay unique
            out.append(dict(kind=r["kind"], col=r["col"], tile=ti, box=(r["box"][0], ya, r["box"][2], yb)))
    return out

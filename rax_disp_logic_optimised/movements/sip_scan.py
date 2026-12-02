"""
Read a Signal Interlocking Plan (SIP / completion signalling plan) into a station model, with no AI:
image processing (OpenCV) and OCR (Tesseract) on the drawing, scanned or CAD.

What is read, and how:
1. The page is rendered at full resolution, deskewed on its longest rule and made black and white.
2. Chainage strip: the band of long rules above the layout, with a vertical tick per item.  The
   texts beside the ticks are written bottom to top; the strip is turned a quarter turn and read
   line by line.  Each value (``800.00``) and name (``S5``, ``PT.101``, ``DEAD END``, ``S12,14``)
   belongs to the tick on its right, so every item gets its chainage and its x on the drawing.
   Items left of the station building (0.00) are negative.
3. Running lines: the thick horizontal strokes below the strip (pieces at one level joined).
   Joints: short ticks across a line.  Track circuit names: read between each pair of joints.
4. Points: from the strip (number, chainage, x).  Pairs come from the CH (details of controls)
   table; the line of each end and the way a crossover leans come from the ink along the
   diagonal between the two points.
5. Signals: from the strip (name, chainage, x).  A signal's foot (the arrow) touches the line it
   stands on; the base of the symbol (the straight bar, or the flat side of a shunt quadrant) is at
   the rear, so the heads point the way it reads.  Calling-on signals named in the route arrows
   are put on the post of their main signal.
6. Route arrows ("SH7,Co5,S5a -> LINE No.1"), overlap tables ("OV1 35  S35 TO DE  140.00 m") and
   the CH table are read with OCR and parsed.  Overlap tracks and points are worked out on the
   layout from the signal to the end named in the table, and checked against the length.

Everything read is a draft: values that could not be read or do not agree are listed in the
model's notes, questions and could_not_read, for the engineer to correct in the model JSON.

Needs:  pip install "rax-logic[sip]"  (opencv-python-headless, pytesseract, pypdfium2) and the
Tesseract program (Ubuntu/Debian: sudo apt install tesseract-ocr).
"""

import itertools
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from . import model as M

DPI = 200
INK = 140                      # grey level below which a pixel is ink


def available() -> Tuple[bool, str]:
    try:
        import cv2  # noqa: F401
        import numpy  # noqa: F401
        import pypdfium2  # noqa: F401
        import pytesseract
    except ImportError as e:
        return False, f'missing Python package {e.name}: pip install "rax-logic[sip]"'
    try:
        pytesseract.get_tesseract_version()
    except Exception:
        return False, 'the Tesseract OCR program is not installed (Ubuntu/Debian: sudo apt install tesseract-ocr)'
    return True, ''


# ---------------------------------------------------------------- image
@dataclass
class Scan:
    gray: object                 # numpy uint8, deskewed
    ink: object                  # numpy uint8 0/1
    W: int
    H: int
    skew: float
    notes: List[str] = field(default_factory=list)


def load(path: str, page: int = 1, dpi: int = DPI) -> Scan:
    import cv2
    import numpy as np
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(path)
    if not 1 <= page <= len(pdf):
        raise ValueError(f'the PDF has {len(pdf)} page(s); page {page} asked for')
    pg = pdf[page - 1]
    w_pt, h_pt = pg.get_size()
    if max(w_pt, h_pt) * dpi / 72 > 32000:            # very long sheets: keep the image a sane size
        dpi = int(32000 * 72 / max(w_pt, h_pt))
    gray = np.array(pg.render(scale=dpi / 72).to_pil().convert('L'))
    H, W = gray.shape
    if H > W:                                          # the layout runs along the long side
        gray = cv2.rotate(gray, cv2.ROTATE_90_COUNTERCLOCKWISE)
        H, W = gray.shape
    ink = (gray < INK).astype(np.uint8)
    hl = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(200, W // 50), 1)))
    n, lab, st, _ = cv2.connectedComponentsWithStats(hl, 8)
    skew = 0.0
    if n > 1:
        i = max(range(1, n), key=lambda i: st[i, 2])
        ys, xs = np.nonzero(lab == i)
        if len(xs) > 100 and xs.max() - xs.min() > W / 4:
            skew = float(np.degrees(np.arctan(np.polyfit(xs, ys, 1)[0])))
    if abs(skew) > 0.01:
        Mrot = cv2.getRotationMatrix2D((W / 2, H / 2), skew, 1.0)
        gray = cv2.warpAffine(gray, Mrot, (W, H), flags=cv2.INTER_LINEAR, borderValue=255)
        ink = (gray < INK).astype(np.uint8)
    return Scan(gray, ink, W, H, skew)


def _hsegs(scan: Scan, y0: int, y1: int, minw: int):
    """Horizontal strokes in rows y0..y1: (y, x0, x1, thickness)."""
    import cv2
    import numpy as np
    band = scan.ink[y0:y1]
    hl = cv2.morphologyEx(band, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (minw, 1)))
    n, lab, st, _ = cv2.connectedComponentsWithStats(hl, 8)
    out = []
    for i in range(1, n):
        x, y, w, h = st[i, :4]
        if w < minw:
            continue
        cols = lab[y:y + h, x:x + w] == i
        out.append((y0 + y + h / 2.0, int(x), int(x + w), float(np.median(cols.sum(axis=0)))))
    return out


# ---------------------------------------------------------------- OCR helpers
def _ocr_lines(img, psm=6, wl=None, words=None):
    """OCR text lines of an image: [(text, x0, y0, x1, y1)]; each word's box is added to `words` if given."""
    import pytesseract
    cfg = f'--psm {psm}' + (f' -c tessedit_char_whitelist={wl}' if wl else '')
    d = pytesseract.image_to_data(img, config=cfg, output_type=pytesseract.Output.DICT)
    lines: Dict[tuple, Dict] = {}
    for i, t in enumerate(d['text']):
        t = t.strip()
        if not t:
            continue
        if words is not None:
            words.append((t, d['left'][i], d['top'][i], d['left'][i] + d['width'][i], d['top'][i] + d['height'][i]))
        k = (d['block_num'][i], d['par_num'][i], d['line_num'][i])
        L = lines.setdefault(k, {'t': [], 'x0': 1e9, 'y0': 1e9, 'x1': 0, 'y1': 0})
        L['t'].append(t)
        L['x0'] = min(L['x0'], d['left'][i])
        L['y0'] = min(L['y0'], d['top'][i])
        L['x1'] = max(L['x1'], d['left'][i] + d['width'][i])
        L['y1'] = max(L['y1'], d['top'][i] + d['height'][i])
    return [(' '.join(L['t']), L['x0'], L['y0'], L['x1'], L['y1']) for L in lines.values()]


def _ocr_text(img, psm=7, wl=None) -> str:
    import pytesseract
    cfg = f'--psm {psm}' + (f' -c tessedit_char_whitelist={wl}' if wl else '')
    return pytesseract.image_to_string(img, config=cfg).strip()


def _pad(img, k=12):
    import cv2
    return cv2.copyMakeBorder(img, k, k, k, k, cv2.BORDER_CONSTANT, value=255)


def fix_ocr(s: str) -> str:
    """Common OCR slips in signal / point names: $ for S, O for 0 inside numbers."""
    s = s.replace('$', 'S').replace('§', 'S').replace('—', '-').replace('–', '-')
    s = re.sub(r'(?<=\d)[Oo]|[Oo](?=\d)', '0', s)
    s = re.sub(r'(?<=\d)[lI|]|[lI|](?=\d{2})', '1', s)
    return s


# ---------------------------------------------------------------- chainage strip
@dataclass
class StripItem:
    x: float
    value: Optional[float]
    name: str
    grad: str = ''
    chainage: Optional[float] = None       # signed


def find_strip(scan: Scan) -> Optional[Dict]:
    """The rules of the chainage strip: three or more long rules close together."""
    rules = [s for s in _hsegs(scan, 0, int(scan.H * 0.45), max(300, scan.W // 20)) if s[2] - s[1] > 0.5 * scan.W and s[3] < 15]
    ys = sorted({round(r[0]) for r in rules})
    merged: List[float] = []
    for y in ys:
        if merged and y - merged[-1] < 12:
            continue
        merged.append(y)
    # the strip: the first group of three or more rules each within 220 px of the next
    groups: List[List[float]] = []
    for y in merged:
        if groups and y - groups[-1][-1] < 220:
            groups[-1].append(y)
        else:
            groups.append([y])
    group = next((g for g in groups if len(g) >= 3), None)
    if not group:
        return None
    pieces = [r for r in _hsegs(scan, int(group[0]) - 15, int(group[-1]) + 15, 200) if r[3] < 15]
    return {'rules': group, 'x0': min(r[1] for r in pieces), 'x1': max(r[2] for r in pieces)}


def read_strip(scan: Scan, strip: Dict, say=lambda s: None) -> List[StripItem]:
    import cv2
    import numpy as np
    import pytesseract
    rules = strip['rules']
    last = rules[-1]
    top = rules[1] if len(rules) >= 4 else rules[0]
    # how far the names go down: the ticks below the last rule
    sub = scan.ink[int(top):int(min(scan.H, last + 400))]
    vl = cv2.morphologyEx(sub, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, int((last - top) * 0.7))))
    n, lab, st, _ = cv2.connectedComponentsWithStats(vl, 8)
    bottoms = [int(top + st[i, 1] + st[i, 3]) for i in range(1, n) if st[i, 3] > (last - top) * 0.7]
    name_y1 = int(np.median(bottoms)) if bottoms else int(last + 200)
    bands = [(int(rules[k]) + 4, int(rules[k + 1]) - 3) for k in range(len(rules) - 1)]

    def read_band(y0, y1, wl=None):
        """Texts written bottom to top in rows y0..y1: [(x on the drawing, text)], one per tick."""
        words = []
        step = 3000
        for x0 in range(int(strip['x0']) - 20, int(strip['x1']) + 20, step - 150):
            x1 = min(scan.W, x0 + step)
            crop = scan.gray[y0:y1, max(0, x0):x1]
            if crop.size == 0:
                continue
            r = _pad(cv2.rotate(crop, cv2.ROTATE_90_CLOCKWISE), 10)
            cfg = '--psm 6' + (f' -c tessedit_char_whitelist={wl}' if wl else '')
            d = pytesseract.image_to_data(r, config=cfg, output_type=pytesseract.Output.DICT)
            for i, t in enumerate(d['text']):
                t = t.strip()
                if t:
                    words.append((max(0, x0) + d['top'][i] + d['height'][i] / 2.0 - 10, d['left'][i], t))
        words.sort()
        out = []                                   # words at one x (one line of text) joined in reading order
        for x, order, t in words:
            if out and abs(out[-1][0] - x) < 7:
                if any(abs(o - order) < 4 and tt == t for o, tt in out[-1][2]):
                    continue                       # read twice where chunks overlap
                out[-1][2].append((order, t))
                continue
            out.append([x, None, [(order, t)]])
        return [(x, ' '.join(t for _, t in sorted(parts))) for x, _, parts in out]

    say('Reading the chainage strip')
    texts_by_band = [read_band(y0, y1, '0123456789.:') for y0, y1 in bands]
    numre = re.compile(r'^\d{1,4}[.,]\d{1,2}\.?$|^\d{3,6}$')
    scores = [sum(1 for _, t in tb if numre.match(t.replace(' ', ''))) for tb in texts_by_band]
    nb = int(np.argmax(scores)) if scores else 0
    numbers = [(x, _value(t)) for x, t in texts_by_band[nb]] if texts_by_band else []
    grads = texts_by_band[nb + 1] if nb + 1 < len(texts_by_band) else []
    names = read_band(int(last) + 4, name_y1)
    # pair names and values written beside the same tick (their x agree within a few pixels)
    items: List[StripItem] = []
    used = set()
    for x, t in names:
        best = min(((abs(xv - x), k) for k, (xv, v) in enumerate(numbers) if k not in used), default=None)
        v = None
        if best and best[0] <= 12:
            used.add(best[1])
            v = numbers[best[1]][1]
        items.append(StripItem(x, v, t.strip()))
    for k, (xv, v) in enumerate(numbers):
        if k not in used and v is not None:
            items.append(StripItem(xv, v, ''))

    def narrow(y0, y1, x, ok, wl=None):
        for half in (10, 12, 15, 8):
            crop = scan.gray[y0:y1, max(0, int(x - half)):int(x + half)]
            if crop.size == 0:
                continue
            r = cv2.resize(_pad(cv2.rotate(crop, cv2.ROTATE_90_CLOCKWISE), 14), None, fx=1.6, fy=1.6, interpolation=cv2.INTER_CUBIC)
            t = _ocr_text(r, 7, wl)
            if ok(t):
                return t
        return ''
    nb0, nb1 = bands[nb]
    for it in items:                       # a second, narrow read where the strip is crowded
        if it.value is None and it.name and parse_strip_name(it.name)[0] != 'other':
            it.value = _value(narrow(nb0, nb1, it.x, lambda t: _value(t) is not None, '0123456789.'))
        if (not it.name or parse_strip_name(it.name)[0] == 'other') and it.value is not None:
            t = narrow(int(last) + 4, name_y1, it.x, lambda t: parse_strip_name(t)[0] != 'other')
            if t:
                it.name = t
    # keep what the strip's ticks carry: a value, or a name that is a gear
    items = [i for i in items if i.value is not None or parse_strip_name(i.name)[0] in ('signal', 'point', 'dead end')]
    for x, t in grads:
        g = re.search(r'1\s*:\s*\d+', t)
        if g:
            near = min(items, key=lambda i: abs(i.x - x), default=None)
            if near and abs(near.x - x) <= 12:
                near.grad = g.group(0).replace(' ', '')
    out = sorted(items, key=lambda i: i.x)
    bldg = next((i for i in out if re.search(r'BLDG|BUILDING', i.name, re.I)), None) or \
        next((i for i in out if i.value == 0.0), None)
    xb = bldg.x if bldg else None
    if xb is None:
        scan.notes.append('station building not found on the chainage strip; chainage taken as increasing left to right')
    for i in out:
        if i.value is not None:
            i.chainage = -i.value if (xb is not None and i.x < xb - 2) else i.value
        elif i.name:
            scan.notes.append(f'chainage strip: no value read for "{i.name}"')
    return out


def _value(t: str) -> Optional[float]:
    t = t.replace(' ', '').replace(',', '.').rstrip('.')
    m = re.match(r'^(\d{1,4})\.(\d{1,2})$', t)
    if m:
        return float(f'{m.group(1)}.{m.group(2)}')
    if re.match(r'^\d{3,6}$', t):                 # the dot was lost: values carry two decimals
        return float(t[:-2] + '.' + t[-2:])
    return None


# ---------------------------------------------------------------- names on the strip
SIG_TOKEN = re.compile(r'^(DSH|SH|S|CO|C|GS|GUD|GDD|UD|DD)[-.\s]*(\d*)$')


def parse_strip_name(name: str) -> Tuple[str, List[str]]:
    """'S12,14' -> ('signal', ['S12','S14']); 'PT.No.117' -> ('point', ['117']); 'DEAD END' -> ('dead end', [])."""
    n = fix_ocr(name.upper()).strip(' |-_—+')
    n = re.sub(r'^[^A-Z0-9(]+', '', n)
    if re.search(r'\bD\s*[/I|1L]\s*END|DEAD\s*END', n):
        return 'dead end', []
    m = re.search(r'P\s*T[.\s]*(?:NO[.\s]*)?(\d{2,3}[A-Z]?)', n)
    if m:
        return 'point', [m.group(1)]
    if re.search(r'\bFM\b|F\.M|L\.?\s*NO\.?\s*\d\s*&\s*\d', n):
        return 'fouling mark', [n]
    if re.search(r'BLDG|BUILDING', n):
        return 'station building', []
    if re.search(r'L\.?\s*C\.?\s*(?:NO\.?)?\s*\d+', n):
        return 'lc gate', [re.search(r'L\.?\s*C\.?\s*(?:NO\.?)?\s*(\d+)', n).group(1)]
    sigs = []
    prefix = ''
    for tok in re.split(r'[,.;/&]\s*|\s+(?=[A-Z])', n):
        tok = tok.strip()
        if not tok:
            continue
        m = SIG_TOKEN.match(tok)
        if m and (m.group(2) or m.group(1) in ('DD', 'UD', 'GUD', 'GDD')):
            prefix = m.group(1)
            sigs.append(norm_signal(prefix + m.group(2)))
        elif re.match(r'^\d{1,3}$', tok) and prefix:
            sigs.append(norm_signal(prefix + tok))
        else:
            sigs = []
            break
    if sigs:
        return 'signal', sigs
    return 'other', [n]


def norm_signal(s: str) -> str:
    s = fix_ocr(s.upper()).replace(' ', '').replace('-', '').replace('.', '')
    m = re.match(r'^(DSH|SH|S|CO|C|GS|GUD|GDD|UD|DD)0*(\d*)([AB]?)$', s)
    if not m:
        return s
    p, n = m.group(1), m.group(2)
    if p == 'C':
        p = 'CO'
    if p == 'DSH' and n:
        n = n.zfill(2)
    return p + n


def signal_kind(name: str) -> str:
    if name.startswith('DSH'):
        return 'dwarf shunt'
    if name.startswith('SH'):
        return 'shunt'
    if name.startswith('CO'):
        return 'calling-on'
    if name in ('DD', 'UD'):
        return 'distant'
    if name in ('GUD', 'GDD'):
        return 'gate distant'
    if name.startswith('GS'):
        return 'gate'
    return 'starter'          # refined later (home / starter / advanced starter)


# ---------------------------------------------------------------- layout
@dataclass
class RLine:
    idx: int
    y: float
    x0: float
    x1: float
    joints: List[float] = field(default_factory=list)


def find_lines(scan: Scan, y_from: int, y_to: int) -> List[RLine]:
    segs = [s for s in _hsegs(scan, y_from, y_to, max(150, scan.W // 120)) if s[3] >= 4.5]
    if not segs:
        return []
    thick = sorted(s[3] for s in segs)[len(segs) // 2]
    segs = [s for s in segs if s[3] >= 0.7 * thick]
    lines: List[RLine] = []
    for y, x0, x1, t in sorted(segs, key=lambda s: (s[0], s[1])):
        for ln in lines:
            if abs(ln.y - y) < 14:
                ln.x0, ln.x1 = min(ln.x0, x0), max(ln.x1, x1)
                break
        else:
            lines.append(RLine(0, y, x0, x1))
    lines = [ln for ln in lines if ln.x1 - ln.x0 > scan.W * 0.08]
    lines.sort(key=lambda ln: ln.y)
    for i, ln in enumerate(lines):
        ln.idx = i
    return lines


def find_joints(scan: Scan, lines: List[RLine]):
    import cv2
    import numpy as np
    vl = cv2.morphologyEx(scan.ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 22)))
    n, lab, st, _ = cv2.connectedComponentsWithStats(vl, 8)
    for i in range(1, n):
        x, y, w, h = st[i, :4]
        if w > 12 or h > 160:
            continue
        for ln in lines:
            up, down = ln.y - y, y + h - ln.y
            if min(up, down) >= 9 and max(up, down) <= 3 * min(up, down) and ln.x0 + 40 <= x <= ln.x1 - 40:
                xc = x + w / 2.0
                if not any(abs(xc - j) < 12 for j in ln.joints):
                    ln.joints.append(xc)
    for ln in lines:
        ln.joints.sort()
        _ = np  # keep the import local


TRACK_RE = re.compile(r'^(C|CO)?\d{1,3}[A-Z]{0,2}T$|^0\d[A-Z]{0,2}T$')


def _ink_along(scan: Scan, xa, ya, xb, yb, band=12) -> float:
    import numpy as np
    n = int(max(abs(xb - xa), abs(yb - ya)) / 3) + 1
    hits = 0
    total = 0
    for k in range(n):
        t = k / max(n - 1, 1)
        if t < 0.15 or t > 0.85:
            continue
        x, y = xa + (xb - xa) * t, ya + (yb - ya) * t
        total += 1
        win = scan.ink[max(0, int(y - band)):int(y + band), max(0, int(x - 3)):int(x + 3)]
        hits += 1 if win.size and np.any(win) else 0
    return hits / total if total else 0.0


def place_points(scan: Scan, lines: List[RLine], pts: List[StripItem], pairs: List[Tuple[str, str]]):
    """[(gear, [(point, line idx, x, chainage)], tws)] for crossovers in `pairs` and single points."""
    by = {}
    for it in pts:
        for p in parse_strip_name(it.name)[1]:
            by[p] = it
    out, used = [], set()
    for a, b in pairs:
        if a not in by or b not in by:
            continue
        ia, ib = by[a], by[b]
        best = None
        for la in lines:
            for lb in lines:
                if la.idx == lb.idx or abs(la.idx - lb.idx) > 2:
                    continue
                if not (la.x0 - 20 <= ia.x <= la.x1 + 20 and lb.x0 - 20 <= ib.x <= lb.x1 + 20):
                    continue
                s = _ink_along(scan, ia.x, la.y, ib.x, lb.y)
                if best is None or s > best[0]:
                    best = (s, la, lb)
        if best and best[0] > 0.6:
            _, la, lb = best
            out.append((f'{a}/{b}', [(a, la.idx, ia.x, ia.chainage), (b, lb.idx, ib.x, ib.chainage)], False))
            used |= {a, b}
        else:
            scan.notes.append(f'crossover {a}/{b}: its diagonal was not found on the drawing')
    return out, [p for p in by if p not in used]


def erase_lines(scan: Scan, lines: List[RLine]):
    """The ink without the running lines and without long vertical strokes (bridges, LC gates, dimension lines)."""
    import cv2
    ink = scan.ink.copy()
    for ln in lines:
        y = int(round(ln.y))
        ink[max(0, y - 6):y + 7, int(ln.x0):int(ln.x1) + 1] = 0
    gap = min((b.y - a.y for a, b in zip(lines, lines[1:])), default=100)
    tall = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, int(max(60, gap * 1.4)))))
    ink[cv2.dilate(tall, cv2.getStructuringElement(cv2.MORPH_RECT, (3, 1))) > 0] = 0
    return ink


def signal_symbols(scan: Scan, lines: List[RLine], ink, x: float, span: int = 170) -> List[Dict]:
    """Signal symbols near x: one piece of ink (heads, post, leader) that touches one running line.
    Returns [{'line', 'foot', 'reads', 'bbox'}], the post / flat side giving the rear."""
    import cv2
    import numpy as np
    ys = [ln.y for ln in lines]
    y0, y1 = int(max(0, min(ys) - 230)), int(min(scan.H, max(ys) + 230))
    x0, x1 = int(max(0, x - span - 300)), int(min(scan.W, x + span + 300))
    win = ink[y0:y1, x0:x1]
    n, lab, st, _ = cv2.connectedComponentsWithStats(win, 8)
    out = []
    for i in range(1, n):
        cx, cy, w, h, area = st[i]
        if not (30 <= w <= 520 and 22 <= h <= 260 and area > 120):
            continue
        comp = lab[cy:cy + h, cx:cx + w] == i
        # the leader: a thin vertical run of the piece ending at a running line
        touches = []
        for ln in lines:
            yl = int(round(ln.y)) - y0 - cy
            for side, rr0 in ((-1, yl - 7), (1, yl + 7)):
                r = next((r for r in (rr0, rr0 + side, rr0 + 2 * side, rr0 + 3 * side) if 0 <= r < h and comp[r].any()), None)
                if r is None:
                    continue
                cols = np.nonzero(comp[r])[0]
                if not len(cols) or not (ln.x0 <= x0 + cx + cols.mean() <= ln.x1):
                    continue
                c = int(np.median(cols))
                run, rr = 0, r
                while 0 <= rr < h and comp[rr, max(0, c - 3):c + 4].any() and comp[rr, max(0, c - 3):c + 4].sum() <= 6:
                    run += 1
                    rr += -side if side > 0 else 1
                    if side < 0:
                        rr = r - run
                    else:
                        rr = r + run
                touches.append((run, ln, x0 + cx + c, side))
        if not touches:
            continue
        run, ln, foot, side = max(touches, key=lambda t: t[0])
        if abs(foot - x) > span:
            continue
        reads = _reads(comp)
        if reads is None:                    # joined to something drawn next to it: try the part by the leader
            k = int(h * 0.55)
            part = comp[:k] if side > 0 else comp[h - k:]
            reads = _reads(part) if part.size else None
        if reads is None:
            continue
        out.append({'line': ln, 'foot': foot, 'reads': reads, 'bbox': (x0 + cx, y0 + cy, w, h), 'side': side,
                    'shape': 'quadrant' if w < 85 else 'heads'})
    out.sort(key=lambda s: (s['line'].idx, abs(s['foot'] - x)))
    return out


def _reads(comp) -> Optional[str]:
    """'left'/'right' from a signal symbol: the straight post (or the flat side of a shunt quadrant) is the rear.
    None when the piece has no single straight end (not a signal: axle counter, point machine, text)."""
    import numpy as np
    h, w = comp.shape
    runs = [np.diff(np.concatenate(([0], comp[r].astype(int), [0]))) for r in range(h)]
    # rows of the heads: more than one stroke, or a wide stroke (the leader alone is one thin stroke)
    band = [r for r in range(h) if (runs[r] == 1).sum() >= 2 or comp[r].sum() > 8]
    if len(band) < 12:
        return None
    rows = comp[band]
    cov = rows.mean(axis=0)
    cols = np.nonzero(rows.any(axis=0))[0]
    if len(cols) < 12:
        return None
    left, right = cols[0], cols[-1]
    bars = [c for c in range(w) if cov[c] >= 0.72]
    if not bars:
        return None
    dl, dr = bars[0] - left, right - bars[-1]
    near = max(4, int(0.12 * (right - left)))
    if dl <= near and dr <= near:
        return None                     # straight at both ends: a box, not a signal
    if dl <= near:
        return 'right'
    if dr <= near:
        return 'left'
    return None


# ---------------------------------------------------------------- tables and route arrows
def table_rows(scan: Scan, y_from: int) -> List[List[str]]:
    """Cells of every ruled table below y_from, read one by one: [[cell text, ...], ...]."""
    import cv2
    R = scan.ink[y_from:]
    hl = cv2.morphologyEx(R, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (120, 1)))
    vl = cv2.morphologyEx(R, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 35)))
    Hs, Vs = [], []
    for img, horiz in ((hl, True), (vl, False)):
        n, _, st, _ = cv2.connectedComponentsWithStats(img, 8)
        for i in range(1, n):
            x, y, w, h = st[i, :4]
            if horiz and w >= 120 and h <= 8:
                Hs.append((y_from + y + h / 2.0, x, x + w))
            if not horiz and h >= 35 and w <= 8:
                Vs.append((x + w / 2.0, y_from + y, y_from + y + h))
    Hs.sort()
    rows = []
    for i, (ya, xa0, xa1) in enumerate(Hs):
        nxt = [h for h in Hs[i + 1:] if 25 < h[0] - ya < 140 and min(xa1, h[2]) - max(xa0, h[1]) > 100]
        if nxt:
            yb, xb0, xb1 = min(nxt, key=lambda h: h[0])
            lo, hi = max(xa0, xb0), min(xa1, xb1)
        else:                                  # the last row: down to where the column rules end
            down = sorted(v[2] for v in Vs if v[1] <= ya + 6 and xa0 - 6 <= v[0] <= xa1 + 6 and 25 < v[2] - ya < 140)
            if len(down) < 2:
                continue
            yb, lo, hi = down[len(down) // 2], xa0, xa1
        seps = sorted(v[0] for v in Vs if v[1] <= ya + 6 and v[2] >= yb - 6 and lo - 6 <= v[0] <= hi + 6)
        xs = [lo] + [x for x in seps if lo + 15 < x < hi - 15] + [hi]
        cells = []
        for a, b in zip(xs, xs[1:]):
            if b - a < 18:
                continue
            crop = scan.gray[int(ya) + 4:int(yb) - 3, int(a) + 4:int(b) - 3]
            if crop.size == 0:
                continue
            img = cv2.resize(_pad(crop, 10), None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
            cells.append(fix_ocr(_ocr_text(img, 7).upper()).strip(' |'))
        if any(cells):
            rows.append(cells)
    return rows


def read_tables(scan: Scan, y_from: int):
    """Overlap rows (OV name | S35 TO DE | 140.00 m) and CH rows (CH1 | 101/102 | ...) of the ruled tables."""
    rows = table_rows(scan, y_from)
    overlaps, ch, gears = [], {}, {}
    for cells in rows:
        for k, c in enumerate(cells):
            mm = re.match(r'^[O0]V\s*(\d{0,2})\s*[-.]?\s*(\d{1,3})?$', c.replace(' ', ' '))
            if mm and k + 2 < len(cells):
                to = re.match(r'^(S\s*\d{1,3})\s*T[O0]\s*(DE|D/E|DEAD\s*END|[A-Z]{1,3}\s*\d{1,3})', cells[k + 1].replace('$', 'S'))
                v = _value(re.sub(r'[^\d.]', '', cells[k + 2]))
                if to and v:
                    sig = norm_signal(to.group(1))
                    num = sig[1:]
                    ov = (mm.group(1) or '')
                    if mm.group(2) is None and ov.endswith(num) and len(ov) > len(num):
                        ov = ov[:-len(num)]
                    elif mm.group(2) is None and ov == num:
                        ov = ''
                    overlaps.append({'name': (f'OV{ov} ' if ov else 'OV ') + num, 'signal': sig,
                                     'to': 'dead end' if to.group(2).startswith('D') else norm_signal(to.group(2)), 'length': v})
            mm = re.match(r'^CH\s?(\d{1,2})$', c)
            if mm and k + 1 < len(cells):
                pp = re.match(r'^(\d{3})\s*/\s*(\d{3})', cells[k + 1].replace(' ', ''))
                if pp:
                    ch.setdefault(int(mm.group(1)), [pp.group(1), pp.group(2)])
        if len(cells) >= 3 and re.match(r'^\d{1,3}$', cells[-1]):
            gears[cells[0]] = (cells[1], int(cells[-1]))
    seen, ovs = set(), []
    for o in overlaps:
        k = (o['name'], o['signal'], o['to'])
        if k not in seen:
            seen.add(k)
            ovs.append(o)
    return ovs, ch, gears


ARROW_SIG = re.compile(r'(?<![A-Z])(DSH|SH|CO|C0|C|S)\s*\.?\s*(\d{1,3})\s*[AB]?(?![\d])')


def layout_words(scan: Scan, y_from: int, y_to: int, words=None):
    """OCR text lines of the layout band: [(text, x0, y0, x1, y1)] in page pixels (single words added to `words`)."""
    out = []
    step = 2600
    for x0 in range(0, scan.W, step - 300):
        crop = scan.gray[y_from:y_to, x0:min(scan.W, x0 + step)]
        ws = []
        for t, lx0, ly0, lx1, ly1 in _ocr_lines(crop, 11, words=ws):
            out.append((t, x0 + lx0, y_from + ly0, x0 + lx1, y_from + ly1))
        if words is not None:
            words += [(t, x0 + a, y_from + b, x0 + c, y_from + d) for t, a, b, c, d in ws]
    return out


def line_band_words(scan: Scan, lines: List[RLine], words=None):
    """OCR of the narrow bands just above and below each running line, where route arrows are written."""
    out = []
    step = 2600
    for ln in lines:
        for y0, y1 in ((ln.y - 46, ln.y - 5), (ln.y + 5, ln.y + 46)):
            for x0 in range(int(ln.x0), int(ln.x1), step - 300):
                crop = scan.gray[max(0, int(y0)):int(y1), x0:min(int(ln.x1), x0 + step)]
                if crop.size == 0:
                    continue
                ws = []
                for t, lx0, ly0, lx1, ly1 in _ocr_lines(_pad(crop, 8), 6, words=ws):
                    out.append((t, x0 + lx0 - 8, int(y0) + ly0 - 8, x0 + lx1 - 8, int(y0) + ly1 - 8))
                if words is not None:
                    words += [(t, x0 + a - 8, int(y0) + b - 8, x0 + c - 8, int(y0) + d - 8) for t, a, b, c, d in ws]
    return out


def read_route_arrows(lines: List[RLine], words) -> Dict[int, set]:
    """Signal lists written along the lines ('SH7,Co5,S5a -> LINE No.1', '<- S46b,Co.46,SH44'): {line idx: {signals}}."""
    out: Dict[int, set] = {}
    for t, x0, y0, x1, y1 in words:
        tt = fix_ocr(t.upper()).replace('C0.', 'CO').replace('CO.', 'CO').replace('C0', 'CO')
        arrow = bool(re.search(r'->|<-|→|←|—>|<—|-->|<--|LINE\s*N', tt)) or bool(re.search(r'[—\-]{2,}|[<>]', tt))
        sigs = [norm_signal(p + n) for p, n in ARROW_SIG.findall(tt)]
        if not sigs or (len(sigs) < 2 and not arrow) or (',' not in tt and len(sigs) > 1 and not arrow):
            continue
        yc = (y0 + y1) / 2
        cand = [ln for ln in lines if ln.x0 - 50 <= (x0 + x1) / 2 <= ln.x1 + 50]
        if not cand:
            continue
        ln = min(cand, key=lambda ln: abs(ln.y - yc))
        if abs(ln.y - yc) < 60:
            out.setdefault(ln.idx, set()).update(sigs)
    return out


# ---------------------------------------------------------------- the model
def read_sip(path: str, page: int = 1, station: str = '', dpi: int = DPI,
             progress: Optional[Callable[[str], None]] = None, check_path: Optional[str] = None) -> Dict:
    """Station model from a SIP page.  check_path: also write a picture of what was read, drawn over the SIP."""
    ok, why = available()
    if not ok:
        raise RuntimeError(why)
    say = progress or (lambda s: None)
    say('Rendering and straightening the drawing')
    scan = load(path, page, dpi)
    strip = find_strip(scan)
    if not strip:
        raise ValueError('no chainage strip (a band of long rules with vertical ticks) was found on this page')
    items = read_strip(scan, strip, say)
    if not any(i.value is not None for i in items):
        raise ValueError('the chainage strip could not be read')
    y_layout = int(strip['rules'][-1] + 220)
    say('Finding the running lines and joints')
    lines = find_lines(scan, y_layout, int(scan.H * 0.8))
    if not lines:
        raise ValueError('no running lines (thick horizontal strokes) were found below the chainage strip')
    y_tables = int(min(scan.H - 10, max(ln.y for ln in lines) + 250))
    find_joints(scan, lines)
    crossings = [i.x for i in items if parse_strip_name(i.name)[0] == 'lc gate' or re.search(r'\bR?OB\b|\bBR\b|BR\.?\s*NO', i.name.upper())]
    for ln in lines:
        ln.joints = [j for j in ln.joints if not any(abs(j - c) < 45 for c in crossings)]
    say('Reading the layout text and the tables')
    single: List[tuple] = []
    words = layout_words(scan, int(min(ln.y for ln in lines) - 260), y_tables, single) + line_band_words(scan, lines, single)
    arrows = read_route_arrows(lines, words)
    overlaps, ch, gear_table = read_tables(scan, y_tables - 60)

    m = M.empty(station, axis='chainage')
    m['station']['drawing'] = f'SIP {path.replace(chr(92), "/").rsplit("/", 1)[-1]} p.{page}'
    pts = sorted((i.x, i.chainage) for i in items if i.chainage is not None)
    clean: List[Tuple[float, float]] = []
    for x, c in pts:
        if clean and c <= clean[-1][1]:
            if c < clean[-1][1]:
                m['could_not_read'].append(f'chainage {c} m at drawing x {x:.0f} is out of order with its neighbours; not used for positions')
            continue
        clean.append((x, c))

    def ch_at(x: float) -> float:
        if len(clean) < 2:
            return round(x, 1)
        k = 1
        while k < len(clean) - 1 and clean[k][0] < x:
            k += 1
        (xa, ca), (xb, cb) = clean[k - 1], clean[k]
        return round(ca + (cb - ca) * (x - xa) / ((xb - xa) or 1), 1)

    lid = lambda i: f'L{i + 1}'
    say('Placing points and crossovers')
    pt_items = [i for i in items if parse_strip_name(i.name)[0] == 'point']
    pairs = [tuple(v) for _, v in sorted(ch.items())]
    m['ch_table'] = [{'ch': f'CH{k}', 'points': v} for k, v in sorted(ch.items())]
    if not pairs:
        pairs = _pair_points(scan, lines, pt_items)
        if pairs:
            m['notes'].append('no CH table read; crossovers paired from the drawing')
    in_pairs = {p for pr in pairs for p in pr}
    rest = [i for i in pt_items if parse_strip_name(i.name)[1][0] not in in_pairs]
    if rest and pairs:
        more = _pair_points(scan, lines, rest)
        if more:
            m['notes'].append('crossovers not in the CH table read, paired from the drawing: ' + ', '.join('/'.join(p) for p in more))
            pairs += more
    xo, singles = place_points(scan, lines, pt_items, pairs)
    for gear, ends, tws in xo:
        m['points'].append({'gear': gear, 'tws': tws,
                            'ends': [{'point': p, 'line': lid(li), 'at': c if c is not None else ch_at(x), 'chainage': c} for p, li, x, c in ends]})
    for p in singles:
        m['questions'].append(f'point {p}: not placed as a crossover; give its line and where it leads')

    say('Naming the track circuits')
    dead_xs = [i.x for i in items if parse_strip_name(i.name)[0] == 'dead end']
    named = _track_words(lines, single)
    for ln in lines:
        bounds = [ln.x0] + [j for j in ln.joints if ln.x0 + 25 < j < ln.x1 - 25] + [ln.x1]
        spans = [(a, b) for a, b in zip(bounds, bounds[1:]) if b - a >= 25]
        tracks = []
        for a, b in spans:
            name = next((n for x, n in named.get(ln.idx, []) if a + 4 < x < b - 4), '')
            if not name and b - a > 60:
                name = _read_track_name(scan, ln, a, b)
            tracks.append([a, b, name])
        x_of = {parse_strip_name(i.name)[1][0]: i.x for i in pt_items}
        pts_here = [(x_of[e['point']], e['point']) for pt in m['points'] for e in pt['ends']
                    if e['line'] == lid(ln.idx) and e['point'] in x_of]
        for t in tracks:
            inside = [p for x, p in pts_here if t[0] < x < t[1]]
            if t[2] and re.match(r'^\d{3}T$', t[2]) and inside and t[2][:-1] not in inside:
                again = _read_track_name(scan, ln, t[0], t[1], digits=True)
                if again and again[:-1] in inside:
                    t[2] = again
                elif len(inside) == 1:
                    m['notes'].append(f'{lid(ln.idx)}: track read as {t[2]}, taken as {inside[0]}T (point {inside[0]} is in it) - check')
                    t[2] = inside[0] + 'T'
            if not t[2] and len(inside) == 1 and t[1] - t[0] > 60:
                t[2] = inside[0] + 'T'
                m['notes'].append(f'{lid(ln.idx)}: track name not read; named {t[2]} after point {inside[0]} in it - check')
        seen_names: Dict[str, int] = {}
        for k, t in enumerate(tracks):                 # one name on two stretches: read both again
            if t[2] and t[2] in seen_names:
                for kk in (seen_names[t[2]], k):
                    again = _read_track_name(scan, ln, tracks[kk][0], tracks[kk][1], digits=True)
                    if again:
                        tracks[kk][2] = again
            seen_names[t[2]] = k
        merged = []                                   # stretches with no name: one stretch; short ones join the next
        for t in tracks:
            if merged and not t[2] and not merged[-1][2]:
                merged[-1][1] = t[1]
                continue
            if merged and not merged[-1][2] and merged[-1][1] - merged[-1][0] < 120 and len(merged) > 1:
                t[0] = merged[-1][0]
                merged[-1] = t
                continue
            merged.append(t)
        if len(merged) > 1 and not merged[-1][2] and merged[-1][1] - merged[-1][0] < 120 and merged[-2][2]:
            merged[-2][1] = merged[-1][1]
            merged.pop()
        out = []
        for k, (a, b, name) in enumerate(merged):
            if not name:
                where = 'left approach' if k == 0 else 'right approach' if k == len(merged) - 1 else f'{ch_at((a + b) / 2):g}'
                name = f'?{lid(ln.idx)} {where}'
                if 0 < k < len(merged) - 1:
                    m['could_not_read'].append(f'{lid(ln.idx)}: track circuit name between {ch_at(a):g} and {ch_at(b):g} m')
            out.append({'name': name, 'from': ch_at(a), 'to': ch_at(b)})
        ends = {}
        for side, xe in (('left_end', ln.x0), ('right_end', ln.x1)):
            if any(abs(xe - d) < 60 for d in dead_xs):
                ends[side] = {'type': 'dead end', 'name': ''}
            elif (side == 'left_end' and xe < strip['x0'] + scan.W * 0.05) or (side == 'right_end' and xe > strip['x1'] - scan.W * 0.15):
                ends[side] = {'type': 'block', 'name': ''}
            else:
                ends[side] = {'type': 'line end', 'name': ''}
        m['lines'].append({'id': lid(ln.idx), 'name': f'Line {ln.idx + 1} (from top)',
                           'kind': 'main' if 'block' in (ends['left_end']['type'], ends['right_end']['type']) else 'loop',
                           'traffic': 'both', 'left_end': ends['left_end'], 'right_end': ends['right_end'], 'tracks': out})

    say('Placing signals')
    ink = erase_lines(scan, lines)
    used = set()
    drawn_signals: List[Tuple[str, Dict]] = []
    sig_items = [(it, parse_strip_name(it.name)[1]) for it in items if parse_strip_name(it.name)[0] == 'signal']
    for it, names in sorted(sig_items, key=lambda t: len(t[1])):
        stop = [n for n in names if signal_kind(n) not in ('distant', 'gate distant', 'gate')]
        for n in names:
            if n in stop:
                continue
            m['signals'].append({'name': n, 'kind': signal_kind(n), 'line': lid(_nearest_line(lines, it.x)), 'at': _ch(it, ch_at),
                                 'reads': 'unknown', 'starts_movements': False, 'chainage': it.chainage, 'source': 'SIP strip'})
        if not stop:
            continue
        cands = [c for c in signal_symbols(scan, lines, ink, it.x) if (c['line'].idx, c['foot']) not in used]
        chosen = []
        for n in stop:
            want = 'quadrant' if n.startswith(('SH', 'DSH')) else 'heads'
            pool = [c for c in cands if c['shape'] == want and c not in chosen] or [c for c in cands if c not in chosen]
            pool = [c for c in pool if c['line'].idx not in {x['line'].idx for x in chosen}]
            chosen.append(min(pool, key=lambda c: abs(c['foot'] - it.x)) if pool else None)
        if len(stop) > 1:                              # several names on one tick: the strip lists them top to bottom
            got = sorted((c for c in chosen if c), key=lambda c: c['line'].idx)
            if len(got) == len(stop):
                chosen = got
        for n, c in zip(stop, chosen):
            if c is None:
                m['questions'].append(f'{n}: its symbol was not found near {it.chainage} m; give its line and direction')
                continue
            used.add((c['line'].idx, c['foot']))
            m['signals'].append({'name': n, 'kind': signal_kind(n), 'line': lid(c['line'].idx), 'at': _ch(it, ch_at),
                                 'reads': c['reads'], 'starts_movements': True, 'chainage': it.chainage, 'source': 'SIP'})
            drawn_signals.append((n, c))
    names_seen = {}
    for sg in m['signals']:                           # the same name twice (e.g. gate signals of another LC)
        k = sg['name']
        if k in names_seen:
            sg['name'] = f"{k}@{sg['chainage']:g}" if sg['chainage'] is not None else k + "'"
        names_seen[k] = True
    arrow_names = {n for v in arrows.values() for n in v}
    have = {sg['name'] for sg in m['signals']}
    for n in sorted(arrow_names):
        if n.startswith('CO') and n not in have and 'S' + n[2:] in have:
            main = next(sg for sg in m['signals'] if sg['name'] == 'S' + n[2:])
            m['signals'].append(dict(main, name=n, kind='calling-on', source='SIP route arrows, on the post of ' + main['name']))
    known = {sg['name'] for sg in m['signals']}
    arrows = {k: {n for n in v if n in known} for k, v in arrows.items()}
    arrow_names = {n for v in arrows.values() for n in v}
    m['route_arrows'] = [{'line': lid(k), 'signals': sorted(v)} for k, v in sorted(arrows.items()) if v]
    _refine(m, arrow_names)
    _points_into_their_tracks(m)
    _overlaps_from_tables(m, overlaps)
    for it in items:
        kind, nm = parse_strip_name(it.name)
        if kind in ('lc gate', 'fouling mark', 'other', 'station building', 'dead end') and it.name and it.value is not None:
            m['other_gears'].append({'name': it.name.strip(' |_-'), 'type': kind, 'chainage': it.chainage, 'note': 'chainage strip'})
    m['chainage'] = [{'item': i.name.strip(' |_-') or '?', 'chainage': i.chainage, 'what': parse_strip_name(i.name)[0]}
                     for i in items if i.chainage is not None]
    _check_gear_table(m, gear_table)
    m['notes'] = scan.notes + [f'deskewed by {scan.skew:.3f} degrees'] + m['notes']
    if check_path:
        say('Drawing the check picture')
        _check_picture(check_path, scan, strip, items, lines, m, xo, drawn_signals, pt_items)
    return m


def _check_picture(path, scan: Scan, strip, items, lines, m, xo, signals, pt_items):
    """The SIP, faded, with what was read drawn over it: a quick visual check for the engineer."""
    import cv2
    import numpy as np
    img = cv2.cvtColor((scan.gray // 2 + 128).astype(np.uint8), cv2.COLOR_GRAY2BGR)
    G, B, O, P = (0, 150, 0), (200, 80, 0), (0, 140, 255), (200, 0, 200)
    font = cv2.FONT_HERSHEY_SIMPLEX
    for it in items:
        if it.chainage is not None:
            cv2.line(img, (int(it.x), int(strip['rules'][0])), (int(it.x), int(strip['rules'][-1])), B, 3)
    names = {l['id']: l for l in m['lines']}
    for ln in lines:
        y = int(ln.y)
        cv2.line(img, (int(ln.x0), y), (int(ln.x1), y), G, 5)
        for j in ln.joints:
            cv2.line(img, (int(j), y - 22), (int(j), y + 22), B, 4)
        bounds = [ln.x0] + [j for j in ln.joints if ln.x0 + 25 < j < ln.x1 - 25] + [ln.x1]
        for t in names[f'L{ln.idx + 1}']['tracks']:
            if t['name'].startswith('?'):
                continue
            xs = [b for b in bounds]
            x = next(((a + b) / 2 for a, b in zip(xs, xs[1:]) if a < _x_of(items, (t['from'] + t['to']) / 2) < b), None)
            if x:
                cv2.putText(img, t['name'], (int(x) - 30, y + 48), font, 1.1, G, 3)
    xs = {parse_strip_name(i.name)[1][0]: i.x for i in pt_items}
    for gear, ends, _ in xo:
        (pa, la, xa, _), (pb, lb, xb, _) = ends
        cv2.line(img, (int(xa), int(lines[la].y)), (int(xb), int(lines[lb].y)), O, 6)
        for p, li, x, _ in ends:
            cv2.circle(img, (int(x), int(lines[li].y)), 12, O, -1)
            cv2.putText(img, p, (int(x) - 25, int(lines[li].y) - 20), font, 1.1, O, 3)
    for n, c in signals:
        x, y = int(c['foot']), int(c['line'].y)
        d = 1 if c['reads'] == 'right' else -1
        y2 = y - 55 if c['side'] < 0 else y + 55
        cv2.line(img, (x, y), (x, y2), P, 4)
        cv2.arrowedLine(img, (x, y2), (x + 70 * d, y2), P, 5, tipLength=0.4)
        cv2.putText(img, n, (x - 20, y2 + (-12 if c['side'] < 0 else 34)), font, 1.2, P, 3)
    scale = min(1.0, 9000 / img.shape[1])
    if scale < 1:
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    cv2.imwrite(path, img)
    _ = xs


def _x_of(items, chainage: float) -> float:
    pts = sorted((i.chainage, i.x) for i in items if i.chainage is not None)
    for (ca, xa), (cb, xb) in zip(pts, pts[1:]):
        if ca <= chainage <= cb and cb > ca:
            return xa + (xb - xa) * (chainage - ca) / (cb - ca)
    return -1


def _points_into_their_tracks(m: Dict):
    """A point drawn on the joint of the track named after it lies inside that track."""
    for pt in m['points']:
        for e in pt['ends']:
            ln = next(l for l in m['lines'] if l['id'] == e['line'])
            t = next((t for t in ln['tracks'] if t['name'] == e['point'] + 'T'), None)
            margin = min(2.0, (t['to'] - t['from']) / 4) if t else 0
            if t and not (t['from'] + margin <= e['at'] <= t['to'] - margin) and \
                    min(abs(e['at'] - t['from']), abs(e['at'] - t['to'])) < 5:
                e['at'] = round(t['from'] + margin, 1) if abs(e['at'] - t['from']) < abs(e['at'] - t['to']) else round(t['to'] - margin, 1)


def _ch(it: StripItem, ch_at) -> float:
    return it.chainage if it.chainage is not None else ch_at(it.x)


def _nearest_line(lines: List[RLine], x: float) -> int:
    on = [ln for ln in lines if ln.x0 <= x <= ln.x1]
    return (on or lines)[0].idx


def _track_words(lines: List[RLine], words) -> Dict[int, List[Tuple[float, str]]]:
    """Track circuit names read on the layout, by line: {idx: [(x, name)]}."""
    out: Dict[int, List[Tuple[float, str]]] = {}
    joined = []
    ws = sorted(words, key=lambda w: (round(w[2] / 15), w[1]))
    k = 0
    while k < len(ws):                                 # 'Co' '5T' -> 'C5T'
        t, x0, y0, x1, y1 = ws[k]
        if re.match(r'^C[O0]\.?$', t.upper()) and k + 1 < len(ws):
            n = ws[k + 1]
            if abs(n[2] - y0) < 12 and 0 <= n[1] - x1 < 30 and re.match(r'^\d', n[0]):
                joined.append(('C' + n[0], x0, y0, n[3], max(y1, n[4])))
                k += 2
                continue
        joined.append(ws[k])
        k += 1
    for t, x0, y0, x1, y1 in joined:
        tt = re.sub(r'\bC[O0]\.?\s+(?=\d)', 'C', fix_ocr(t.upper()))
        for w in re.split(r'[\s|]+', tt):
            w = re.sub(r'^O(?=\d)', '0', w.strip('()[]{}.,;:-_'))
            w = re.sub(r'^C[O0]\.?', 'C', w)
            if not TRACK_RE.match(w):
                continue
            yc = (y0 + y1) / 2
            cand = [ln for ln in lines if ln.x0 - 20 <= (x0 + x1) / 2 <= ln.x1 + 20 and abs(ln.y - yc) < 55]
            if cand:
                ln = min(cand, key=lambda ln: abs(ln.y - yc))
                out.setdefault(ln.idx, []).append(((x0 + x1) / 2, w))
    return out


def _read_track_name(scan: Scan, ln: RLine, a: float, b: float, digits: bool = False) -> str:
    import cv2
    for y0, y1 in ((ln.y - 38, ln.y - 5), (ln.y + 5, ln.y + 38), (ln.y - 50, ln.y - 6), (ln.y + 6, ln.y + 50)):
        crop = scan.gray[max(0, int(y0)):int(y1), int(a) + 8:int(b) - 8]
        if crop.size == 0:
            continue
        img = cv2.resize(_pad(crop), None, fx=2.0 if digits else 1.5, fy=2.0 if digits else 1.5, interpolation=cv2.INTER_CUBIC)
        for t, *_ in _ocr_lines(img, 11, 'ABCT0123456789' if digits else None):
            for w in re.split(r'[\s|]+', fix_ocr(t.upper())):
                w = re.sub(r'^O(?=\d)', '0', w.strip('()[]{}.,;:-_'))
                if TRACK_RE.match(w):
                    return w
    return ''


def _pair_points(scan: Scan, lines: List[RLine], pts: List[StripItem]) -> List[Tuple[str, str]]:
    """Crossovers from the drawing when there is no CH table: the best-drawn diagonals, each point used once."""
    cand = []
    for a, b in itertools.combinations(pts, 2):
        if abs(a.x - b.x) > scan.W * 0.08:
            continue
        for la in lines:
            for lb in lines:
                if la.idx != lb.idx and abs(la.idx - lb.idx) <= 2:
                    cand.append((_ink_along(scan, a.x, la.y, b.x, lb.y), a, b))
    out, used = [], set()
    for score, a, b in sorted(cand, key=lambda c: -c[0]):
        pa, pb = parse_strip_name(a.name)[1][0], parse_strip_name(b.name)[1][0]
        if score < 0.7 or pa in used or pb in used:
            continue
        used |= {pa, pb}
        out.append(tuple(sorted((pa, pb))))
    return out


def _check_gear_table(m: Dict, gear_table: Dict):
    """Compare the counts of the SIP's gear description table with the model."""
    count = {'MAIN SIGNAL': sum(1 for s in m['signals'] if s['kind'] not in ('calling-on', 'shunt', 'dwarf shunt', 'stop board')),
             'CALLING ON': sum(1 for s in m['signals'] if s['kind'] == 'calling-on'),
             'SH SIGNAL': sum(1 for s in m['signals'] if s['kind'] in ('shunt', 'dwarf shunt', 'stop board')),
             'POINTS': sum(len(p['ends']) for p in m['points']),
             'TRACK CKT': sum(1 for ln in m['lines'] for t in ln['tracks'] if not t['name'].startswith('?'))}
    for key, (listed, n) in gear_table.items():
        k = next((c for c in count if c in key.replace('.', '')), None)
        if k and count[k] != n:
            m['notes'].append(f'gear table: {n} {k.lower()} listed ({listed[:60]}), {count[k]} in the model')


def _refine(m: Dict, arrow_names: set):
    """Home / starter / advanced starter; dwarf shunts not in any route arrow are stop boards; line traffic."""
    for ln in m['lines']:
        sigs = [s for s in m['signals'] if s['line'] == ln['id'] and s['name'][:1] == 'S' and s['name'][1:].isdigit()
                and s['reads'] in ('left', 'right')]
        dirs = {s['reads'] for s in sigs}
        ln['traffic'] = dirs.pop() if len(dirs) == 1 else 'both'
        trk = sorted(ln['tracks'], key=lambda t: t['from'])
        for s in sigs:
            d = 1 if s['reads'] == 'right' else -1
            behind = ln['left_end'] if d == 1 else ln['right_end']
            ahead = ln['right_end'] if d == 1 else ln['left_end']
            later = [o for o in sigs if o['reads'] == s['reads'] and (o['at'] - s['at']) * d > 0]
            earlier = [o for o in sigs if o['reads'] == s['reads'] and (o['at'] - s['at']) * d < 0]
            if behind['type'] == 'block' and not earlier:
                s['kind'] = 'home'
            elif ahead['type'] == 'block' and not later:
                s['kind'] = 'advanced starter'
            else:
                s['kind'] = 'starter'
        _ = trk
    for s in m['signals']:
        if s['kind'] == 'dwarf shunt' and arrow_names and s['name'] not in arrow_names:
            s['kind'] = 'stop board'
            s['starts_movements'] = False
            m['notes'].append(f"{s['name']}: no route arrow starts from it; taken as a stop board")


def _overlaps_from_tables(m: Dict, overlaps: List[Dict]):
    from .analyse import prepare
    prep = prepare(m)
    sig = prep['sig']
    for o in overlaps:
        s = sig.get(o['signal'])
        if not s or s['reads'] not in ('left', 'right'):
            m['questions'].append(f"overlap {o['name']} ({o['signal']} to {o['to']}): signal not placed; give its tracks and points")
            continue
        paths = _paths_to(m, prep, s, o['to'])
        if not paths:
            m['questions'].append(f"overlap {o['name']} ({o['signal']} to {o['to']}): no way found on the layout; give its tracks and points")
            continue
        best = min(paths, key=lambda p: abs((p['length'] or 0) - (o['length'] or 0)))
        if o['length'] and best['length'] and abs(best['length'] - o['length']) > max(15, 0.08 * o['length']):
            m['notes'].append(f"overlap {o['name']}: {o['length']} m in the table, {best['length']} m from the chainage")
        m['overlaps'].append({'signal': o['signal'], 'name': o['name'], 'to': o['to'], 'length': o['length'],
                              'tracks': best['tracks'], 'points_normal': [g for g, p in best['points'] if p == 'N'],
                              'points_reverse': [g for g, p in best['points'] if p == 'R']})


def _paths_to(m: Dict, prep: Dict, s: Dict, target: str):
    """Ways from signal s, in the way it reads, to a dead end or to the signal named target."""
    from .model import line_of
    eps = prep['eps']
    d = 1 if s['reads'] == 'right' else -1
    found = []

    def walk(lid, x, tracks, pts, depth):
        if depth > 4:
            return
        ln = line_of(m, lid)
        evs = []
        for pt in m['points']:
            for i, e in enumerate(pt['ends']):
                if e['line'] == lid and (e['at'] - x) * d > eps and len(pt['ends']) == 2:
                    o = pt['ends'][1 - i]
                    evs.append((e['at'], 'pt', (pt['gear'], o, (o['at'] - e['at']) * d > 0)))
        for o in prep['sig'].values():
            if o['line'] == lid and o['name'] == target and (o['x'] - x) * d > eps:
                evs.append((o['x'], 'sig', o))
        evs.sort(key=lambda e: e[0] * d)
        for ex, kind, obj in evs:
            if kind == 'sig':
                found.append(_path(m, lid, x, ex, tracks, pts, s, obj.get('chainage')))
                return
            gear, other, facing = obj
            if facing:
                walk(other['line'], other['at'], tracks + [(lid, x, ex)], pts + [(gear, 'R')], depth + 1)
            pts = pts + [(gear, 'N')]
        side = 'right_end' if d == 1 else 'left_end'
        if target == 'dead end' and ln[side]['type'] == 'dead end':
            xe = max(t['to'] for t in ln['tracks']) if d == 1 else min(t['from'] for t in ln['tracks'])
            found.append(_path(m, lid, x, xe, tracks, pts, s, xe))

    walk(s['line'], s['x'], [], [], 0)
    return found


def _path(m, lid, x, xe, legs, pts, s, end_ch):
    from .analyse import _span_tracks
    names = []
    for l, a, b in legs + [(lid, x, xe)]:
        for t in _span_tracks(m, l, a, b, 0.5):
            if t not in names:
                names.append(t)
    length = round(abs(end_ch - s['chainage']), 1) if end_ch is not None and s.get('chainage') is not None else None
    return {'tracks': names, 'points': sorted(set(pts)), 'length': length}

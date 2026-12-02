"""
Read a station mini diagram / SIP drawn as a vector PDF (CAD output).

What is read, and how it is drawn in the division's mini diagrams:

* Running lines: long filled bands, green for main lines and blue for loops
  (red for TWS crossovers).  Each band is one line; its y is the line's level.
* Track circuits: labels such as ``101T``, ``03AT``, ``CO5T``, ``3/4T`` just
  above (or below) a line.  Their limits are the short black ticks (insulated
  joints) that cross the line.
* Points: three-digit numbers next to a small box beside a line.  A crossover
  is a diagonal (black, or red for TWS) from a point on one line to a point on
  another; a point with no diagonal is a single (trap) point.
* Signals: a label (S12, SH20, S/SH16, CO5, C46, DD, UD, GS1 ...), a post
  (vertical line with an arrow head on the track) and round heads on one side
  of the post.  Heads drawn to the right of the post read for trains going
  right; heads to the left, for trains going left.  A calling-on signal on the
  post of a main signal reads the same way.  A shunt signal is a quadrant with
  dots, whose direction is not drawn unambiguously: it is reported as
  'not known'.
* CH table: rows "CHn  101 / 102" (crank handle n works points 101/102).

From these the reader builds the order of track circuits on each line, where
each signal stands (track in rear, first and second track ahead) and the train
routes from each main signal to the next signal ahead that reads the same way
(or to the end of the line), with the points it needs normal or reverse.

Nothing is assumed about page size, scale or position.  Everything the reader
could not decide is listed in ``Layout.warnings``.
"""

import math
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

TRACK_RE = re.compile(r'^(CO|C)?\d{1,3}[A-Z]?(/\d{1,3}[A-Z]?)?T$|^0\d[A-Z]?T$')
POINT_RE = re.compile(r'^\d{3}$')
SIGNAL_RE = re.compile(r'^(S/SH\d+|SH\d+|S\d+|CO\d+|C\d+|DD|UD|GS\d+)$', re.I)
CH_RE = re.compile(r'^CH\s?(\d+)$')
GREEN, BLUE, RED = 'green', 'blue', 'red'


@dataclass
class Line:
    idx: int
    y: float
    x0: float
    x1: float
    colour: str
    name: str = ''


@dataclass
class Track:
    label: str
    line: int
    x0: float            # span between joints
    x1: float
    xc: float            # label centre
    lx0: float = 0.0     # label box
    lx1: float = 0.0
    berthing: bool = False   # a running line / platform line (CSR or RUNNING LINE written beside it)


@dataclass
class Crossover:
    gear: str            # '101-102' (left end first, numbers sorted) or '111'
    left: Tuple[int, float, str]     # (line, x, point number) of the left end
    right: Optional[Tuple[int, float, str]]
    tws: bool = False


@dataclass
class Signal:
    name: str            # as the contact sheet writes it: '5', 'CO5', 'SH20', 'DD'
    label: str           # as drawn
    kind: str
    line: int
    x: float
    faces: str           # 'right', 'left' or '?'
    rear: str = ''
    first: str = ''
    second: str = ''
    also: List[str] = field(default_factory=list)   # 'SH16' on the post of S16


@dataclass
class Route:
    rid: str
    frm: str
    to: str
    tracks: List[str]
    normal: List[str]
    reverse: List[str]
    via: str = ''


@dataclass
class Layout:
    lines: List[Line] = field(default_factory=list)
    tracks: List[Track] = field(default_factory=list)
    crossovers: List[Crossover] = field(default_factory=list)
    signals: Dict[str, Signal] = field(default_factory=dict)
    routes: List[Route] = field(default_factory=list)
    ch_table: Dict[int, List[str]] = field(default_factory=dict)
    line_ends: Dict[Tuple[int, str], str] = field(default_factory=dict)   # (line, 'left'/'right') -> text
    title: str = ''
    warnings: List[str] = field(default_factory=list)

    # ---- convenience ------------------------------------------------------
    def line_tracks(self, li: int) -> List[Track]:
        return sorted((t for t in self.tracks if t.line == li), key=lambda t: t.xc)

    def track(self, label: str) -> Optional[Track]:
        return next((t for t in self.tracks if t.label == label), None)

    def neighbours(self, label: str) -> Tuple[str, str]:
        t = self.track(label)
        if t is None:
            return '', ''
        seq = self.line_tracks(t.line)
        i = seq.index(t)
        left = seq[i - 1].label if i > 0 else self.line_ends.get((t.line, 'left'), '')
        right = seq[i + 1].label if i + 1 < len(seq) else self.line_ends.get((t.line, 'right'), '')
        return left, right


# ---------------------------------------------------------------- PDF objects
def _colour(c) -> str:
    if c is None:
        return ''
    if isinstance(c, (int, float)):
        return 'black' if c == 0 else ''
    c = tuple(round(float(v), 2) for v in c)
    if len(c) == 3:
        r, g, b = c
        if g > .6 and r < .4 and b < .4:
            return GREEN
        if b > .6 and r < .4 and g < .4:
            return BLUE
        if r > .6 and g < .4 and b < .4:
            return RED
        if r < .2 and g < .2 and b < .2:
            return 'black'
    if len(c) == 1:
        return 'black' if c[0] < .2 else ''
    if len(c) == 4:                       # CMYK
        return 'black' if c[3] > .8 else ''
    return ''


def _walk(o):
    yield o
    if hasattr(o, '__iter__'):
        for c in o:
            yield from _walk(c)


def _read_objects(path: str, page_no: int):
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LAParams, LTChar, LTCurve, LTLine, LTRect, LTTextLineHorizontal
    pages = list(extract_pages(path, page_numbers=[page_no], laparams=LAParams(char_margin=1.0, line_margin=0.3)))
    if not pages:
        raise ValueError(f'{path}: no page {page_no + 1}')
    pg = pages[0]
    words, shapes = [], []
    for o in _walk(pg):
        if isinstance(o, LTTextLineHorizontal):
            # split a text line into words, keeping each word's box
            cur, box, prev = '', None, None
            for ch in list(o) + [None]:
                gap = (ch is not None and prev is not None and isinstance(ch, LTChar)
                       and (ch.x0 - prev.x1 > 0.3 * max(ch.height, prev.height) or abs(ch.size - prev.size) > 0.6))
                if ch is None or not isinstance(ch, LTChar) or not ch.get_text().strip() or gap:
                    if cur:
                        words.append((cur, box))
                    cur, box, prev = '', None, None
                    if ch is None or not isinstance(ch, LTChar) or not ch.get_text().strip():
                        continue
                prev = ch
                cur += ch.get_text()
                b = ch.bbox
                box = b if box is None else (min(box[0], b[0]), min(box[1], b[1]), max(box[2], b[2]), max(box[3], b[3]))
        elif isinstance(o, (LTLine, LTRect, LTCurve)) and not isinstance(o, LTChar):
            pts = [(float(x), float(y)) for x, y in (getattr(o, 'pts', None) or [])]
            col = _colour(o.non_stroking_color if o.fill else o.stroking_color) or _colour(o.stroking_color)
            shapes.append({'kind': type(o).__name__, 'bbox': tuple(float(v) for v in o.bbox), 'pts': pts,
                           'fill': bool(o.fill), 'colour': col})
    return pg.width, pg.height, words, shapes


def _merge_words(words):
    """'S/SH16' may come as 'S/SH16' or as 'S/SH' + '16'; 'CH 10' as two words."""
    out = []
    for w, b in sorted(words, key=lambda wb: (-round(wb[1][1]), wb[1][0])):
        if out:
            pw, pb = out[-1]
            if abs(pb[1] - b[1]) < 1.0 and 0 <= b[0] - pb[2] < 1.2 and re.match(r'^(CH|S/SH|SH|S)$', pw) and w.isdigit():
                out[-1] = (pw + w, (pb[0], min(pb[1], b[1]), b[2], max(pb[3], b[3])))
                continue
        out.append((w, b))
    return out


# ---------------------------------------------------------------- reader
def read_sip(path: str, page: int = 1) -> Layout:
    W, H, words, shapes = _read_objects(path, page - 1)
    words = _merge_words(words)
    lay = Layout()
    tol = max(W, H) / 400.0                 # ~2 pt on A4

    # 1. running lines: long thin coloured bands
    bands = []
    for s in shapes:
        x0, y0, x1, y1 = s['bbox']
        if s['colour'] in (GREEN, BLUE) and (x1 - x0) > W * 0.08 and (y1 - y0) < 4 * tol:
            bands.append(((y0 + y1) / 2, x0, x1, s['colour']))
    bands.sort()
    for yc, x0, x1, col in bands:                       # join pieces at one level
        for ln in lay.lines:
            if abs(ln.y - yc) < 2 * tol and x0 <= ln.x1 + 3 * tol and x1 >= ln.x0 - 3 * tol:
                ln.x0, ln.x1 = min(ln.x0, x0), max(ln.x1, x1)
                if col == GREEN:
                    ln.colour = GREEN
                break
        else:
            lay.lines.append(Line(len(lay.lines), yc, x0, x1, col))
    # a blue loop that continues a green main at the same level is one line
    lay.lines.sort(key=lambda ln: (-ln.y, ln.x0))
    merged: List[Line] = []
    for ln in lay.lines:
        for m in merged:
            if abs(m.y - ln.y) < 2 * tol and ln.x0 <= m.x1 + 8 * tol and ln.x1 >= m.x0 - 8 * tol:
                m.x0, m.x1 = min(m.x0, ln.x0), max(m.x1, ln.x1)
                m.colour = GREEN if GREEN in (m.colour, ln.colour) else m.colour
                break
        else:
            merged.append(ln)
    lay.lines = merged
    hsegs = [sh for sh in shapes if sh['colour'] in ('black', '') and sh['kind'] in ('LTLine', 'LTCurve')
             and (sh['bbox'][3] - sh['bbox'][1]) < 0.8 * tol and (sh['bbox'][2] - sh['bbox'][0]) > 6 * tol]
    for ln in lay.lines:                      # dead-end stubs drawn as thin black lines in line with a band
        grown = True
        while grown:
            grown = False
            for sh in hsegs:
                x0, y0, x1, y1 = sh['bbox']
                if abs((y0 + y1) / 2 - ln.y) < 0.8 * tol:
                    if x1 > ln.x1 + 0.5 and x0 <= ln.x1 + 2 * tol:
                        ln.x1, grown = x1, True
                    if x0 < ln.x0 - 0.5 and x1 >= ln.x0 - 2 * tol:
                        ln.x0, grown = x0, True
    for i, ln in enumerate(lay.lines):
        ln.idx = i

    def nearest_line(x, y, maxd):
        best = None
        for ln in lay.lines:
            if ln.x0 - 3 * tol <= x <= ln.x1 + 3 * tol:
                d = abs(ln.y - y)
                if d <= maxd and (best is None or d < best[0]):
                    best = (d, ln)
        return best[1] if best else None

    # 2. joints: short vertical black ticks crossing a line
    joints: Dict[int, List[float]] = {ln.idx: [] for ln in lay.lines}
    vlines = []
    for s in shapes:
        x0, y0, x1, y1 = s['bbox']
        if (x1 - x0) < 0.6 * tol and (y1 - y0) > 1.5 * tol and s['colour'] in ('black', ''):
            if s['kind'] == 'LTLine':
                vlines.append(s)
            for ln in lay.lines:       # a joint: a short black tick (line or thin bar) across a line
                if y0 < ln.y - 0.3 and y1 > ln.y + 0.3 and (y1 - y0) < 12 * tol and ln.x0 - tol <= x0 <= ln.x1 + tol:
                    xj = (x0 + x1) / 2
                    if not any(abs(xj - j) < 0.8 * tol for j in joints[ln.idx]):
                        joints[ln.idx].append(xj)

    # 3. track circuits
    used_track_words = set()
    for w, b in words:
        if not TRACK_RE.match(w):
            continue
        xc, yb, yt = (b[0] + b[2]) / 2, b[1], b[3]
        cands = []
        for ln in lay.lines:
            if not (ln.x0 - 4 * tol <= xc <= ln.x1 + 4 * tol):
                continue
            if -1.5 * tol <= yb - ln.y <= 7 * tol:        # label above (or on) its line
                cands.append((abs(yb - ln.y), ln))
            elif 0 <= ln.y - yt <= 7 * tol:               # label below its line
                cands.append((ln.y - yt + tol, ln))
        if not cands:
            continue
        ln = min(cands, key=lambda c: c[0])[1]
        js = sorted(joints[ln.idx])
        left = max([j for j in js if j < xc], default=ln.x0)
        right = min([j for j in js if j > xc], default=ln.x1)
        lay.tracks.append(Track(w, ln.idx, left, right, xc, b[0], b[2]))
        used_track_words.add((w, b))
    # two labels in one span (no joint between them): split at the midpoint
    for ln in lay.lines:
        seq = lay.line_tracks(ln.idx)
        for a, bb in zip(seq, seq[1:]):
            if a.x0 == bb.x0 and a.x1 == bb.x1:
                mid = (a.xc + bb.xc) / 2
                a.x1, bb.x0 = mid, mid
                lay.warnings.append(f'{a.label} and {bb.label}: no joint drawn between them; split at the middle')
    for w, b in words:                       # berthing lines: 'CSR 741.00M', 'RUNNING LINE No.3'
        if re.match(r'^(CSR\S*|RUNNING)$', w, re.I):
            xc, yc = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            ln = nearest_line(xc, yc, 8 * tol)
            if ln is not None:
                for t in lay.tracks:
                    if t.line == ln.idx and abs(t.xc - xc) < 45 * tol:
                        t.berthing = True
    labels = [t.label for t in lay.tracks]
    for d in sorted({x for x in labels if labels.count(x) > 1}):
        lay.warnings.append(f'track {d} is drawn more than once')

    # 4. line ends: block section / dead end text near each end of a line
    for ln in lay.lines:
        tr = [t for t in lay.tracks if t.line == ln.idx]
        for side, xe in (('left', ln.x0), ('right', ln.x1)):
            if tr:
                lim = min(t.lx0 for t in tr) if side == 'left' else max(t.lx1 for t in tr)
            else:
                lim = xe
            near = [(w, b) for w, b in words if abs((b[1] + b[3]) / 2 - ln.y) < 8 * tol
                    and ((b[2] <= lim + tol) if side == 'left' else (b[0] >= lim - tol))
                    and abs(((b[0] + b[2]) / 2) - xe) < W * 0.25
                    and not TRACK_RE.match(w) and not SIGNAL_RE.match(w) and not POINT_RE.match(w)]
            txt = ' '.join(w for w, b in sorted(near, key=lambda wb: wb[1][0]))
            if re.search(r'D\\?/?E|DEAD|STABL', txt, re.I):
                lay.line_ends[(ln.idx, side)] = 'dead end'
            elif re.search(r'AXT|[A-Z]{2,5}\s*-\s*[A-Z]{2,5}', txt):
                keep = [w for w in txt.split() if re.search(r'AXT|[A-Z]{2,5}-|-[A-Z]{2,5}|^\(?[A-Z]{2,5}\)?$', w)
                        and not re.match(r'^(TO|MAIN|KM.*)$', w)]
                lay.line_ends[(ln.idx, side)] = 'block ' + ' '.join(keep)[:40]
            elif ln.colour == GREEN:
                lay.line_ends[(ln.idx, side)] = 'block section'      # a main line leaving the drawing
            else:
                lay.line_ends[(ln.idx, side)] = 'line end'
        green = sum(1 for t in lay.tracks if t.line == ln.idx)
        ln.name = f"{'Main' if ln.colour == GREEN else 'Loop'} line {ln.idx + 1} (from top)" + ('' if green else ' - no track circuits')

    # 5. points and crossovers
    pnums = [(w, ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)) for w, b in words if POINT_RE.match(w)]
    diag = []
    for s in shapes:
        pts = s['pts']
        if s['kind'] not in ('LTLine', 'LTCurve') or len(pts) < 2 or s['fill']:
            continue
        for (xa, ya), (xb, yb) in zip(pts, pts[1:]):
            if abs(xb - xa) > 2 * tol and abs(yb - ya) > 6 * tol:
                la, lb = nearest_line(xa, ya, 3 * tol), nearest_line(xb, yb, 3 * tol)
                if la and lb and la.idx != lb.idx:
                    diag.append(((la.idx, xa), (lb.idx, xb), s['colour'] == RED))
    # a red TWS crossover is drawn as stub + diagonal + stub: take its end points on the lines
    for s in shapes:
        if s['colour'] == RED and not s['fill'] and len(s['pts']) >= 3:
            pts = s['pts']
            ends = [(x, y) for x, y in (pts[0], pts[-1])]
            la, lb = nearest_line(*ends[0], 3 * tol), nearest_line(*ends[1], 3 * tol)
            if la and lb and la.idx != lb.idx:
                diag.append(((la.idx, ends[0][0]), (lb.idx, ends[1][0]), True))

    def point_at(li, x):
        ln = lay.lines[li]
        best = None
        for w, (px, py) in pnums:
            if abs(py - ln.y) < 9 * tol and abs(px - x) < 14 * tol:
                d = abs(px - x) + abs(py - ln.y)
                if best is None or d < best[0]:
                    best = (d, w)
        return best[1] if best else ''

    seen = set()
    for (la, xa), (lb, xb), tws in diag:
        if xa > xb:
            (la, xa), (lb, xb) = (lb, xb), (la, xa)
        pa, pb = point_at(la, xa), point_at(lb, xb)
        if not pa or not pb or pa == pb:
            continue
        gear = '-'.join(sorted((pa, pb)))
        if gear in seen:
            continue
        seen.add(gear)
        lay.crossovers.append(Crossover(gear, (la, xa, pa), (lb, xb, pb), tws))
    in_xo = {p for xo in lay.crossovers for p in xo.gear.split('-')}
    for w, (px, py) in pnums:
        if w in in_xo or w in {c.gear for c in lay.crossovers}:
            continue
        ln = nearest_line(px, py, 9 * tol)
        if ln is not None and any(abs(px - j) < 25 * tol for j in joints[ln.idx]):
            lay.crossovers.append(Crossover(w, (ln.idx, px, w), None))
            in_xo.add(w)

    # 6. signals
    circles = [s for s in shapes if s['kind'] == 'LTCurve' and not s['fill'] and len(s['pts']) >= 4
               and 1.5 * tol < s['bbox'][2] - s['bbox'][0] < 8 * tol
               and abs((s['bbox'][2] - s['bbox'][0]) - (s['bbox'][3] - s['bbox'][1])) < tol]
    quads = [s for s in shapes if s['kind'] == 'LTCurve' and len(s['pts']) >= 4      # shunt-signal dots
             and 0.3 * tol < s['bbox'][2] - s['bbox'][0] < 1.6 * tol
             and abs((s['bbox'][2] - s['bbox'][0]) - (s['bbox'][3] - s['bbox'][1])) < 0.5 * tol]
    arrows = [sh for sh in shapes if sh['kind'] == 'LTCurve' and sh['fill'] and len(sh['pts']) >= 3
              and (sh['bbox'][2] - sh['bbox'][0]) < 2 * tol and 1.5 * tol < (sh['bbox'][3] - sh['bbox'][1]) < 6 * tol]
    small = [sh for sh in shapes if (sh['bbox'][2] - sh['bbox'][0]) < 12 * tol and (sh['bbox'][3] - sh['bbox'][1]) < 10 * tol
             and sh['colour'] in ('black', '')]

    def chain(px, hy, side):
        """Symbols joined to a post at its far end (hy), on one side: heads, shunt quadrant, markers."""
        band = [sh for sh in small if abs((sh['bbox'][1] + sh['bbox'][3]) / 2 - hy) < 5 * tol
                and not (sh['kind'] == 'LTLine' and abs(sh['bbox'][0] - px) < 0.3 and abs(sh['bbox'][2] - px) < 0.3)]
        got, edge = [], px
        grown = True
        while grown:
            grown = False
            for sh in band:
                if sh in got:
                    continue
                x0, _, x1, _ = sh['bbox']
                if side > 0 and x1 > edge and x0 <= edge + 1.5 * tol:
                    got.append(sh); edge = max(edge, x1); grown = True
                elif side < 0 and x0 < edge and x1 >= edge - 1.5 * tol:
                    got.append(sh); edge = min(edge, x0); grown = True
        return got

    def summary(items):
        heads = [c for c in items if c in circles]
        dots = [c for c in items if c in quads]
        return heads, dots

    posts = []
    for sh in vlines:
        x0, y0, x1, y1 = sh['bbox']
        x = (x0 + x1) / 2
        for ln in lay.lines:
            if not (ln.x0 - tol <= x <= ln.x1 + tol):
                continue
            up = -1.5 * tol <= y0 - ln.y <= 4.5 * tol and y1 > ln.y + 2 * tol     # post above its line, heads at y1
            down = -1.5 * tol <= ln.y - y1 <= 4.5 * tol and y0 < ln.y - 2 * tol   # post below its line, heads at y0
            if not (up or down):
                continue
            hy = y1 if up else y0
            right, left = summary(chain(x, hy, +1)), summary(chain(x, hy, -1))
            a_lo, a_hi = (ln.y - 2 * tol, ln.y + 8 * tol) if up else (ln.y - 8 * tol, ln.y + 2 * tol)
            arrow = any(abs((a['bbox'][0] + a['bbox'][2]) / 2 - x) < 0.8 * tol and a['bbox'][1] >= a_lo - tol
                        and a['bbox'][3] <= a_hi + tol for a in arrows)
            if not (right[0] or left[0] or right[1] or left[1]):
                continue                     # nothing joined to it: a joint, a marker or a dimension line
            if not arrow and not (right[0] or left[0]) and len(right[1] + left[1]) < 2:
                continue
            posts.append({'x': x, 'line': ln.idx, 'hy': hy, 'right': right, 'left': left})

    def centre(items):
        return (sum((c['bbox'][0] + c['bbox'][2]) / 2 for c in items) / len(items),
                sum((c['bbox'][1] + c['bbox'][3]) / 2 for c in items) / len(items))

    sig_words = [(w.upper(), b) for w, b in words if SIGNAL_RE.match(w)]
    dups: Dict[str, List[Signal]] = {}
    for w, b in sig_words:
        lx, ly = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        shunt = w.upper().startswith('SH')
        best = None
        for po in posts:
            for side in ('right', 'left'):
                heads, dots = po[side]
                items = dots if shunt else heads
                if not items:
                    continue
                cx, cy = centre(items)
                d = math.hypot(cx - lx, cy - ly)
                if d < 25 * tol and (best is None or d < best[0]):
                    best = (d, po, side)
        if best is None:
            lay.warnings.append(f'signal {w}: no post found')
            continue
        _, po, side = best
        px, li = po['x'], po['line']
        faces = '?' if shunt else side
        name, also = _signal_name(w)
        kind = ('Shunt' if name.startswith('SH') else 'Calling-on' if name.startswith('CO') else
                'Distant' if name in ('DD', 'UD') else 'Gate signal' if name.startswith('GS') else 'Main')
        if name in lay.signals:
            dups.setdefault(name, [lay.signals[name]]).append(Signal(name, w, kind, li, px, faces, also=also))
            continue
        lay.signals[name] = Signal(name, w, kind, li, px, faces, also=also)
    # calling-on signals on the post of a main signal read the same way
    for s in lay.signals.values():
        if s.kind == 'Calling-on':
            main = lay.signals.get(s.name[2:])
            if main and main.line == s.line and abs(main.x - s.x) < 12 * tol:
                s.faces, s.x = main.faces, main.x
    for s in lay.signals.values():
        _place_signal(lay, s)
    # a name drawn twice (a station distant and a gate distant): keep the one that leads to a home signal
    for name, cands in dups.items():
        def leads_home(sg):
            d = 1 if sg.faces == 'right' else -1
            ahead = [o for o in lay.signals.values() if o.line == sg.line and o.kind == 'Main' and o.faces == sg.faces
                     and (o.x - sg.x) * d > 0]
            return bool(ahead) and min(ahead, key=lambda o: abs(o.x - sg.x)).name not in ('',)
        def dist_to_main(sg):
            d = 1 if sg.faces == 'right' else -1
            ahead = [abs(o.x - sg.x) for o in lay.signals.values() if o.line == sg.line and o.kind == 'Main'
                     and o.faces == sg.faces and (o.x - sg.x) * d > 0]
            return min(ahead) if ahead else 1e9
        for c in cands:
            _place_signal(lay, c)
        best = min(cands, key=dist_to_main)
        lay.signals[name] = best
        lay.warnings.append(f'signal {name} is drawn {len(cands)} times; the one reading towards the home signal is used '
                            '(the others are taken as gate distants)')

    # 7. CH table
    for w, b in words:
        m = CH_RE.match(w)
        if not m:
            continue
        row = sorted([(ww, bb) for ww, bb in words if abs(((bb[1] + bb[3]) / 2) - ((b[1] + b[3]) / 2)) < 1.5 * tol and bb[0] > b[2]],
                     key=lambda wb: wb[1][0])
        nums = []
        for ww, bb in row:
            if bb[0] - b[2] > 40 * tol:
                break
            if ww in ('/', '&'):
                continue
            if CH_RE.match(ww):
                break
            nums += re.findall(r'\d{3}', ww)
            if len(nums) >= 2 or (ww.upper() == 'SPARE'):
                break
        if nums:
            lay.ch_table[int(m.group(1))] = nums[:2]
    seen_pts: Dict[str, int] = {}
    for ch, pts in sorted(lay.ch_table.items()):
        key = '-'.join(pts)
        if key in seen_pts:
            lay.warnings.append(f'CH table: CH{ch} and CH{seen_pts[key]} both name points {"/".join(pts)}')
        seen_pts[key] = ch
    xo_names = {c.gear for c in lay.crossovers}
    named = {'-'.join(sorted(p)) if len(p) > 1 else p[0] for p in lay.ch_table.values()}
    for g in sorted(xo_names - named):
        if lay.ch_table:
            lay.warnings.append(f'CH table does not name points {g}')

    # 8. routes
    lay.routes = _routes(lay)
    t = [w for w, b in words if b[1] > H * 0.8 and len(w) > 2 and w.isalpha()]
    lay.title = ' '.join(t[:3])
    return lay


def _signal_name(label: str) -> Tuple[str, List[str]]:
    u = label.upper()
    if u.startswith('S/SH'):
        n = u[4:]
        return n, ['SH' + n]
    if u.startswith('SH'):
        return u, []
    if u.startswith('S') and u[1:].isdigit():
        return u[1:], []
    if u.startswith('CO'):
        return u, []
    if u.startswith('C') and u[1:].isdigit():
        return 'CO' + u[1:], []
    return u, []


def _place_signal(lay: Layout, s: Signal):
    seq = lay.line_tracks(s.line)
    if not seq:
        return
    # a post is drawn just inside the track behind the signal: the signal stands at the nearest joint
    bounds = sorted({t.x0 for t in seq} | {t.x1 for t in seq})
    xj = min(bounds, key=lambda b: abs(b - s.x))
    i_after = next((i for i, t in enumerate(seq) if t.xc > xj), len(seq))
    if s.faces == 'left':
        ahead = [t.label for t in reversed(seq[:i_after])]
        behind = [t.label for t in seq[i_after:]]
        end_ahead, end_behind = lay.line_ends.get((s.line, 'left'), ''), lay.line_ends.get((s.line, 'right'), '')
    else:
        ahead = [t.label for t in seq[i_after:]]
        behind = [t.label for t in reversed(seq[:i_after])]
        end_ahead, end_behind = lay.line_ends.get((s.line, 'right'), ''), lay.line_ends.get((s.line, 'left'), '')
    s.rear = behind[0] if behind else end_behind
    s.first = ahead[0] if ahead else end_ahead
    s.second = ahead[1] if len(ahead) > 1 else end_ahead


def _routes(lay: Layout) -> List[Route]:
    """Walk from each main / calling-on signal in its direction to the next signal reading the same way."""
    events: Dict[int, List[Tuple[float, str, object]]] = {ln.idx: [] for ln in lay.lines}
    for xo in lay.crossovers:
        li, x, _ = xo.left
        events[li].append((x, 'xo-left', xo))
        if xo.right:
            ri, rx, _ = xo.right
            events[ri].append((rx, 'xo-right', xo))
    for s in lay.signals.values():
        if s.kind in ('Main', 'Calling-on') and s.faces in ('left', 'right'):
            events[s.line].append((s.x, 'signal', s))
    out: List[Route] = []
    # the end of a line behind a signal that reads into the yard is an entry, not an exit
    entries = set()
    for s in lay.signals.values():
        if s.kind in ('Main', 'Calling-on') and s.faces in ('left', 'right'):
            behind = 'left' if s.faces == 'right' else 'right'
            seq = lay.line_tracks(s.line)
            outer = (seq[0] if behind == 'left' else seq[-1]) if seq else None
            if outer is not None and s.rear == outer.label and lay.line_ends.get((s.line, behind), '').startswith('block'):
                entries.add((s.line, behind))
    starts = [s for s in lay.signals.values() if s.kind in ('Main', 'Calling-on') and s.faces in ('left', 'right')]
    starts.sort(key=lambda s: (s.line, s.x))
    for s in starts:
        d = 1 if s.faces == 'right' else -1
        found: List[Tuple[str, List[Tuple[int, float, float]], List[str], List[str]]] = []

        def walk(li, x, legs, nor, rev, depth):
            if depth > 6:
                return
            evs = sorted((e for e in events[li] if (e[0] - x) * d > 0.5), key=lambda e: e[0] * d)
            for ex, kind, obj in evs:
                if kind == 'signal':
                    if obj.faces == s.faces and obj.name != s.name and obj.kind != 'Calling-on':
                        found.append((obj.name, legs + [(li, x, ex)], nor, rev))
                        return
                    continue
                xo = obj
                diverges = (kind == 'xo-left' and d == 1) or (kind == 'xo-right' and d == -1)
                if xo.right is None:
                    nor = nor + [xo.gear]
                    continue
                if diverges:
                    other = xo.right if kind == 'xo-left' else xo.left
                    walk(other[0], other[1], legs + [(li, x, ex)], nor, rev + [xo.gear], depth + 1)
                nor = nor + [xo.gear]
            end = lay.line_ends.get((li, 'right' if d == 1 else 'left'), '')
            # leaving through the end a home signal receives on is only for a route that stays on its line
            # (a single line, where the same end is entry and exit)
            if end.startswith('block') and ((li, 'right' if d == 1 else 'left') not in entries or not legs):
                xe = lay.lines[li].x1 if d == 1 else lay.lines[li].x0
                found.append((end, legs + [(li, x, xe)], nor, rev))

        walk(s.line, s.x, [], [], [], 0)
        berth = {t.label for t in lay.tracks if t.berthing}
        opposite_rear = {o.rear for o in lay.signals.values() if o.kind == 'Main' and o.faces not in (s.faces, '?')
                         and o.rear in berth}
        for to, legs, nor, rev in found:
            seq = [li for li, _, _ in legs]
            if any(seq[i] == seq[j] for i in range(len(seq)) for j in range(i + 2, len(seq))):
                continue          # crosses to another line and back: not a route a selection table would hold
            dest = lay.signals.get(to[1:] if to.startswith('S') else to)
            tracks, before_last = [], []
            for k, (li, xa, xb) in enumerate(legs):
                lo, hi = min(xa, xb), max(xa, xb)
                seq = [t for t in lay.line_tracks(li) if t.x1 > lo + 0.5 and t.x0 < hi - 0.5]
                if d == -1:
                    seq = list(reversed(seq))
                for t in seq:
                    if t.label not in tracks:
                        tracks.append(t.label)
                        if k < len(legs) - 1:
                            before_last.append(t.label)
            passing = [t for t in before_last if not (dest and t == dest.rear)]
            if any(t in opposite_rear for t in passing):
                continue          # runs through a platform line against its starter: not a route
            out.append(Route('', s.name, to if to.startswith('block') else 'S' + to if to[0].isdigit() else to,
                             tracks, sorted(set(nor) - set(rev)), sorted(set(rev))))
    for i, r in enumerate(out, 1):
        r.rid = f'R{i:02d}'
    return out

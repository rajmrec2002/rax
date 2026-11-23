"""
Read a TOC (Selection Table / Table of Control) drawn as a vector PDF.

CAD drawings of a selection table are not "tables" to a PDF library: they
are loose text characters plus the drawn grid lines.  This reader rebuilds
the table from the grid itself:

* Columns: the vertical lines that cross many row lines.  The page border,
  title block and the short lines of the grouped headings ("IN THE ROUTE",
  "POINTS") do not qualify, so no page size, margin or scale is assumed.
* Rows: the horizontal lines that cross the first column (SR NO) from edge
  to edge.  Lines inside a row that leave SR NO uncrossed split a cell, not
  the row, so a route drawn over several sub-rows stays one row.
* Column meaning: read from the header text of each page ("FROM",
  "NORMAL", "TRACK CIRCUITS", "OV SET", ...), not from the column position.
  The first NORMAL / REVERSE / TRACK CIRCUITS are the route's and the next
  ones the overlap's.  Only if no header can be read and the page has the
  usual 22 columns is the standard order assumed, and that is reported.
* Text written in any direction (upright, 90 or 270 degrees) is put back in
  reading order; characters drawn twice for bold (common in CAD output) are
  kept once.
* A page whose header cannot be read but whose columns match the pages
  before is read with the same columns.  Pages with no table (cover, notes)
  are skipped and listed.  A row with no SR NO / FROM / TO / route button
  (continued at the top of the next page) is joined to the row before.

Everything that was assumed, joined, skipped or could not be mapped is
listed in `SelectionTable.warnings`, and written to the CHECK sheet when the
table is saved as Excel, so the result can be checked against the drawing.

    table = read_selection_table('UJN_TOC.pdf', pages='2-61')
    toc = to_toc_dataframe(table)            # columns FROM, TO, GN, UN, RT-PT-N ...
    write_selection_xlsx(table, 'UJN_TOC.xlsx')
"""

import logging
import math
import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import pandas as pd

logger = logging.getLogger(__name__)

# Output columns, in the order of the usual selection table
FIELDS: List[Tuple[str, str]] = [
    ('SRNO', 'SR NO'),
    ('SIGRTE', 'SIG RTE'),
    ('FROM', 'FROM'),
    ('TO', 'TO'),
    ('GN', 'PUSH BUTTON SIG'),
    ('UN', 'PUSH BUTTON RTE'),
    ('RT-PT-N', 'ROUTE POINTS NORMAL'),
    ('RT-PT-R', 'ROUTE POINTS REVERSE'),
    ('RT-TC', 'ROUTE TRACK CIRCUITS'),
    ('OV-SET', 'OV SET'),
    ('OV-PT-N', 'OVERLAP POINTS NORMAL'),
    ('OV-PT-R', 'OVERLAP POINTS REVERSE'),
    ('OV-TC', 'OVERLAP TRACK CIRCUITS'),
    ('ISO', 'ISOLATION PT'),
    ('ISO-TC', 'ISOLATION TC'),
    ('CH', 'CRANK HANDLE'),
    ('YR', 'GATE/SDG'),
    ('AL', 'APPROACH LOCK'),
    ('HG', 'Y'),
    ('HHG', 'YY'),
    ('DG', 'G'),
    ('REMARKS', 'LOCKED ROUTES AND REMARKS'),
]
LABEL = dict(FIELDS)
DEFAULT_ORDER = [k for k, _ in FIELDS]          # the usual 22-column layout
LIST_COLS = {'RT-PT-N', 'RT-PT-R', 'RT-TC', 'OV-PT-N', 'OV-PT-R', 'OV-TC', 'ISO', 'ISO-TC'}
KEY_COLS = ('SRNO', 'FROM', 'TO', 'UN')         # a row without any of these continues one
_HEADER_WORDS = {'FROM', 'TO', 'NORMAL', 'REVERSE', 'TRACK', 'CIRCUITS', 'OVERLAP',
                 'ISOLATION', 'ROUTE', 'POINTS', 'PUSH', 'BUTTON', 'REMARKS', 'ASPECT',
                 'MOVEMENTS', 'MOVEMENT', 'APPROACH', 'CRANK', 'HANDLE', 'LOCKED', 'SET'}

TOL = 2.0          # points: lines closer than this are the same line


class PdfTocError(ValueError):
    pass


@dataclass
class SelectionTable:
    rows: List[Dict[str, str]]          # one dict per route: field key -> text, plus PAGE
    columns: List[str]                  # field keys found, in drawing order
    mapping: str                        # 'header' or 'default'
    pages_read: List[int] = field(default_factory=list)
    pages_skipped: List[Tuple[int, str]] = field(default_factory=list)
    warnings: List[Tuple[int, str]] = field(default_factory=list)   # (page, text)


# ── geometry ─────────────────────────────────────────────────────────────────
def _page_objects(layout):
    """Characters and axis-parallel line segments of a pdfminer page."""
    from pdfminer.layout import LTChar, LTCurve
    chars, hseg, vseg = [], [], []

    def add(p, q):
        (x0, y0), (x1, y1) = p, q
        if abs(y1 - y0) <= 1.0 and abs(x1 - x0) > 1.0:
            hseg.append(((y0 + y1) / 2, min(x0, x1), max(x0, x1)))
        elif abs(x1 - x0) <= 1.0 and abs(y1 - y0) > 1.0:
            vseg.append(((x0 + x1) / 2, min(y0, y1), max(y0, y1)))

    def walk(obj):
        if isinstance(obj, LTChar):
            if obj.get_text().strip():
                chars.append(obj)
            return
        if isinstance(obj, LTCurve):            # LTLine and LTRect are LTCurves
            x0, y0, x1, y1 = obj.bbox
            if x1 - x0 <= 1.0 or y1 - y0 <= 1.0:
                add((x0, y0), (x1, y1))         # a line, or a thin filled bar
            else:
                pts = list(getattr(obj, 'pts', []) or [])
                if len(pts) == 4 and obj.__class__.__name__ == 'LTRect':
                    pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
                for p, q in zip(pts, pts[1:]):
                    add(p, q)
        if hasattr(obj, '__iter__'):
            for child in obj:
                walk(child)
    walk(layout)
    return chars, hseg, vseg


def _cluster(segs):
    """Group segments by position: [(pos, [(a, b), ...])], ordered by pos."""
    out = []
    for pos, a, b in sorted(segs):
        if out and pos - out[-1][0] <= TOL:
            out[-1][1].append((a, b))
        else:
            out.append([pos, [(a, b)]])
    return [(p, _merge_spans(s)) for p, s in out]


def _merge_spans(spans):
    spans = sorted(spans)
    out = [list(spans[0])]
    for a, b in spans[1:]:
        if a <= out[-1][1] + TOL:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def _covers(spans, a, b, slack=TOL) -> bool:
    return any(s - slack <= a and e + slack >= b for s, e in spans)


def _touches(spans, v, slack=TOL) -> bool:
    return any(s - slack <= v <= e + slack for s, e in spans)


def _grid(hseg, vseg):
    """
    Column x-boundaries and row y-boundaries (top to bottom) of the table,
    or None if the page has no table grid.
    """
    if not hseg or not vseg:
        return None
    hcl, vcl = _cluster(hseg), _cluster(vseg)
    # a column line crosses many row lines; the page border and title block do not
    score = []
    for x, vs in vcl:
        n = sum(1 for y, hs in hcl if _touches(hs, x) and _touches(vs, y))
        score.append(n)
    best = max(score)
    if best < 4:
        return None
    cols = [x for (x, _), n in zip(vcl, score) if n >= max(4, 0.5 * best)]
    if len(cols) < 6:
        return None
    vmap = dict(vcl)
    # row lines: cross the whole first column, between its two boundary lines
    x0, x1 = cols[0], cols[1]
    rows = [y for y, hs in hcl if _covers(hs, x0, x1)
            and _touches(vmap[x0], y) and _touches(vmap[x1], y)]
    if len(rows) < 2:
        return None
    # a page border or frame line running through the table goes on well past
    # its top and bottom; a column line stops at the table frame
    top, bot = max(rows), min(rows)
    inner = [x for x in cols[1:-1]
             if not any(a < bot - 3 * TOL and b > top + 3 * TOL for a, b in vmap[x])]
    return [cols[0]] + inner + [cols[-1]], sorted(rows, reverse=True)


# ── text ─────────────────────────────────────────────────────────────────────
def _orient(ch) -> int:
    a, b = ch.matrix[0], ch.matrix[1]
    ang = math.degrees(math.atan2(b, a)) % 360
    return int(((ang + 45) // 90) % 4) * 90       # 0, 90, 180 or 270


def _frame(ch, o):
    """(u along the text, v across the lines, u_start, u_end) for orientation o."""
    x0, y0, x1, y1 = ch.bbox
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    if o == 0:
        return cx, -cy, x0, x1
    if o == 90:                     # reads bottom to top; next line to the right
        return cy, cx, y0, y1
    if o == 270:                    # reads top to bottom; next line to the left
        return -cy, -cx, -y1, -y0
    return -cx, cy, -x1, -x0        # upside down


def cell_text(chars, sep: str = '\n') -> str:
    """Text of the characters of one cell, in reading order."""
    if not chars:
        return ''
    groups: Dict[int, list] = {}
    for ch in chars:
        groups.setdefault(_orient(ch), []).append(ch)
    parts = []
    for o in sorted(groups, key=lambda k: (k != 0, k)):     # upright text first
        items = []
        for ch in groups[o]:
            u, v, us, ue = _frame(ch, o)
            x0, y0, x1, y1 = ch.bbox
            em = (y1 - y0) if o in (0, 180) else (x1 - x0)       # font size across the line
            items.append((v, u, us, ue, max(em, 1.0), ch.get_text()))
        items.sort()
        lines, cur, cur_v = [], [], None
        for it in items:
            if cur_v is None or abs(it[0] - cur_v) <= 0.5 * it[4]:
                cur.append(it)
                cur_v = it[0] if cur_v is None else cur_v
            else:
                lines.append(cur); cur, cur_v = [it], it[0]
        if cur:
            lines.append(cur)
        texts = []
        for ln in lines:
            ln.sort(key=lambda t: t[1])
            s, prev = '', None
            for v, u, us, ue, size, t in ln:
                if prev is not None:
                    if t == prev[5] and abs(us - prev[2]) < 0.3 * size:
                        continue                    # drawn twice (CAD bold)
                    if us - prev[3] > 0.25 * size:
                        s += ' '
                s += t
                prev = (v, u, us, ue, size, t)
            texts.append(re.sub(r'\s+', ' ', s).strip())
        parts.append(sep.join(t for t in texts if t))
    return sep.join(p for p in parts if p)


def _words(chars) -> List[list]:
    """
    Characters grouped into words (same direction and line, no gap).  A word
    is put in one cell as a whole, so text that runs over a grid line (a
    long point number in a narrow column) is not cut in two.
    """
    out = []
    groups: Dict[int, list] = {}
    for ch in chars:
        groups.setdefault(_orient(ch), []).append(ch)
    for o, chs in groups.items():
        items = []
        for ch in chs:
            u, v, us, ue = _frame(ch, o)
            x0, y0, x1, y1 = ch.bbox
            em = max((y1 - y0) if o in (0, 180) else (x1 - x0), 1.0)
            items.append((v, u, us, ue, em, ch))
        items.sort(key=lambda t: (t[0], t[1]))
        lines, cur, cur_v = [], [], None
        for it in items:
            if cur_v is None or abs(it[0] - cur_v) <= 0.5 * it[4]:
                cur.append(it)
                cur_v = it[0] if cur_v is None else cur_v
            else:
                lines.append(cur); cur, cur_v = [it], it[0]
        if cur:
            lines.append(cur)
        for ln in lines:
            ln.sort(key=lambda t: t[1])
            word, prev_end = [], None
            for v, u, us, ue, em, ch in ln:
                if word and us - prev_end > 0.25 * em:
                    out.append(word); word = []
                word.append(ch)
                prev_end = ue if prev_end is None or not word[:-1] else max(prev_end, ue)
            if word:
                out.append(word)
    return out


def _tokens(text: str) -> List[str]:
    return re.findall(r'[A-Z0-9]+', text.upper())


def _classify(headers: List[str]) -> Tuple[List[Optional[str]], List[str]]:
    """Field key of each column from its header text (None = not recognised)."""
    keys: List[Optional[str]] = []
    notes: List[str] = []
    seen_rt_tc = seen_ov_set = False
    seen_from = False
    for i, h in enumerate(headers):
        t = _tokens(h)
        s = ''.join(t)
        k = None
        if 'REMARKS' in t or 'LOCKED' in t:
            k = 'REMARKS'
        elif 'APPROACH' in t:
            k = 'AL'
        elif 'CRANK' in t:
            k = 'CH'
        elif 'GATE' in t or 'SDG' in t or 'SIDING' in t or 'SIDG' in t:
            k = 'YR'
        elif re.search(r'^(SR|SL|S)NO|SERIAL', s) or t[:2] in (['SR', 'NO'], ['SL', 'NO']):
            k = 'SRNO'
        elif 'FROM' in t:
            k = 'FROM'; seen_from = True
        elif 'TO' in t and seen_from:
            k = 'TO'
        elif 'SIG' in t and 'RTE' in t and not seen_from:
            k = 'SIGRTE'
        elif 'OVSET' in s or ('OV' in t and 'SET' in t) or 'OVERLAPSET' in s or s == 'SET':
            k = 'OV-SET'; seen_ov_set = True
        elif 'NORMAL' in t:
            k = 'OV-PT-N' if (seen_rt_tc or seen_ov_set or 'OVERLAP' in t) else 'RT-PT-N'
        elif 'REVERSE' in t:
            k = 'OV-PT-R' if (seen_rt_tc or seen_ov_set or 'OVERLAP' in t) else 'RT-PT-R'
        elif 'TRACK' in t or 'CIRCUITS' in t or 'CIRCUIT' in t:
            k = 'OV-TC' if (seen_rt_tc or seen_ov_set or 'OVERLAP' in t) else 'RT-TC'
            seen_rt_tc = True
        elif 'PT' in t or s.startswith('ISOLATIONPT') or 'POINT' in t:
            k = 'ISO'
        elif 'TC' in t:
            k = 'ISO-TC'
        elif 'YY' in t:
            k = 'HHG'
        elif 'Y' in t:
            k = 'HG'
        elif 'G' in t:
            k = 'DG'
        elif 'SIG' in t or 'SIGNAL' in t and 'ASPECT' not in t:
            k = 'GN'
        elif 'RTE' in t or 'ROUTE' in t:
            k = 'UN'
        if k and k in keys:
            notes.append(f'column {i + 1} ("{h}") looks like {LABEL[k]} again; kept the first')
            k = None
        keys.append(k)
    return keys, notes


def _is_header(cells: List[str]) -> bool:
    """Header words in at least 3 different cells (a remark alone is not a header)."""
    return sum(1 for c in cells if set(_tokens(c)) & _HEADER_WORDS) >= 3


# ── reading ──────────────────────────────────────────────────────────────────
def page_count(path: str) -> int:
    from pdfminer.pdfpage import PDFPage
    with open(path, 'rb') as f:
        return sum(1 for _ in PDFPage.get_pages(f))


def parse_pages(spec: Optional[str], n: int) -> List[int]:
    """'2-61, 63' -> [2, ..., 61, 63] (1-based); blank = all pages."""
    if not spec or not str(spec).strip():
        return list(range(1, n + 1))
    out = []
    for part in re.split(r'[,\s]+', str(spec).strip()):
        if not part:
            continue
        m = re.fullmatch(r'(\d+)(?:-(\d*))?', part)
        if not m:
            raise PdfTocError(f'Pages: cannot read "{part}" (use e.g. 2-61, 63)')
        a = int(m.group(1))
        b = a if m.group(2) is None else (int(m.group(2)) if m.group(2) else n)
        if a < 1 or b < a:
            raise PdfTocError(f'Pages: "{part}" is not a valid range')
        out.extend(p for p in range(a, min(b, n) + 1) if p not in out)
    if not out:
        raise PdfTocError(f'Pages: none of "{spec}" is in the PDF ({n} pages)')
    return out


def _join(key: str, lines: str) -> str:
    if key in LIST_COLS:
        toks = [t for t in re.split(r'[\s,;]+', lines) if t]
        out = []
        for t in toks:              # "109/110 N" -> "109/110N"
            if out and t.upper() in ('N', 'R'):
                out[-1] += t.upper()
            else:
                out.append(t)
        return ', '.join(out)
    if key == 'REMARKS':
        return lines.strip()
    return re.sub(r'\s+', ' ', lines).strip()


def read_selection_table(path: str, pages: Optional[str] = None,
                         progress: Optional[Callable[[int, int], None]] = None
                         ) -> SelectionTable:
    """Read the selection table rows of a TOC PDF (see module notes)."""
    try:
        from pdfminer.high_level import extract_pages
    except ImportError:
        raise PdfTocError('Reading PDF needs pdfminer.six:  pip install pdfminer.six')
    try:
        n = page_count(path)
    except Exception as e:
        raise PdfTocError(f'Cannot open {path} as a PDF ({type(e).__name__}: {e})')
    wanted = parse_pages(pages, n)
    rows: List[Dict[str, str]] = []
    keys_all: List[str] = []
    mapping = None
    layout_keys: Optional[List[Optional[str]]] = None     # last header-mapped columns
    read, skipped, warns = [], [], []

    for i, page in enumerate(extract_pages(path, page_numbers=[p - 1 for p in wanted],
                                           laparams=None)):
        pno = wanted[i]
        if progress:
            progress(i + 1, len(wanted))
        chars, hseg, vseg = _page_objects(page)
        grid = _grid(hseg, vseg)
        if grid is None:
            skipped.append((pno, 'no table grid' if chars else 'empty page'))
            continue
        cols, ys = grid
        # characters of each band, by their centre
        chars.sort(key=lambda c: (c.bbox[1] + c.bbox[3]) / 2)
        cy = [(c.bbox[1] + c.bbox[3]) / 2 for c in chars]
        bands = []
        for top, bot in zip(ys, ys[1:]):
            band = chars[bisect_left(cy, bot):bisect_right(cy, top)]
            cells = [[] for _ in cols[1:]]
            for w in _words(band):
                # the cell where the word starts (vertical words: all one x)
                x = min((c.bbox[0] + c.bbox[2]) / 2 for c in w)
                i = bisect_right(cols, x) - 1
                if 0 <= i < len(cells):
                    cells[i].extend(w)
            bands.append(cells)
        texts = [[cell_text(c) for c in cells] for cells in bands]
        hdr = [j for j, t in enumerate(texts) if _is_header(t)]
        if hdr:
            data_bands = [j for j in range(min(hdr) + 1, len(texts)) if j not in hdr]
            heads = ['\n'.join(texts[j][c] for j in hdr if texts[j][c]) for c in range(len(cols) - 1)]
            keys, notes = _classify(heads)
            found = {k for k in keys if k}
            if not {'FROM', 'TO', 'RT-TC'} <= found:
                if len(keys) == len(DEFAULT_ORDER):
                    warns.append((pno, 'header not understood ('
                                  + ', '.join(sorted(found)) + ' only); used the standard '
                                  '22-column order SR NO … LOCKED ROUTES AND REMARKS'))
                    keys, mapping = list(DEFAULT_ORDER), mapping or 'default'
                else:
                    skipped.append((pno, f'header not understood ({len(keys)} columns)'))
                    continue
            else:
                mapping = mapping or 'header'
                for nt in notes:
                    warns.append((pno, nt))
                for c, (k, h) in enumerate(zip(keys, heads)):
                    if k is None and h.strip():
                        warns.append((pno, f'column {c + 1} "{h.replace(chr(10), " ")}" not '
                                           'recognised: kept in the SELECTION TABLE sheet only'))
            layout_keys = keys
        elif layout_keys is not None and len(layout_keys) == len(cols) - 1:
            data_bands, keys = list(range(len(texts))), layout_keys
            warns.append((pno, 'no header on this page: read with the columns of the page before'))
        elif len(cols) - 1 == len(DEFAULT_ORDER) and any(any(t) for t in texts):
            data_bands, keys = list(range(len(texts))), list(DEFAULT_ORDER)
            mapping = mapping or 'default'
            warns.append((pno, 'no header found: used the standard 22-column order'))
        else:
            skipped.append((pno, f'no header found ({len(cols) - 1} columns)'))
            continue
        read.append(pno)
        for k in keys:
            if k and k not in keys_all:
                keys_all.append(k)
        for t in (texts[j] for j in data_bands):
            row = {k: _join(k, v) for k, v in zip(keys, t) if k}
            row.update({f'X{c + 1}': v for c, (k, v) in enumerate(zip(keys, t)) if not k and v})
            if not any(v for v in row.values()):
                continue
            if rows and not any(row.get(k) for k in KEY_COLS):
                prev = rows[-1]                 # continued from the row before / page before
                for k, v in row.items():
                    if v:
                        sep = ', ' if k in LIST_COLS else ('\n' if k == 'REMARKS' else ' ')
                        prev[k] = (prev.get(k, '') + sep + v).strip(', \n') if prev.get(k) else v
                warns.append((pno, f'a row without SR NO / FROM / TO / route was joined to '
                                   f'SR NO {prev.get("SRNO") or "?"} ({prev.get("FROM", "")} → '
                                   f'{prev.get("TO", "")})'))
                continue
            row['PAGE'] = str(pno)
            rows.append(row)

    if not rows:
        why = '; '.join(f'page {p}: {w}' for p, w in skipped[:8])
        raise PdfTocError(f'No selection table rows found in {path}'
                          + (f' ({why})' if why else ''))
    order = keys_all                    # as drawn
    logger.info('TOC PDF: %d row(s) from %d page(s), %d skipped, columns by %s',
                len(rows), len(read), len(skipped), mapping)
    return SelectionTable(rows, order, mapping or 'header', read, skipped, warns)


# ── outputs ──────────────────────────────────────────────────────────────────
_RE_SIG = re.compile(r'^(?:S|SH|CO|A)?\d+[A-Z]?$', re.IGNORECASE)


def to_toc_dataframe(table: SelectionTable) -> pd.DataFrame:
    """
    The rows as this app's TOC columns (FROM, TO, GN, UN, RT-PT-N … YR, CH,
    HG, HHG, DG), ready for normalize_toc_columns / toc_format.
    """
    from ..core.constants import TOC_EXTRA_COLS, TOC_INPUT_COLS
    out = []
    for r in table.rows:
        d = {c: r.get(c, '') for c in TOC_INPUT_COLS + TOC_EXTRA_COLS}
        frm = re.sub(r'\s+', '', d['FROM'])
        if not d['GN']:
            d['GN'] = frm
        if not d['UN'] and r.get('SIGRTE'):
            # "S3/01D", "S3-01D", "S3 01D": the route part after the signal
            m = re.match(r'^\s*([A-Z]*\d+[A-Z]?)\s*[/\-\s]\s*(\S+)\s*$', r['SIGRTE'], re.I)
            if m and re.sub(r'\D', '', m.group(1)) == re.sub(r'\D', '', frm):
                d['UN'] = m.group(2)
        out.append(d)
    return pd.DataFrame(out, columns=TOC_INPUT_COLS + TOC_EXTRA_COLS)


def check_rows(table: SelectionTable) -> List[Tuple[str, str]]:
    """Rows the app cannot use as they are: (where, problem)."""
    problems = []
    for r in table.rows:
        where = f'page {r.get("PAGE", "?")}, SR NO {r.get("SRNO") or "?"}'
        frm = re.sub(r'\s+', '', r.get('FROM', ''))
        if not frm:
            problems.append((where, 'no FROM signal'))
        elif not _RE_SIG.match(frm):
            problems.append((where, f'FROM "{r.get("FROM")}" is not a signal name'))
        if not r.get('TO'):
            problems.append((where, 'no TO'))
        if not r.get('UN') and not r.get('SIGRTE'):
            problems.append((where, 'no route button (UN): the row will be left out'))
        if not r.get('RT-TC'):
            problems.append((where, 'no route track circuits'))
    return problems


def write_selection_xlsx(table: SelectionTable, path: str, source: str = '') -> str:
    """
    Excel workbook: TOC (this app's columns, first sheet: load it as field
    01), SELECTION TABLE (all columns as drawn, with the PDF page) and CHECK
    (what was assumed, joined, skipped or looks wrong).
    """
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    toc = to_toc_dataframe(table)
    cols = table.columns + sorted({k for r in table.rows for k in r if k.startswith('X')},
                                  key=lambda k: int(k[1:]))
    sel = pd.DataFrame([{**{LABEL.get(k, f'COLUMN {k[1:]}'): r.get(k, '') for k in cols},
                         'PDF PAGE': r.get('PAGE', '')} for r in table.rows])
    check = [('Source', source or ''),
             ('Rows read', str(len(table.rows))),
             ('Pages read', _ranges(table.pages_read)),
             ('Columns found', ', '.join(LABEL[k] for k in table.columns)),
             ('Column meaning', 'from the header text of each page' if table.mapping == 'header'
              else 'ASSUMED standard 22-column order (header not readable): check it')]
    check += [(f'Page {p} skipped', w) for p, w in table.pages_skipped]
    check += [(f'Page {p}', w) for p, w in table.warnings]
    check += [(w, p) for w, p in check_rows(table)]
    chk = pd.DataFrame(check, columns=['ITEM', 'DETAIL'])

    with pd.ExcelWriter(path, engine='openpyxl') as xw:
        toc.to_excel(xw, sheet_name='TOC', index=False)
        sel.to_excel(xw, sheet_name='SELECTION TABLE', index=False)
        chk.to_excel(xw, sheet_name='CHECK', index=False)
        hdr_fill = PatternFill('solid', start_color='D9E1F2', end_color='D9E1F2')
        for name, df in (('TOC', toc), ('SELECTION TABLE', sel), ('CHECK', chk)):
            ws = xw.sheets[name]
            ws.freeze_panes = 'A2'
            for c, col in enumerate(df.columns, start=1):
                cell = ws.cell(1, c)
                cell.font = Font(bold=True)
                cell.fill = hdr_fill
                cell.alignment = Alignment(wrap_text=True, vertical='center', horizontal='center')
                longest = max([len(str(col))] + [max((len(x) for x in str(v).split('\n')), default=0)
                                                  for v in df[col].head(300)])
                ws.column_dimensions[get_column_letter(c)].width = min(max(8, longest + 2), 60)
            for row in ws.iter_rows(min_row=2):
                for cell in row:
                    cell.alignment = Alignment(wrap_text=True, vertical='top')
    return path


def _ranges(nums: Sequence[int]) -> str:
    out, start, prev = [], None, None
    for n in list(nums) + [None]:
        if start is None:
            start = prev = n
        elif n is not None and n == prev + 1:
            prev = n
        else:
            out.append(f'{start}-{prev}' if prev != start else f'{start}')
            start = prev = n
    return ', '.join(x for x in out if x != 'None')


def convert(pdf_path: str, xlsx_path: Optional[str] = None, pages: Optional[str] = None,
            progress: Optional[Callable[[int, int], None]] = None) -> Tuple[str, SelectionTable]:
    """PDF -> Excel (see write_selection_xlsx). Returns (xlsx path, table)."""
    import os
    xlsx_path = xlsx_path or os.path.splitext(pdf_path)[0] + '_TOC.xlsx'
    table = read_selection_table(pdf_path, pages, progress)
    write_selection_xlsx(table, xlsx_path, source=pdf_path)
    return xlsx_path, table


def main(argv=None) -> int:
    """rax-toc-pdf: convert a TOC (selection table) PDF to Excel."""
    import argparse
    import sys
    ap = argparse.ArgumentParser(prog='rax-toc-pdf', description=main.__doc__)
    ap.add_argument('pdf')
    ap.add_argument('-o', '--out', help='Excel file (default: <pdf name>_TOC.xlsx)')
    ap.add_argument('--pages', help='e.g. 2-61 (default: all; pages without a table are skipped)')
    a = ap.parse_args(argv)
    try:
        out, t = convert(a.pdf, a.out, a.pages,
                         lambda i, n: sys.stderr.write(f'\r  page {i}/{n}'))
    except PdfTocError as e:
        print(f'\nError: {e}', file=sys.stderr)
        return 2
    print(f'\n{len(t.rows)} row(s) from page(s) {_ranges(t.pages_read)} -> {out}')
    if t.mapping != 'header':
        print('WARNING: header not readable, standard column order assumed: check the CHECK sheet')
    probs = check_rows(t)
    if t.warnings or t.pages_skipped or probs:
        print(f'{len(t.warnings)} note(s), {len(t.pages_skipped)} page(s) skipped, '
              f'{len(probs)} row problem(s): see the CHECK sheet')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

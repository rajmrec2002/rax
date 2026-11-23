"""Draw selection-table PDFs like CAD output, for testing the PDF reader (needs reportlab)."""
from reportlab.lib.pagesizes import A3, landscape
from reportlab.pdfgen import canvas

# (key, header rows: list of (row, label), rotated?) for the usual 22 columns.
# Grouped headings are given once, on their first column, with a span.
STANDARD = [
    ('SRNO', 20, 'SR NO'), ('SIGRTE', 26, 'SIG RTE'),
    ('FROM', 34, 'FROM'), ('TO', 34, 'TO'),
    ('GN', 34, 'SIG'), ('UN', 34, 'RTE'),
    ('RT-PT-N', 51, 'NORMAL'), ('RT-PT-R', 51, 'REVERSE'), ('RT-TC', 71, 'TRACK CIRCUITS'),
    ('OV-SET', 41, 'OV SET'),
    ('OV-PT-N', 52, 'NORMAL'), ('OV-PT-R', 50, 'REVERSE'), ('OV-TC', 72, 'TRACK CIRCUITS'),
    ('ISO', 57, 'PT'), ('ISO-TC', 57, 'TC'),
    ('CH', 40, 'CRANK HANDLE'), ('YR', 40, 'GATE/SDG'), ('AL', 57, 'APPROACH LOCK'),
    ('HG', 28, 'Y'), ('HHG', 28, 'YY'), ('DG', 28, 'G'),
    ('REMARKS', 212, 'LOCKED ROUTES AND REMARKS'),
]
# group headings: (first key, last key, label, second-level groups)
GROUPS = [('FROM', 'TO', 'MOVEMENTS'), ('GN', 'UN', 'PUSH BUTTON'),
          ('RT-PT-N', 'RT-TC', 'IN THE ROUTE'), ('OV-PT-N', 'OV-TC', 'IN OVERLAP'),
          ('ISO', 'ISO-TC', 'ISOLATION'), ('CH', 'YR', 'CONTROL NORMAL'),
          ('HG', 'DG', 'SIGNAL ASPECT')]
SUBGROUPS = [('RT-PT-N', 'RT-PT-R', 'POINTS'), ('OV-PT-N', 'OV-PT-R', 'POINTS')]
VERTICAL_HEADERS = {'OV-SET', 'AL', 'CH'}         # written bottom to top


def make_pdf(path, rows, columns=STANDARD, pagesize=None, scale=1.0, cover=True,
             repeat_header=True, rows_per_page=None, split_last=False, fake_bold=True,
             rotate_page=False, vertical_cells=(), labels=True):
    """
    rows: dicts by key; a value may contain '\\n' for several lines.
    split_last: continue the last row of each page at the top of the next
    (RT-TC / OV-TC / REMARKS lines only, as CAD does when a row breaks).
    vertical_cells: {(row index, key)} drawn rotated 90 degrees.
    """
    W, H = pagesize or landscape(A3)
    c = canvas.Canvas(path, pagesize=(H, W) if rotate_page else (W, H))
    fs = 7.0 * scale
    lead = 9.0 * scale
    keys = [k for k, _, _ in columns]
    widths = [w * scale for _, w, _ in columns]
    left = 68 * scale
    xs = [left]
    for w in widths:
        xs.append(xs[-1] + w)
    xi = {k: i for i, k in enumerate(keys)}

    def begin_page():
        if rotate_page:
            c.setPageRotation(90)
            c.translate(H, 0)
            c.rotate(90)
        c.setLineWidth(0.6)
        c.rect(20, 20, W - 40, H - 40)                       # page border
        c.setFont('Helvetica-Bold', 10 * scale)
        c.drawString(xs[0], H - 45, 'SELECTION TABLE - STATION TST (NOT TO SCALE)')
        c.setFont('Helvetica', fs)

    def text(x, y, s, vertical=False, bold=False):
        if vertical:
            c.saveState(); c.translate(x, y); c.rotate(90)
            c.drawString(0, 0, s)
            if bold:
                c.drawString(0.25, 0, s)
            c.restoreState()
        else:
            c.drawString(x, y, s)
            if bold:
                c.drawString(x + 0.25, y, s)

    def header(top):
        dcs = c.drawCentredString if labels else (lambda *a, **k: None)
        htext = text if labels else (lambda *a, **k: None)
        rh = 22 * scale
        bot = top - 3 * rh
        c.line(xs[0], top, xs[-1], top)
        c.line(xs[0], bot, xs[-1], bot)
        in_group = {}
        for a, b, label in GROUPS:
            if a in xi and b in xi:
                i0, i1 = xi[a], xi[b] + 1
                c.line(xs[i0], top - rh, xs[i1], top - rh)
                dcs((xs[i0] + xs[i1]) / 2, top - rh + 7 * scale, label)
                for i in range(i0, i1):
                    in_group[i] = 1
        for a, b, label in SUBGROUPS:
            if a in xi and b in xi:
                i0, i1 = xi[a], xi[b] + 1
                c.line(xs[i0], top - 2 * rh, xs[i1], top - 2 * rh)
                dcs((xs[i0] + xs[i1]) / 2, top - 2 * rh + 7 * scale, label)
                for i in range(i0, i1):
                    in_group[i] = 2
        for i, (k, _, label) in enumerate(columns):
            g = in_group.get(i, 0)
            cell_top = top - g * rh if g == 0 else top - (rh if g == 1 else 2 * rh)
            if g == 1 and k not in ('RT-PT-N', 'RT-PT-R', 'OV-PT-N', 'OV-PT-R'):
                cell_top = top - rh
            if k in ('RT-PT-N', 'RT-PT-R', 'OV-PT-N', 'OV-PT-R'):
                cell_top = top - 2 * rh
            cx = (xs[i] + xs[i + 1]) / 2
            if k in VERTICAL_HEADERS and g == 0:
                htext(cx + fs / 3, bot + 4 * scale, label, vertical=True)
            else:
                words = label.split(' ')
                lines = [' '.join(words[:len(words) // 2 or 1]), ' '.join(words[len(words) // 2 or 1:])] \
                    if c.stringWidth(label, 'Helvetica', fs) > widths[i] - 4 else [label]
                y = (cell_top + bot) / 2 + (len(lines) - 1) * lead / 2 - fs / 3
                for ln in lines:
                    if ln:
                        dcs(cx, y, ln)
                    y -= lead
        # column lines: grouped columns start below their heading
        for i, x in enumerate(xs):
            g = min(in_group.get(i - 1, 0), in_group.get(i, 0)) if 0 < i < len(xs) - 1 else 0
            if g and in_group.get(i - 1) and in_group.get(i) and _same_group(keys, i, columns):
                c.line(x, top - g * rh, x, bot)
            else:
                c.line(x, top, x, bot)
        return bot

    def row_height(r):
        n = max(1, *(len(str(r.get(k, '')).split('\n')) for k in keys))
        return n * lead + 6 * scale

    pages = []
    cur = []
    per = rows_per_page or 10 ** 6
    for idx, r in enumerate(rows):
        cur.append((idx, r))
        if len(cur) == per:
            pages.append(cur); cur = []
    if cur:
        pages.append(cur)

    if cover:
        begin_page()
        c.setFont('Helvetica-Bold', 28 * scale)
        c.drawCentredString(W / 2, H / 2, 'TABLE OF CONTROL - STATION TST')
        c.showPage()

    carry = None
    for p_no, prow in enumerate(pages):
        begin_page()
        top = H - 70 * scale
        y = header(top) if (repeat_header or p_no == 0) else top
        if not (repeat_header or p_no == 0):
            c.line(xs[0], y, xs[-1], y)
        body = [(None, carry)] if carry else []
        body += prow
        carry = None
        for n, (idx, r) in enumerate(body):
            r = dict(r)
            if split_last and n == len(body) - 1 and p_no < len(pages) - 1:
                cont = {k: r.pop(k) for k in ('REMARKS',) if r.get(k)}
                tc = str(r.get('RT-TC', '')).split('\n')
                if len(tc) > 1:
                    r['RT-TC'] = '\n'.join(tc[:-1]); cont['RT-TC'] = tc[-1]
                carry = cont or None
            h = row_height(r)
            for (vi, vk) in vertical_cells:
                if vi == idx and r.get(vk):
                    h = max(h, c.stringWidth(str(r[vk]).replace('\n', ' '), 'Helvetica', fs) + 8 * scale)
            for i, k in enumerate(keys):
                lines = str(r.get(k, '')).split('\n')
                if idx is not None and (idx, k) in vertical_cells:
                    text(xs[i] + 4 * scale + fs, y - h + 3 * scale, ' '.join(lines), vertical=True)
                    continue
                ty = y - lead + 1 * scale
                for ln in lines:
                    if ln:
                        text(xs[i] + 2 * scale, ty, ln, bold=fake_bold and k == 'FROM')
                    ty -= lead
            y -= h
            c.line(xs[0], y, xs[-1], y)
        for x in xs:
            c.line(x, top if not (repeat_header or p_no == 0) else top - 66 * scale, x, y)
        c.showPage()
    c.save()
    return path


def _same_group(keys, i, columns):
    a, b = keys[i - 1], keys[i]
    for g0, g1, _ in GROUPS:
        if g0 in keys and g1 in keys:
            span = keys[keys.index(g0):keys.index(g1) + 1]
            if a in span and b in span:
                return True
    return False


ROWS = [
    dict(SRNO='1', SIGRTE='S3/A', FROM='S3', TO='S21', GN='S3', UN='DMABM1', **{
        'RT-PT-N': '101/102', 'RT-TC': '3AT, 3BT, 101T,\nDMAT, DMBT', 'OV-SET': 'M1',
        'OV-PT-N': '113/114', 'OV-TC': '113T', 'HG': 'Y', 'REMARKS': 'S3 DMABM2'}),
    dict(SRNO='2', SIGRTE='S3/B', FROM='S3', TO='S21', GN='S3', UN='DMABM2', **{
        'RT-PT-N': '101/102', 'RT-TC': '3AT, 3BT, 101T,\nDMAT, DMBT', 'OV-SET': 'M2',
        'OV-PT-R': '113/114,\n115/116', 'OV-TC': '113T, 114T,\n115T, 116T', 'HHG': 'YY'}),
    dict(SRNO='3', SIGRTE='S3/C', FROM='S3', TO='S17', GN='S3', UN='JKCL2D', **{
        'RT-PT-N': '105/106', 'RT-PT-R': '101/102,\n103/104',
        'RT-TC': '3AT, 3BT, 101T,\n102T, 103T, 104T,\n105T, JKCL2T,\nJKCL2AT',
        'OV-PT-N': '107/108, 109/110', 'OV-TC': '107/108T, 109T', 'ISO': '121, 111/112',
        'CH': 'CH1', 'AL': '3AT', 'DG': 'G', 'REMARKS': 'S3 JKCL2M\nCO3 JKCL2D'}),
    dict(SRNO='4', SIGRTE='S21/A', FROM='S21', TO='S31', GN='S21', UN='01D', **{
        'RT-PT-N': '113/114,\n117/118', 'RT-PT-R': '123/124',
        'RT-TC': '113T, 118T, 123T,\n124T, 01AT, 01BT', 'OV-PT-N': '139/140', 'OV-TC': '139T',
        'YR': 'G1', 'HG': 'Y', 'REMARKS': 'S21 01M'}),
    dict(SRNO='5', SIGRTE='S30/A', FROM='S30', TO='S12', GN='S30', UN='UMAB', **{
        'RT-PT-N': '115/116,\n113/114,\n109/110', 'RT-PT-R': '123/124,\n117/118',
        'RT-TC': '124T, 123T, 118T,\n117T, 115T, 114T,\n110T, UMAT, UMBT',
        'OV-PT-N': '103/104, 101/102', 'OV-TC': '103T, 102T, 12T', 'HG': 'Y'}),
]

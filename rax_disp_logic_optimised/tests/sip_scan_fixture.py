"""
A made-up station drawn the way a Signal Interlocking Plan is drawn (needs reportlab), for testing the
SIP reader: a chainage strip with rotated text, thick running lines with joints, crossovers, signal
symbols (leader to the line, rear post, heads), a dwarf shunt used as a stop board, route arrows,
and ruled overlap and CH tables.

    line A (top, trains right to left): 11T | 12T | 13T          S4 <- ... <- S2
    line B (trains left to right):      1T | 101T | 3T | 103T | 5T     S1 -> S3 ->
    loop C (dead end on the right):     102T | 6T | 104T              S5 ->   (DSH9: stop board)
    crossovers 101/102 (B to C) and 103/104 (C to B)
"""
from reportlab.pdfgen import canvas

W, H = 2600, 820
XB = 1300                      # station building: chainage 0; 1 pt = 1 m
YA, YB, YC = 520, 440, 360     # line levels (pdf y: up)
LINES = {  # y, x0, x1, joints, tracks [(name, x centre)], right end dead end?
    'A': (YA, 150, 2450, [700, 1900], [('11T', 430), ('12T', 1300), ('13T', 2180)], False),
    'B': (YB, 150, 2450, [650, 950, 1650, 1950], [('1T', 400), ('101T', 800), ('3T', 1300), ('103T', 1800), ('5T', 2200)], False),
    'C': (YC, 900, 1750, [1050, 1550], [('102T', 975), ('6T', 1300), ('104T', 1650)], True),
}
POINTS = {'101': (850, 'B'), '102': (1000, 'C'), '104': (1600, 'C'), '103': (1700, 'B')}
SIGNALS = [  # name, x of the foot (just beside a joint, as drawn on a SIP), line, reads, kind
    ('S1', 645, 'B', 'right', 'main'), ('S3', 1645, 'B', 'right', 'main'), ('S5', 1545, 'C', 'right', 'main'),
    ('S2', 1905, 'A', 'left', 'main'), ('S4', 705, 'A', 'left', 'main'), ('DSH9', 1725, 'C', 'right', 'shunt'),
]
DEAD_END_C = 1750
ARROWS = [('S1 ->LINE No.2', 1100, 'B'), ('S1 ->LINE No.3', 1100, 'C')]


def _strip_items():
    items = [(XB, 'STN.BLDG.')]
    for name, x, *_ in SIGNALS:
        items.append((x, name.replace('DSH9', 'DSH-9')))
    for p, (x, _) in POINTS.items():
        items.append((x, f'PT.{p}'))
    items.append((DEAD_END_C, 'DEAD END'))
    return sorted(items)


def make_sip(path):
    c = canvas.Canvas(path, pagesize=(W, H))
    c.setStrokeColorRGB(0, 0, 0)
    c.setFillColorRGB(0, 0, 0)
    # chainage strip: four rules; values in the band below the second rule; names below the last
    r = [790, 775, 735, 705]
    c.setLineWidth(1.2)
    for y in r:
        c.line(100, y, 2500, y)
    for x, name in _strip_items():
        c.setLineWidth(1)
        c.line(x, r[1], x, r[3] - 60)                       # the tick, down past the last rule
        v = abs(x - XB)
        for text, y0 in ((f'{v:.2f}', r[1] - 36), (name, r[3] - 58)):
            c.saveState()
            c.translate(x - 3, y0)
            c.rotate(90)
            c.setFont('Helvetica-Bold', 9)
            c.drawString(0, 0, text)
            c.restoreState()
    # running lines, joints, track names
    for key, (y, x0, x1, joints, tracks, dead) in LINES.items():
        c.setLineWidth(3)
        c.line(x0, y, x1, y)
        c.setLineWidth(1)
        for j in joints:
            c.line(j, y - 7, j, y + 7)
        if dead:
            c.setLineWidth(2)
            c.line(x1, y - 6, x1, y + 6)
        c.setFont('Helvetica-Bold', 9)
        for name, xc in tracks:
            c.drawCentredString(xc, y + 6, name)
    # crossovers
    c.setLineWidth(1.6)
    for a, b in (('101', '102'), ('104', '103')):
        (xa, la), (xb, lb) = POINTS[a], POINTS[b]
        c.line(xa, LINES[la][0], xb, LINES[lb][0])
    c.setFont('Helvetica-Bold', 8)
    for p, (x, ln) in POINTS.items():
        c.drawCentredString(x, LINES[ln][0] - 14, p)
    # signals: leader from the line, rear post, heads towards the way it reads
    for name, x, ln, reads, kind in SIGNALS:
        y = LINES[ln][0]
        d = 1 if reads == 'right' else -1
        up = reads == 'right'
        ys = y + 20 if up else y - 20                     # centre of the symbol
        c.setLineWidth(0.9)
        c.line(x, y + (2 if up else -2), x, ys)           # leader
        p = c.beginPath()                                  # arrow head on the line
        tip = y + (2 if up else -2)
        p.moveTo(x - 1.6, tip + (5 if up else -5))
        p.lineTo(x + 1.6, tip + (5 if up else -5))
        p.lineTo(x, tip)
        p.close()
        c.drawPath(p, stroke=0, fill=1)
        c.line(x, ys - 5, x, ys + 5)                       # rear post
        if kind == 'main':
            c.circle(x + d * 5, ys, 4, stroke=1, fill=0)
            c.circle(x + d * 13, ys, 4, stroke=1, fill=0)
            c.setFont('Helvetica-Bold', 8)
            c.drawCentredString(x + d * 9, ys + 8, name)
        else:                                               # quadrant: flat side on the post
            c.line(x, ys - 9, x, ys + 9)
            p = c.beginPath()
            p.moveTo(x, ys + 9)
            p.arcTo(x - 9, ys - 9, x + 9, ys + 9, startAng=90, extent=-180 * d)
            p.close()
            c.drawPath(p, stroke=1, fill=0)
            for dy in (-3, 3):
                c.circle(x + d * 4, ys + dy, 1.4, stroke=0, fill=1)
            c.setFont('Helvetica-Bold', 8)
            c.drawString(x + d * 13 - (28 if d < 0 else 0), ys - 3, name)
    c.setFont('Helvetica-Bold', 8)
    for text, x, ln in ARROWS:
        c.drawString(x, LINES[ln][0] - 13, text)
    # tables: overlaps and CH
    def table(x, y, widths, rows, title):
        c.setFont('Helvetica-Bold', 8)
        c.drawString(x, y + 4, title)
        c.setLineWidth(0.8)
        h = 16
        for i, row in enumerate(rows):
            yy = y - (i + 1) * h
            c.line(x, yy + h, x + sum(widths), yy + h)
            xx = x
            for w, cell in zip(widths, row):
                c.drawString(xx + 4, yy + 5, cell)
                xx += w
        yb = y - len(rows) * h
        c.line(x, yb, x + sum(widths), yb)
        xx = x
        for w in [0] + widths:
            xx += w
            c.line(xx, y, xx, yb)
    table(300, 230, [70, 110, 80], [['OV NAME', 'FROM TO', 'LENGTH'], ['OV1 5', 'S5 TO DE', '200.00 m']], 'OVERLAP FOR S1')
    table(800, 230, [50, 70, 40], [['CONTROL', 'POINTS', 'KEY'], ['CH1', '101/102', 'YES'], ['CH2', '103/104', 'YES']], 'DETAILS OF CONTROLS')
    c.setFont('Helvetica-Bold', 14)
    c.drawString(2200, 120, 'STATION TST')
    c.showPage()
    c.save()

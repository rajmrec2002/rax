"""
A made-up station (TST) for testing the S-99 bindings: a mini diagram drawn like CAD output
(needs reportlab) and a contact sheet of its data logger.  No real station's data.

Yard (top to bottom):

    line A  (main, trains to the left)   11T | 12T | 13T          S4 <- ... <- S2
    line B  (main, trains to the right)  1T | 101T | 3T | 103T | 5T     S1 -> S3 ->
    loop C  (loop)                       102T | 6T | 104T              S5 ->
    crossovers 101-102 (B to C) and 103-104 (C to B); CH1 works 101/102, CH2 103/104.

Routes the reader should find:
    S1 -> S3 (101-102 N), S1 -> S5 (101-102 R), S3 -> block (103-104 N), S5 -> block (103-104 R),
    S2 -> S4, S4 -> block.
"""
from reportlab.lib.pagesizes import A3, landscape
from reportlab.pdfgen import canvas

YA, YB, YC = 520, 420, 340
LINES = [  # y, x0, x1, (r, g, b), joints, tracks (label, x of centre)
    (YA, 80, 1110, (0, .7, 0), [200, 900], [('11T', 140), ('12T', 550), ('13T', 1000)]),
    (YB, 80, 1110, (0, .7, 0), [150, 380, 820, 1040], [('1T', 115), ('101T', 265), ('3T', 600), ('103T', 930), ('5T', 1075)]),
    (YC, 320, 870, (0, 0, .8), [420, 780], [('102T', 370), ('6T', 600), ('104T', 825)]),
]
CROSSOVERS = [((300, YB), (340, YC), ('101', 300, YB - 12), ('102', 345, YC - 12)),
              ((850, YC), (890, YB), ('104', 850, YC - 12), ('103', 895, YB - 12))]
SIGNALS = [  # label, x of post, line y, heads to the right (+1) or left (-1)
    ('S1', 152, YB, +1), ('S3', 818, YB, +1), ('S5', 778, YC, +1),
    ('S2', 902, YA, -1), ('S4', 202, YA, -1),
]
CH_TABLE = [('CH1', '101 / 102'), ('CH2', '103 / 104')]

EXPECTED_ROUTES = {
    ('1', 'S3', ('101-102',), ()), ('1', 'S5', (), ('101-102',)), ('3', 'block section', ('103-104',), ()),
    ('5', 'block section', (), ('103-104',)), ('2', 'S4', (), ()), ('4', 'block section', (), ()),
}


def make_sip(path, pagesize=None, strip=False):
    """strip: add a line with a signal but no track circuits (an automatic-section strip)."""
    W, H = pagesize or landscape(A3)
    c = canvas.Canvas(path, pagesize=(W, H))
    c.setStrokeColorRGB(0, 0, 0)
    c.setFont('Helvetica-Bold', 12)
    c.drawString(60, H - 50, 'STATION TST MINI DIAGRAM')
    c.setFont('Helvetica', 7)
    for y, x0, x1, rgb, joints, tracks in LINES:
        c.setFillColorRGB(*rgb)
        c.rect(x0, y - 1.5, x1 - x0, 3, stroke=0, fill=1)          # the line: a filled band
        c.setFillColorRGB(0, 0, 0)
        c.setLineWidth(0.8)
        for x in joints:                                            # insulated joints: short ticks
            c.line(x, y - 5, x, y + 5)
        for label, xc in tracks:                                    # track circuit labels, above the line
            c.drawCentredString(xc, y + 6, label)
    c.setFillColorRGB(0, 0, 0)
    for (xa, ya), (xb, yb), pa, pb in CROSSOVERS:
        c.setLineWidth(1.2)
        c.line(xa, ya, xb, yb)                                      # crossover diagonal
        for num, px, py in (pa, pb):
            c.drawCentredString(px, py, num)                        # point numbers below their line
    c.setLineWidth(0.6)
    for label, x, y, side in SIGNALS:
        top = y + 22
        c.line(x, y + 2, x, top)                                    # post
        p = c.beginPath()                                           # arrow head on the track
        p.moveTo(x - 1.5, y + 9)
        p.lineTo(x + 1.5, y + 9)
        p.lineTo(x, y + 2)
        p.close()
        c.drawPath(p, stroke=0, fill=1)
        for k in (0, 1):                                            # two round heads
            c.circle(x + side * (5 + 9 * k), top, 4, stroke=1, fill=0)
        c.drawCentredString(x + side * 9, top + 8, label)
    if strip:
        y, x = 230, 600
        c.setFillColorRGB(0, .7, 0)
        c.rect(80, y - 1.5, 1030, 3, stroke=0, fill=1)
        c.setFillColorRGB(0, 0, 0)
        c.line(x, y + 2, x, y + 22)
        for k in (0, 1):
            c.circle(x + 5 + 9 * k, y + 22, 4, stroke=1, fill=0)
        c.drawCentredString(x + 9, y + 30, 'S7')
    c.setFont('Helvetica', 8)
    for i, (ch, pts) in enumerate(CH_TABLE):                        # crank handle table
        c.drawString(900, 160 - 14 * i, ch)
        c.drawString(940, 160 - 14 * i, pts)
    c.showPage()
    c.save()


CONTACTS = [  # bit, relay name
    (1, '1 TPR'), (2, '101 TPR'), (3, '3 TPR'), (4, '103 TPR'), (5, '5 TPR'),
    (6, '102 TPR'), (7, '6 TPR'), (8, '104 TPR'), (9, '11 TPR'), (10, '12 TPR'), (11, '13 TPR'),
    (12, '1 HR'), (13, '1 DR'), (14, '1 HECR'), (15, '1 DECR'),
    (16, '3 HR'), (17, '3 HECR'), (18, '5 HR'), (19, '5 HECR'),
    (20, '2 HR'), (21, '2 HECR'), (22, '4 HR'), (23, '4 HECR'),
    (24, '101-102 NWKR'), (25, '101-102 RWKR'), (26, '103-104 NWKR'), (27, '103-104 RWKR'),
    (28, 'TST-ABC UP HADAC VPR1'), (29, 'TST-ABC UP HADAC VPR2'), (30, 'TST-ABC UP HADAC PPR1'),
    (31, 'ABC HADAC PPR2'),          # no UP/DN: joins the ABC UP section
    (32, '1 RR'),                    # suffix nobody knows: ASK
    (33, 'SPARE'), (34, 'SPARE'),
]


def make_contacts(path, location='TST', dl='5'):
    import csv
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['DL NO', 'LOCATION CODE', 'RELAYBIT_NO', 'RELAYBIT_NAME'])
        for bit, name in CONTACTS:
            w.writerow([dl, location, bit, name])
        for bit, name in ((1, '7 TPR'), (2, 'SPARE')):              # a second station on another logger
            w.writerow(['7', 'OTH', bit, name])

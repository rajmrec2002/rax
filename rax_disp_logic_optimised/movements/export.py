"""Outputs of a movements run: chainage file, draft TOC, workbook, clean diagram (SVG), JSON."""

import csv
import html
import json
from collections import Counter
from typing import Dict, List

from .. import __version__
from .model import MAIN_STOP

DRAFT = 'DRAFT – from the SIP / mini diagram, check against the signed selection table'


def _pts(pts, pos=None) -> str:
    return ', '.join(f'{g}{p}' for g, p in pts if pos is None or p == pos)


def write_chainage(path: str, m: Dict) -> int:
    """GR_NO, GR_CH: every signal and point end with a chainage (the dispensation app's chainage file)."""
    rows = []
    for s in m['signals']:
        if s.get('chainage') is not None:
            rows.append((s['name'], s['chainage']))
    for pt in m['points']:
        for e in pt['ends']:
            if e['point'] and e.get('chainage') is not None:
                rows.append(('PT' + e['point'], e['chainage']))
    rows.sort(key=lambda r: r[1])
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['GR_NO', 'GR_CH'])
        w.writerows(rows)
    return len(rows)


def toc_rows(res: Dict) -> List[Dict]:
    """One row per movement and overlap choice, in the dispensation app's TOC columns."""
    rows = []
    n = 0
    for mv in res['movements']:
        for ov in (mv['overlaps'] or [None]):
            n += 1
            to = mv['to'] if not mv['block'] else 'BLOCK'
            rows.append({
                'SR NO': n, 'FROM': mv['frm'], 'TO': to, 'GN': mv['frm'],
                'UN': mv['to'].lstrip('S') if mv['to'][:1] == 'S' and mv['to'][1:].isdigit() else '',
                'RT-PT-N': _pts(mv['points'], 'N'), 'RT-PT-R': _pts(mv['points'], 'R'), 'RT-TC': ', '.join(mv['tracks']),
                'OV-SET': ov['name'] if ov and not ov.get('assumed') else '',
                'OV-PT-N': _pts(ov['points'], 'N') if ov else '', 'OV-PT-R': _pts(ov['points'], 'R') if ov else '',
                'OV-TC': ', '.join(ov['tracks']) if ov else '',
                'ISO': '', 'ISO-TC': '', 'YR': '', 'CH': '', 'HG': '', 'HHG': '', 'DG': '',
                'REMARKS': (DRAFT + '. ' if n == 1 else '') + ('overlap assumed (not in the model). ' if ov and ov.get('assumed') else '')
                + ({'calling-on': 'calling-on', 'shunt': 'shunt'}.get(mv['kind'], '')),
            })
    return rows


def write_toc(path: str, res: Dict):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = 'TOC'
    rows = toc_rows(res)
    head = ['SR NO', 'FROM', 'TO', 'GN', 'UN', 'RT-PT-N', 'RT-PT-R', 'RT-TC', 'OV-SET', 'OV-PT-N', 'OV-PT-R', 'OV-TC',
            'ISO', 'ISO-TC', 'YR', 'CH', 'HG', 'HHG', 'DG', 'REMARKS']
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        ws.append([r[h] for h in head])
    for col, w in zip('ABCDEFGHIJKLMNOPQRST', [6, 8, 10, 8, 6, 22, 18, 40, 9, 18, 14, 22, 6, 6, 6, 6, 5, 5, 5, 60]):
        ws.column_dimensions[col].width = w
    wb.save(path)


def write_workbook(path: str, m: Dict, res: Dict):
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    moves, pairs = res['movements'], res['pairs']
    M = {x['id']: x for x in moves}
    lab = lambda i: f"{M[i]['frm']} → {M[i]['to']}"
    H = PatternFill('solid', fgColor='DDE4EE')
    G = PatternFill('solid', fgColor='C6EFCE')
    R = PatternFill('solid', fgColor='FFC7CE')
    Y = PatternFill('solid', fgColor='FFEB9C')
    X = PatternFill('solid', fgColor='BFBFBF')
    B = Font(bold=True)
    wrap = Alignment(wrap_text=True, vertical='top')
    wb = Workbook()

    def sheet(ws, head, rows, widths):
        ws.append(head)
        for c in ws[1]:
            c.font = B
            c.fill = H
            c.alignment = wrap
        for r in rows:
            ws.append(r)
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w
        for row in ws.iter_rows(min_row=2):
            for c in row:
                c.alignment = wrap
        ws.freeze_panes = 'B2'
        return ws

    cnt = Counter(v[0] for v in pairs.values())
    st = m['station']
    ws = wb.active
    ws.title = 'Summary'
    info = [
        [f"{st.get('name') or 'Station'} – movements and simultaneous movements"],
        ['Not a safety document', 'For planning and checking. The signed selection table and the interlocking rule.'],
        ['Source', st.get('drawing') or ''],
        ['Axis', 'chainage: metres from the centre of the station building, left end negative' if st.get('axis') == 'chainage'
         else 'drawing position (chainage, where known, in the chainage columns)'],
        ['Movements', f"{len(moves)}: " + ', '.join(f'{v} {k}' for k, v in Counter(x['kind'] for x in moves).items())
         + (f"; the drawing states {st['routes_stated']} routes" if st.get('routes_stated') else '')],
        ['Pairs', f"{len(pairs)}: {cnt['SIMULTANEOUS']} simultaneous (two trains), {cnt['CONFLICT']} conflict, "
                  f"{cnt['RUN-THROUGH']} run-through (one train)"],
        ['Most at once', (f"{len(res['sets'][0])} movements; trains and calling-on only: {len(res['sets_trains'][0])}"
                          if res['sets'] and res['sets_trains'] else '-')],
        ['Conflict means', 'same signal post; a point N for one and R for the other (route or overlap); a track circuit in both '
                           'routes; a route over the other\'s overlap; the same overlap; the same block section.'],
        [],
        ['Notes'],
    ] + [['', n] for n in res['notes'] + m.get('notes', [])] + [[], ['Questions for the engineer']] + \
        [['', q] for q in m.get('questions', [])] + [[], ['Could not read']] + [['', q] for q in m.get('could_not_read', [])]
    for r in info:
        ws.append(r)
    ws['A1'].font = Font(bold=True, size=14)
    ws.column_dimensions['A'].width = 22
    ws.column_dimensions['B'].width = 130
    for row in ws.iter_rows(min_row=2):
        row[0].font = B
        for c in row:
            c.alignment = wrap

    sheet(wb.create_sheet('Movements'),
          ['No', 'From', 'To', 'Kind', 'Lines', 'Track circuits', 'Points N', 'Points R', 'From (m)', 'To (m)', 'Length (m)',
           'Overlaps', 'Can run with'],
          [[x['id'], x['frm'], x['to'], x['kind'], ' → '.join(x['lines']), ' > '.join(x['tracks']), _pts(x['points'], 'N'),
            _pts(x['points'], 'R'), x['ch_from'], x['ch_to'], x['length'],
            '\n'.join(f"{o['name']}: {' > '.join(o['tracks'])} ({_pts(o['points'])})" + (' [assumed]' if o.get('assumed') else '')
                      for o in x['overlaps']) or '-',
            sum(1 for k, v in pairs.items() if x['id'] in k.split('|') and v[0] == 'SIMULTANEOUS')] for x in moves],
          [6, 8, 22, 10, 16, 46, 22, 18, 9, 9, 9, 50, 9])

    wm = wb.create_sheet('Matrix')
    ids = [x['id'] for x in moves]
    wm.cell(1, 1, 'S simultaneous · S* only with the overlap in the note · C conflict · R run-through').font = B
    thin = Side(style='thin', color='999999')
    for j, i in enumerate(ids):
        c = wm.cell(2, j + 2, f'{i} {lab(i)}')
        c.font = Font(bold=True, size=8)
        c.alignment = Alignment(text_rotation=90, horizontal='center')
        c.fill = H
        c = wm.cell(j + 3, 1, f'{i} {lab(i)}')
        c.font = Font(bold=True, size=9)
        c.fill = H
    for a_i, a in enumerate(ids):
        for b_i, b in enumerate(ids):
            c = wm.cell(a_i + 3, b_i + 2)
            c.border = Border(thin, thin, thin, thin)
            c.alignment = Alignment(horizontal='center')
            if a == b:
                c.fill = X
                continue
            s, why = pairs.get(f'{a}|{b}') or pairs[f'{b}|{a}']
            c.value = s[0] + ('*' if why and s == 'SIMULTANEOUS' else '')
            c.fill = {'S': G, 'C': R, 'R': Y}[s[0]]
            if why:
                c.comment = Comment('; '.join(why), 'rax')
    wm.column_dimensions['A'].width = 30
    for j in range(len(ids)):
        wm.column_dimensions[get_column_letter(j + 2)].width = 4.5
    wm.row_dimensions[2].height = 130
    wm.freeze_panes = 'B3'

    pr = sorted(([s, a, lab(a), b, lab(b), '; '.join(w)] for k, (s, w) in pairs.items() for a, b in [k.split('|')]),
                key=lambda r: ({'SIMULTANEOUS': 0, 'RUN-THROUGH': 1, 'CONFLICT': 2}[r[0]], r[1], r[3]))
    wp = sheet(wb.create_sheet('Pairs'), ['Result', 'A', 'Movement A', 'B', 'Movement B', 'Condition / why'], pr, [14, 6, 26, 6, 26, 90])
    for row in wp.iter_rows(min_row=2):
        row[0].fill = {'SIMULTANEOUS': G, 'CONFLICT': R, 'RUN-THROUGH': Y}[row[0].value]
    wp.auto_filter.ref = f'A1:F{len(pr) + 1}'
    vl = lambda v: f'{lab(v[0])}' + (f' [{v[1]}]' if v[1] else '')
    sheet(wb.create_sheet('Largest sets'), ['Set', 'Movements', 'All of these can run at the same time (overlap in brackets)'],
          [[n + 1, len(c), ' | '.join(vl(v) for v in c)] for n, c in enumerate(res['sets'])], [6, 11, 150])
    sheet(wb.create_sheet('Largest sets - trains'), ['Set', 'Movements', 'Train and calling-on movements that can all run together'],
          [[n + 1, len(c), ' | '.join(vl(v) for v in c)] for n, c in enumerate(res['sets_trains'])], [6, 11, 150])
    gear_rows = [[s['name'], s['kind'], s['line'], s['reads'], 'yes' if s.get('starts_movements') else '', s['at'], s.get('chainage'), s.get('source', '')]
                 for s in sorted(m['signals'], key=lambda s: (s['line'], s['at']))]
    sheet(wb.create_sheet('Signals'), ['Signal', 'Kind', 'Line', 'Reads', 'Starts movements', 'At', 'Chainage (m)', 'Source'],
          gear_rows, [10, 16, 6, 8, 10, 10, 12, 14])
    sheet(wb.create_sheet('Points'), ['Gear', 'Point', 'Line', 'At', 'Chainage (m)', 'TWS'],
          [[pt['gear'], e['point'], e['line'], e['at'], e.get('chainage'), 'yes' if pt.get('tws') else '']
           for pt in m['points'] for e in pt['ends']], [10, 8, 6, 10, 12, 6])
    sheet(wb.create_sheet('Tracks'), ['Line', 'Line name', 'Traffic', 'Track', 'From', 'To'],
          [[ln['id'], ln['name'], ln.get('traffic', ''), t['name'], t['from'], t['to']] for ln in m['lines'] for t in ln['tracks']],
          [6, 26, 8, 10, 10, 10])
    sheet(wb.create_sheet('Chainage'), ['Item', 'Chainage (m)', 'What'],
          [[c['item'], c['chainage'], c['what']] for c in m.get('chainage', [])] +
          [[g['name'], g.get('chainage'), f"{g['type']}: {g.get('note', '')}"] for g in m.get('other_gears', [])], [26, 12, 70])
    wb.save(path)


def write_svg(path: str, m: Dict, res: Dict):
    """A clean diagram: lines at their levels, track circuits, joints, points, signals with chainage."""
    xs = [t[k] for ln in m['lines'] for t in ln['tracks'] for k in ('from', 'to')]
    x0, x1 = min(xs), max(xs)
    W, left, right = 1900.0, 190.0, 190.0
    sx = (W - left - right) / ((x1 - x0) or 1)
    X = lambda v: left + (v - x0) * sx
    gap = 110
    Y = {ln['id']: 120 + i * gap for i, ln in enumerate(m['lines'])}
    H = 120 + gap * len(m['lines']) + 80
    e = html.escape
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W:.0f} {H:.0f}" font-family="Arial, sans-serif" font-size="11">',
           '<rect width="100%" height="100%" fill="white"/>',
           f'<text x="{left}" y="40" font-size="20" font-weight="bold">{e(m["station"].get("name") or "")}</text>',
           f'<text x="{left}" y="62" fill="#555">{e(m["station"].get("drawing") or "")} · '
           f'{"chainage in m from the station building" if m["station"].get("axis") == "chainage" else "positions as drawn"} · {DRAFT}</text>']
    placed: List[tuple] = []

    def label(x, y, text, color='#000', up=True, bold=False):
        w = 6.2 * len(text)
        for k in range(8):
            yy = y - 6 - 13 * k if up else y + 16 + 13 * k
            box = (x - w / 2, yy - 11, x + w / 2, yy + 2)
            if not any(not (box[2] < b[0] or box[0] > b[2] or box[3] < b[1] or box[1] > b[3]) for b in placed):
                break
        placed.append(box)
        fw = ' font-weight="bold"' if bold else ''
        out.append(f'<text x="{x:.1f}" y="{yy:.1f}" text-anchor="middle" fill="{color}"{fw}>{e(text)}</text>')

    for ln in m['lines']:
        y = Y[ln['id']]
        a, b = min(t['from'] for t in ln['tracks']), max(t['to'] for t in ln['tracks'])
        col = '#1a9e1a' if ln.get('kind') == 'main' else '#1f4fd1' if ln.get('kind') == 'loop' else '#333'
        out.append(f'<line x1="{X(a):.1f}" y1="{y}" x2="{X(b):.1f}" y2="{y}" stroke="{col}" stroke-width="4"/>')
        out.append(f'<text x="8" y="{y + 4}" font-weight="bold">{e(ln["id"])}</text>')
        out.append(f'<text x="8" y="{y + 17}" fill="#555" font-size="9">{e(ln["name"][:26])}</text>')
        for side, xv, anchor in (('left_end', X(a) - 6, 'end'), ('right_end', X(b) + 6, 'start')):
            end = ln[side]
            if end['type'] == 'dead end':
                out.append(f'<line x1="{(X(a) if side == "left_end" else X(b)):.1f}" y1="{y - 8}" x2="{(X(a) if side == "left_end" else X(b)):.1f}" y2="{y + 8}" stroke="#000" stroke-width="3"/>')
            elif end['type'] == 'block':
                out.append(f'<text x="{xv:.1f}" y="{y + 4}" text-anchor="{anchor}" fill="#555" font-size="9">{e(end.get("name") or "block")}</text>')
        for t in ln['tracks']:
            for v in (t['from'], t['to']):
                out.append(f'<line x1="{X(v):.1f}" y1="{y - 6}" x2="{X(v):.1f}" y2="{y + 6}" stroke="#000"/>')
            label(X((t['from'] + t['to']) / 2), y + 20, t['name'], '#333', up=False)
    for pt in m['points']:
        if len(pt['ends']) == 2:
            (a, b) = pt['ends']
            out.append(f'<line x1="{X(a["at"]):.1f}" y1="{Y[a["line"]]}" x2="{X(b["at"]):.1f}" y2="{Y[b["line"]]}" '
                       f'stroke="{"#d22" if pt.get("tws") else "#000"}" stroke-width="2"/>')
        for en in pt['ends']:
            if en['point']:
                txt = en['point'] + (f" {en['chainage']:+g}" if en.get('chainage') is not None else '')
                label(X(en['at']), Y[en['line']] + 34, txt, '#7a3b00', up=False)
    for s in m['signals']:
        y, x = Y[s['line']], X(res['signals'][s['name']]['x'] if s['name'] in res['signals'] else s['at'])
        d = 1 if s['reads'] == 'right' else -1 if s['reads'] == 'left' else 0
        stop = s['kind'] in MAIN_STOP
        col = '#000' if stop else '#8a5a00' if s['kind'] in ('shunt', 'dwarf shunt', 'stop board') else '#777'
        out.append(f'<line x1="{x:.1f}" y1="{y - 2}" x2="{x:.1f}" y2="{y - 26}" stroke="{col}" stroke-width="1.5"/>')
        if s['kind'] == 'stop board':
            out.append(f'<rect x="{x - 7:.1f}" y="{y - 36}" width="14" height="10" fill="#fff" stroke="{col}"/>')
        elif d:
            out.append(f'<line x1="{x:.1f}" y1="{y - 26}" x2="{x + 6 * d:.1f}" y2="{y - 26}" stroke="{col}"/>')
            out.append(f'<circle cx="{x + 11 * d:.1f}" cy="{y - 26}" r="5" fill="{"#fff" if stop else "#f4e3c1"}" stroke="{col}"/>')
        txt = s['name'] + (f" {s['chainage']:+g}" if s.get('chainage') is not None else '')
        label(x + 8 * d, y - 36, txt, '#b00000' if stop else col, up=True, bold=stop)
    out.append(f'<text x="{left}" y="{H - 20}" fill="#555">Main lines green, loops blue, TWS crossovers red; '
               'signals: circle on the side they read towards; stop boards as a square. rax-logic ' + __version__ + '</text>')
    out.append('</svg>')
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(out))


def write_json(path: str, m: Dict, res: Dict):
    out = {'format': 'rax-movements', 'version': 1, 'made_by': f'rax-logic {__version__}', 'model': m,
           'movements': res['movements'], 'pairs': {k: {'result': v[0], 'why': v[1]} for k, v in res['pairs'].items()},
           'largest_sets': res['sets'], 'largest_sets_trains': res['sets_trains'], 'notes': res['notes']}
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(out, f, indent=1, ensure_ascii=False, default=str)

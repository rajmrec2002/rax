"""
Outputs of a binding run:

* <STN>_S99_bindings.xlsx   review workbook: Summary, Bindings, Coverage, Issues, Gears,
                             Tracks, Signals, Routes (engineers fill 'Engineer check')
* <STN>_binding_pack.json   what the fault board loads: bits -> gear/role, layout, routes,
                             coverage and issues, with the source files' checksums
* <STN>_overrides_ASK.csv   the ASK rows, to correct and feed back as the overrides file
"""

import json
import re
from typing import Dict, List

from .. import __version__

PACK_FORMAT = 'rax-s99-binding-pack'
PACK_VERSION = 1
STATUS = ['ARMED', 'ARMED WITH STAND-IN', 'NEEDS DECISION', 'NEEDS LAYOUT', 'NEEDS TRACK LENGTH',
          'MISSING BITS', 'NOT ON LOGGER', 'ZONAL DECISION', 'NOT APPLICABLE']
TYPE_ORDER = ['Signal', 'Point', 'Track Circuit', 'HASSDAC', 'MSDAC', 'Block', 'LC Gate', 'Crank Handle',
              'Route / Timer', 'Station / Panel / Misc', 'Power / IPS / ELD']
SEV = ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW', 'INFO']


def _natkey(s):
    return [int(t) if t.isdigit() else t for t in re.split(r'(\d+)', str(s))]


def write_pack(path: str, run: Dict):
    res, sl = run['bind'], run['layout']
    pack = {
        'format': PACK_FORMAT, 'version': PACK_VERSION, 'made_by': f'rax-logic {__version__}',
        'station': res.station, 'dl': run['dl'], 'built': run['built'], 'sources': run['sources'],
        'bits': [{'dl': b.dl, 'bit': b.bit, 'name': b.relay_name, 'gear': b.gear, 'gear_type': b.gear_type,
                  'role': b.role, 'true_when': b.true_when, 'confidence': b.confidence, 'note': b.note}
                 for b in res.bindings],
        'gears': [{'gear': g.gear, 'type': g.type, 'bits': g.bits, 'sheet_ids': g.sheet_ids, 'note': g.note}
                  for g in res.gears.values()],
        'layout': {
            'source': sl.source,
            'tracks': [dict(zip(['label', 'line', 'left', 'right', 'gear'], r)) for r in sl.track_rows],
            'signals': sl.signals,
            'routes': [dict(zip(['id', 'from', 'to', 'via', 'tracks', 'points_normal', 'points_reverse'], r)) for r in sl.routes],
            'point_tracks': sl.point_tracks,
            'not_on_diagram': sl.not_on_sip,
        },
        'coverage': run['coverage'],
        'issues': run['issues'],
        'warnings': run['warnings'],
    }
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(pack, f, indent=1, ensure_ascii=False)


def write_workbook(path: str, run: Dict):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    res, sl, cov, iss = run['bind'], run['layout'], run['coverage'], run['issues']
    gtype = {g: v.type for g, v in res.gears.items()}
    gkey = lambda g: (TYPE_ORDER.index(gtype[g]) if gtype.get(g) in TYPE_ORDER else 99, _natkey(g))
    head = PatternFill('solid', fgColor='EEF1ED')
    wb = Workbook()

    def sheet(ws, header, rows, widths, wrap=()):
        ws.append(header)
        for c in ws[1]:
            c.fill, c.font = head, Font(bold=True)
        for r in rows:
            ws.append(r)
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w
        for col in wrap:
            for cell in ws[col][1:]:
                cell.alignment = Alignment(wrap_text=True, vertical='top')
        ws.freeze_panes = 'A2'
        return ws

    nb, nc = len(res.bindings) + 1, len(cov) + 1
    ws = wb.active
    ws.title = 'Summary'
    lines = [[f'{res.station} · DL {run["dl"]} · role bindings for the bit-driven fault board'],
             [f'Built {run["built"]} by rax-logic {__version__} from: ' + '; '.join(s['file'] for s in run['sources'])],
             [],
             ['Live contacts', res.live], ['Spare contacts', res.spare],
             ['Binding rows', f'=COUNTA(Bindings!A2:A{nb})']]
    for conf in ('EXACT', 'INFERRED', 'ASK'):
        lines.append([f'  {conf}', f'=COUNTIF(Bindings!E2:E{nb},"{conf}")'])
    lines += [['Checked by engineer (OK or Wrong)', f'=COUNTIF(Bindings!F2:F{nb},"OK")+COUNTIF(Bindings!F2:F{nb},"Wrong")'],
              [], ['Gears', len(res.gears)], ['Gear × S-99 fault pairs', f'=COUNTA(Coverage!A2:A{nc})']]
    for st in STATUS:
        lines.append([f'  {st}', f'=COUNTIF(Coverage!C2:C{nc},"{st}")'])
    lines += [[], ['Routes derived from the mini diagram', len(sl.routes)],
              ['How to check', 'On Bindings, set Engineer check to OK or Wrong for each row, starting with ASK rows; '
                               'where Wrong, write the right role. Feed corrections back through the overrides file. '
                               'On Routes, mark each route once checked against the selection table.']]
    for w in run['warnings'][:30]:
        lines.append(['Reader note', w])
    for l in lines:
        ws.append(l)
    ws['A1'].font = Font(bold=True, size=13)
    ws.column_dimensions['A'].width = 46
    ws.column_dimensions['B'].width = 90
    for row in ws.iter_rows(min_row=2, max_col=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical='top')

    bs = sorted(res.bindings, key=lambda b: (gkey(b.gear), b.bit))
    wsb = sheet(wb.create_sheet('Bindings'),
                ['Gear', 'Role', 'Bit', 'Relay name', 'Confidence', 'Engineer check', 'Correct role (if wrong)', 'True when',
                 'Why / note', 'Gear type', 'Sheet gear ID', 'Sheet function', 'DL'],
                [[b.gear, b.role, b.bit, b.relay_name, b.confidence, None, None, b.true_when, b.note or None,
                  b.gear_type, b.sheet_gear_id or None, b.sheet_function or None, b.dl] for b in bs],
                [16, 18, 6, 32, 11, 14, 18, 9, 60, 20, 24, 12, 6], ['I'])
    dv = DataValidation(type='list', formula1='"OK,Wrong,Check on site"', allow_blank=True)
    wsb.add_data_validation(dv)
    if nb >= 2:
        dv.add(f'F2:F{nb}')
    order: Dict[str, int] = {}
    for c in cov:
        order.setdefault(c['template'], len(order))
    cs = sorted(cov, key=lambda c: (gkey(c['gear']) if c['gear'] in gtype else (99, _natkey(c['gear'])), order[c['template']]))
    sheet(wb.create_sheet('Coverage'), ['Gear', 'Fault', 'Status', 'Missing', 'Uses roles', 'Class', 'Category', 'S-99 template', 'Spec page', 'Note'],
          [[c['gear'], c['fault'], c['status'], c['missing'] or None, c['uses_roles'] or None, c['class'], c['category'],
            c['template'], c['spec_page'] or None, c['note'] or None] for c in cs],
          [16, 44, 22, 30, 30, 11, 12, 18, 11, 50], ['B', 'D', 'J'])
    sheet(wb.create_sheet('Issues'), ['Severity', 'Area', 'Gear', 'Finding', 'Action', 'Ref', 'Status'],
          [[i['severity'], i['area'], i['gear'], i['finding'], i['action'] or None, i['ref'] or None, 'Open']
           for i in sorted(iss, key=lambda i: SEV.index(i['severity']))],
          [11, 16, 18, 60, 46, 16, 10], ['D', 'E'])
    sheet(wb.create_sheet('Gears'), ['Gear', 'Type', 'Bits', 'Roles bound', 'Sheet gear IDs', 'Note'],
          [[g.gear, g.type, g.bits, ', '.join(sorted({b.role for b in res.bindings if b.gear == g.gear})),
            ', '.join(g.sheet_ids) or None, g.note or None] for g in sorted(res.gears.values(), key=lambda g: gkey(g.gear))],
          [18, 22, 6, 60, 40, 46], ['D', 'E', 'F'])
    sheet(wb.create_sheet('Tracks'), ['Track', 'Line', 'Left neighbour', 'Right neighbour', 'Track gear'],
          sl.track_rows + [[t, 'not on mini diagram', None, None, t] for t in sl.not_on_sip['tracks']],
          [12, 28, 22, 22, 18])
    rows = []
    for n, v in sl.signals.items():
        rts = [r[0] for r in sl.routes if r[1] == n]
        rows.append([('S' + n) if n[:1].isdigit() else n, v['kind'], v['line'], v['faces'], v['rear'], v['first'], v['second'],
                     ', '.join(rts) or None, v.get('block'), 'direction not drawn; confirm on site' if v.get('inferred') else None])
    rows += [[('S' + s) if s[:1].isdigit() else s, 'not on mini diagram'] + [None] * 8 for s in sl.not_on_sip['signals']]
    sheet(wb.create_sheet('Signals'), ['Signal', 'Kind', 'Line', 'Reads for trains going', 'Track in rear', 'First controlling track',
                                        'Second track', 'Routes', 'Block section ahead', 'Note'],
          rows, [9, 17, 26, 14, 20, 20, 20, 20, 22, 34])
    wsr = sheet(wb.create_sheet('Routes'), ['Route', 'From signal', 'To', 'Route track circuits', 'Points normal', 'Points reverse',
                                            'Source', 'Checked against selection table'],
                [[rid, ('S' + frm) if frm[:1].isdigit() else frm, to, ', '.join(trs), ', '.join(pn) or None, ', '.join(pr) or None,
                  sl.source + ' (derived)', None] for rid, frm, to, via, trs, pn, pr in sl.routes],
                [7, 11, 18, 56, 30, 22, 30, 18], ['D'])
    dv2 = DataValidation(type='list', formula1='"Yes,Differs,Not in selection table"', allow_blank=True)
    wsr.add_data_validation(dv2)
    if sl.routes:
        dv2.add(f'H2:H{len(sl.routes) + 1}')
    wb.save(path)


def summary(run: Dict) -> Dict:
    res = run['bind']
    conf: Dict[str, int] = {}
    for b in res.bindings:
        conf[b.confidence] = conf.get(b.confidence, 0) + 1
    st: Dict[str, int] = {}
    for c in run['coverage']:
        st[c['status']] = st.get(c['status'], 0) + 1
    return {'station': res.station, 'dl': run['dl'], 'live': res.live, 'spare': res.spare,
            'bindings': len(res.bindings), 'confidence': conf, 'gears': len(res.gears),
            'coverage': len(run['coverage']), 'status': st, 'routes': len(run['layout'].routes),
            'issues': len(run['issues']), 'warnings': run['warnings'], 'files': run.get('files', [])}


def rows_to_csv(rows: List[List], path: str):
    import csv
    with open(path, 'w', newline='', encoding='utf-8') as f:
        csv.writer(f).writerows(rows)

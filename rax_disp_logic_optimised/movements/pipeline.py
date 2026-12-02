"""One movements run: station model (from a mini diagram, a model JSON or a SIP) -> outputs."""

import os
import re
from collections import Counter
from typing import Dict, Optional

from . import model as M
from .analyse import analyse
from .export import write_chainage, write_json, write_svg, write_toc, write_workbook


def safe(s: str) -> str:
    return re.sub(r'[^A-Za-z0-9_.-]+', '_', s or '').strip('_') or 'STN'


def build_model(model_json: Optional[str] = None, mini_pdf: Optional[str] = None, page: int = 1,
                sip_pdf: Optional[str] = None, chainage: Optional[str] = None, station: str = '',
                progress=None, check_path: Optional[str] = None) -> Dict:
    if model_json:
        m = M.load(model_json)
        if chainage:
            from .from_mini import add_chainage
            add_chainage(m, chainage)
    elif mini_pdf:
        from .from_mini import from_mini_pdf
        m = from_mini_pdf(mini_pdf, page=page, station=station, chainage=chainage)
    elif sip_pdf:
        from .sip_scan import read_sip
        m = read_sip(sip_pdf, page=page, station=station, progress=progress, check_path=check_path)
        if chainage:
            from .from_mini import add_chainage
            add_chainage(m, chainage)
    else:
        raise ValueError('Give a station model JSON, a mini diagram PDF, or a SIP PDF')
    if station:
        m['station']['name'] = station
    return m


def run(out_dir: str, model_json: Optional[str] = None, mini_pdf: Optional[str] = None, page: int = 1,
        sip_pdf: Optional[str] = None, chainage: Optional[str] = None, station: str = '',
        progress=None) -> Dict:
    say = progress or (lambda s: None)
    os.makedirs(out_dir, exist_ok=True)
    say('Building the station model')
    check = os.path.join(out_dir, '_sip_check.png') if sip_pdf else None
    m = build_model(model_json, mini_pdf, page, sip_pdf, chainage, station, progress, check)
    stem = safe(m['station'].get('name') or station or 'STN')
    files = []
    if check and os.path.exists(check):
        os.replace(check, os.path.join(out_dir, f'{stem}_SIP_check.png'))
        files.append(f'{stem}_SIP_check.png')
    p = os.path.join(out_dir, f'{stem}_model.json')
    M.save(m, p)
    files.append(os.path.basename(p))
    problems = M.validate(m)
    summary = {'station': m['station'].get('name', ''), 'files': files, 'questions': m.get('questions', []),
               'could_not_read': m.get('could_not_read', []), 'problems': problems}
    if problems:
        summary['notes'] = ['The station model has problems; correct them in the model JSON and run again with it.']
        return summary
    say('Working out movements and simultaneous movements')
    res = analyse(m)
    say('Writing the outputs')
    for name, fn in ((f'{stem}_movements.xlsx', lambda p: write_workbook(p, m, res)),
                     (f'{stem}_draft_TOC.xlsx', lambda p: write_toc(p, res)),
                     (f'{stem}_diagram.svg', lambda p: write_svg(p, m, res)),
                     (f'{stem}_results.json', lambda p: write_json(p, m, res))):
        fn(os.path.join(out_dir, name))
        files.append(name)
    p = os.path.join(out_dir, f'{stem}_CH.csv')
    if write_chainage(p, m):
        files.append(os.path.basename(p))
    else:
        os.remove(p)
    cnt = Counter(v[0] for v in res['pairs'].values())
    summary.update({
        'movements': len(res['movements']), 'kinds': dict(Counter(x['kind'] for x in res['movements'])),
        'routes_stated': m['station'].get('routes_stated'),
        'pairs': len(res['pairs']), 'simultaneous': cnt['SIMULTANEOUS'], 'conflict': cnt['CONFLICT'], 'run_through': cnt['RUN-THROUGH'],
        'largest_set': len(res['sets'][0]) if res['sets'] else 0,
        'largest_set_trains': len(res['sets_trains'][0]) if res['sets_trains'] else 0,
        'example_set': [f"{next(x for x in res['movements'] if x['id'] == i)['frm']}→{next(x for x in res['movements'] if x['id'] == i)['to']}"
                        + (f' [{o}]' if o else '') for i, o in (res['sets'][0] if res['sets'] else [])],
        'notes': res['notes'], 'files': files,
    })
    return summary

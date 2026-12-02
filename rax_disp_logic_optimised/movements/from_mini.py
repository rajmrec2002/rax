"""Station model from a vector mini diagram (the reader in bindings/sip.py), plus a chainage file."""

import re
from typing import Dict, Optional

from . import model as M


def _gear(xo) -> str:
    nums = [p for p in xo.gear.split('-') if p]
    return '/'.join(sorted(nums, key=lambda n: (len(n), n)))


def _sig_name(name: str) -> str:
    return 'S' + name if name.isdigit() else name


def from_layout(lay, station: str = '', source: str = '') -> Dict:
    m = M.empty(station or getattr(lay, 'title', '') or '', axis='drawing')
    m['station']['drawing'] = source
    lid = lambda i: f'L{i + 1}'
    for ln in lay.lines:
        seq = lay.line_tracks(ln.idx)
        ends = {}
        for side in ('left', 'right'):
            txt = lay.line_ends.get((ln.idx, side), '')
            if txt.startswith('block'):
                ends[side] = {'type': 'block', 'name': txt[len('block'):].strip()}
            elif txt == 'dead end':
                ends[side] = {'type': 'dead end', 'name': ''}
            else:
                ends[side] = {'type': 'line end', 'name': ''}
        faces = {s.faces for s in lay.signals.values() if s.line == ln.idx and s.kind == 'Main' and s.faces in ('left', 'right')}
        m['lines'].append({'id': lid(ln.idx), 'name': ln.name.replace(' (from top)', ''), 'kind': 'main' if ln.colour == 'green' else 'loop',
                           'traffic': faces.pop() if len(faces) == 1 else 'both',
                           'left_end': ends['left'], 'right_end': ends['right'],
                           'tracks': [{'name': t.label, 'from': round(t.x0, 2), 'to': round(t.x1, 2)} for t in seq]})
    for xo in lay.crossovers:
        ends = [{'point': xo.left[2], 'line': lid(xo.left[0]), 'at': round(xo.left[1], 2), 'chainage': None}]
        if xo.right:
            ends.append({'point': xo.right[2], 'line': lid(xo.right[0]), 'at': round(xo.right[1], 2), 'chainage': None})
        else:
            m['questions'].append(f'single point {xo.gear}: is it a point (and to where), or a number read by mistake?')
        m['points'].append({'gear': _gear(xo), 'ends': ends, 'tws': bool(xo.tws)})
    for s in lay.signals.values():
        seq = lay.line_tracks(s.line)
        kind = {'Calling-on': 'calling-on', 'Shunt': 'shunt', 'Distant': 'distant', 'Gate signal': 'gate'}.get(s.kind, '')
        if s.kind == 'Main':
            behind = 'left' if s.faces == 'right' else 'right'
            ahead = 'right' if s.faces == 'right' else 'left'
            outer_behind = (seq[0] if behind == 'left' else seq[-1]).label if seq else ''
            later = [o for o in lay.signals.values() if o.line == s.line and o.kind == 'Main' and o.faces == s.faces
                     and (o.x - s.x) * (1 if s.faces == 'right' else -1) > 0]
            if s.rear == outer_behind and lay.line_ends.get((s.line, behind), '').startswith('block'):
                kind = 'home'
            elif not later and lay.line_ends.get((s.line, ahead), '').startswith('block'):
                kind = 'advanced starter'
            else:
                kind = 'starter'
        reads = s.faces if s.faces in ('left', 'right') else 'unknown'
        if reads == 'unknown' and kind not in ('distant', 'gate'):
            m['questions'].append(f'{_sig_name(s.name)}: which way does it read? (and is it a stop board?)')
        m['signals'].append({'name': _sig_name(s.name), 'kind': kind or 'other', 'line': lid(s.line), 'at': round(s.x, 2),
                             'reads': reads, 'starts_movements': kind in M.STARTS, 'chainage': None, 'source': 'mini'})
    for ch, pts in sorted(lay.ch_table.items()):
        m['ch_table'].append({'ch': f'CH{ch}', 'points': list(pts)})
    m['notes'] += list(lay.warnings)
    return m


def add_chainage(m: Dict, path: str) -> int:
    """GR_NO / GR_CH file (the dispensation app's chainage file) -> chainage of signals and point ends."""
    from ..processing.criss_cross import load_chainage
    ch = load_chainage(path)
    val = {str(r.GR_NO).strip().upper(): float(r.GR_CH) for r in ch.itertuples() if r.GR_CH == r.GR_CH}
    n = 0
    for s in m['signals']:
        v = val.get(s['name'].upper())
        if v is not None:
            s['chainage'] = v
            n += 1
    for pt in m['points']:
        for e in pt['ends']:
            v = val.get('PT' + e['point']) if e['point'] else None
            if v is not None:
                e['chainage'] = v
                n += 1
    known = {s['name'].upper() for s in m['signals']} | {'PT' + e['point'] for pt in m['points'] for e in pt['ends']}
    for k, v in sorted(val.items()):
        if k not in known:
            m['other_gears'].append({'name': k, 'type': 'from chainage file', 'chainage': v, 'note': 'not on the diagram'})
    m['chainage'] = [{'item': k, 'chainage': v, 'what': 'chainage file'} for k, v in sorted(val.items(), key=lambda kv: kv[1])]
    return n


def from_mini_pdf(path: str, page: int = 1, station: str = '', chainage: Optional[str] = None) -> Dict:
    from ..bindings.sip import read_sip
    lay = read_sip(path, page=page)
    import os
    m = from_layout(lay, station=station or re.sub(r'[^A-Za-z]+', ' ', getattr(lay, 'title', '')).strip(),
                    source=f'{os.path.basename(path)} p.{page}')
    if chainage:
        add_chainage(m, chainage)
    return m

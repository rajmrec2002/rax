"""
Station model: the layout, gears, chainage and overlaps of one station, in one JSON format.

All three ways in produce this model, and all analysis starts from it:
* a vector mini diagram (from_mini.py) with an optional chainage file;
* a scanned SIP read by Claude (sip_ai.py), when that is switched on;
* a model JSON written or corrected by hand (the model of an earlier run, edited).

Positions: every line, track, point end and signal has an ``at`` value on one left-to-right
axis.  From a SIP this is the signed chainage in metres from the centre of the station
building (the end of the drawing on the left negative); from a mini diagram it is the
drawing's x.  ``chainage`` holds the SIP chainage when known, on the same signed axis.
"""

import json
from typing import Dict, List, Optional

FORMAT, VERSION = 'rax-station-model', 1

SIGNAL_KINDS = ['home', 'routing', 'starter', 'intermediate starter', 'advanced starter', 'calling-on',
                'shunt', 'dwarf shunt', 'stop board', 'distant', 'gate', 'gate distant', 'other']
MAIN_STOP = {'home', 'routing', 'starter', 'intermediate starter', 'advanced starter'}
SHUNT_STOP = MAIN_STOP | {'shunt', 'dwarf shunt', 'stop board'}
STARTS = MAIN_STOP | {'calling-on', 'shunt', 'dwarf shunt'}
END_TYPES = ['block', 'dead end', 'line end', 'shunt limit']

NUM_OR_NULL = {'anyOf': [{'type': 'number'}, {'type': 'null'}]}
_END = {'type': 'object', 'additionalProperties': False, 'required': ['type', 'name'],
        'properties': {'type': {'type': 'string', 'enum': END_TYPES}, 'name': {'type': 'string'}}}

# JSON schema of the model (also used to constrain Claude's answer)
SCHEMA: Dict = {
    'type': 'object', 'additionalProperties': False,
    'required': ['station', 'lines', 'points', 'signals', 'overlaps', 'route_arrows', 'ch_table',
                 'other_gears', 'chainage', 'notes', 'questions', 'could_not_read'],
    'properties': {
        'station': {'type': 'object', 'additionalProperties': False,
                    'required': ['name', 'code', 'drawing', 'building_km', 'km_increases', 'routes_stated',
                                 'left_towards', 'right_towards', 'axis'],
                    'properties': {
                        'name': {'type': 'string'}, 'code': {'type': 'string'}, 'drawing': {'type': 'string'},
                        'building_km': NUM_OR_NULL, 'km_increases': {'type': 'string', 'enum': ['left', 'right', 'unknown']},
                        'routes_stated': {'anyOf': [{'type': 'integer'}, {'type': 'null'}]},
                        'left_towards': {'type': 'string'}, 'right_towards': {'type': 'string'},
                        'axis': {'type': 'string', 'enum': ['chainage', 'drawing']}}},
        'lines': {'type': 'array', 'items': {
            'type': 'object', 'additionalProperties': False,
            'required': ['id', 'name', 'kind', 'traffic', 'left_end', 'right_end', 'tracks'],
            'properties': {
                'id': {'type': 'string'}, 'name': {'type': 'string'},
                'kind': {'type': 'string', 'enum': ['main', 'loop', 'siding', 'other']},
                'traffic': {'type': 'string', 'enum': ['right', 'left', 'both']},
                'left_end': _END, 'right_end': _END,
                'tracks': {'type': 'array', 'items': {
                    'type': 'object', 'additionalProperties': False, 'required': ['name', 'from', 'to'],
                    'properties': {'name': {'type': 'string'}, 'from': {'type': 'number'}, 'to': {'type': 'number'}}}}}}},
        'points': {'type': 'array', 'items': {
            'type': 'object', 'additionalProperties': False, 'required': ['gear', 'ends', 'tws'],
            'properties': {
                'gear': {'type': 'string'}, 'tws': {'type': 'boolean'},
                'ends': {'type': 'array', 'items': {
                    'type': 'object', 'additionalProperties': False, 'required': ['point', 'line', 'at', 'chainage'],
                    'properties': {'point': {'type': 'string'}, 'line': {'type': 'string'}, 'at': {'type': 'number'},
                                   'chainage': NUM_OR_NULL}}}}}},
        'signals': {'type': 'array', 'items': {
            'type': 'object', 'additionalProperties': False,
            'required': ['name', 'kind', 'line', 'at', 'reads', 'starts_movements', 'chainage', 'source'],
            'properties': {
                'name': {'type': 'string'}, 'kind': {'type': 'string', 'enum': SIGNAL_KINDS},
                'line': {'type': 'string'}, 'at': {'type': 'number'},
                'reads': {'type': 'string', 'enum': ['right', 'left', 'unknown']},
                'starts_movements': {'type': 'boolean'}, 'chainage': NUM_OR_NULL, 'source': {'type': 'string'}}}},
        'overlaps': {'type': 'array', 'items': {
            'type': 'object', 'additionalProperties': False,
            'required': ['signal', 'name', 'to', 'length', 'tracks', 'points_normal', 'points_reverse'],
            'properties': {
                'signal': {'type': 'string'}, 'name': {'type': 'string'}, 'to': {'type': 'string'}, 'length': NUM_OR_NULL,
                'tracks': {'type': 'array', 'items': {'type': 'string'}},
                'points_normal': {'type': 'array', 'items': {'type': 'string'}},
                'points_reverse': {'type': 'array', 'items': {'type': 'string'}}}}},
        'route_arrows': {'type': 'array', 'items': {
            'type': 'object', 'additionalProperties': False, 'required': ['line', 'signals'],
            'properties': {'line': {'type': 'string'}, 'signals': {'type': 'array', 'items': {'type': 'string'}}}}},
        'ch_table': {'type': 'array', 'items': {
            'type': 'object', 'additionalProperties': False, 'required': ['ch', 'points'],
            'properties': {'ch': {'type': 'string'}, 'points': {'type': 'array', 'items': {'type': 'string'}}}}},
        'other_gears': {'type': 'array', 'items': {
            'type': 'object', 'additionalProperties': False, 'required': ['name', 'type', 'chainage', 'note'],
            'properties': {'name': {'type': 'string'}, 'type': {'type': 'string'}, 'chainage': NUM_OR_NULL,
                           'note': {'type': 'string'}}}},
        'chainage': {'type': 'array', 'items': {
            'type': 'object', 'additionalProperties': False, 'required': ['item', 'chainage', 'what'],
            'properties': {'item': {'type': 'string'}, 'chainage': {'type': 'number'}, 'what': {'type': 'string'}}}},
        'notes': {'type': 'array', 'items': {'type': 'string'}},
        'questions': {'type': 'array', 'items': {'type': 'string'}},
        'could_not_read': {'type': 'array', 'items': {'type': 'string'}},
    },
}


def empty(name: str = '', axis: str = 'drawing') -> Dict:
    return {'format': FORMAT, 'version': VERSION,
            'station': {'name': name, 'code': '', 'drawing': '', 'building_km': None, 'km_increases': 'unknown',
                        'routes_stated': None, 'left_towards': '', 'right_towards': '', 'axis': axis},
            'lines': [], 'points': [], 'signals': [], 'overlaps': [], 'route_arrows': [], 'ch_table': [],
            'other_gears': [], 'chainage': [], 'notes': [], 'questions': [], 'could_not_read': []}


def load(path: str) -> Dict:
    with open(path, encoding='utf-8') as f:
        m = json.load(f)
    if 'model' in m and 'lines' not in m:           # a full results file: take its model
        m = m['model']
    problems = validate(m)
    if problems:
        raise ValueError('Station model is not usable:\n  ' + '\n  '.join(problems[:20]))
    return m


def save(m: Dict, path: str):
    out = dict(m)
    out.setdefault('format', FORMAT)
    out.setdefault('version', VERSION)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(out, f, indent=1, ensure_ascii=False)


def validate(m: Dict) -> List[str]:
    """Problems that stop the analysis (empty list = usable).  Fills in optional keys."""
    p: List[str] = []
    for k, v in empty().items():
        if k not in m:
            m[k] = v
    lines = {ln.get('id') for ln in m['lines']}
    if not m['lines']:
        p.append('no lines')
    for ln in m['lines']:
        if not ln.get('tracks'):
            p.append(f"line {ln.get('id')}: no track circuits")
        for t in ln.get('tracks', []):
            if t['from'] > t['to']:
                p.append(f"line {ln['id']}: track {t['name']} runs right to left ({t['from']} > {t['to']})")
        for side in ('left_end', 'right_end'):
            ln.setdefault(side, {'type': 'line end', 'name': ''})
        ln.setdefault('traffic', 'both')
    for pt in m['points']:
        if not 1 <= len(pt.get('ends', [])) <= 2:
            p.append(f"points {pt.get('gear')}: needs one or two ends")
        for e in pt.get('ends', []):
            if e.get('line') not in lines:
                p.append(f"points {pt.get('gear')}: line {e.get('line')} is not in the model")
            e.setdefault('chainage', None)
    names = [s.get('name') for s in m['signals']]
    for n in sorted({n for n in names if names.count(n) > 1}):
        p.append(f'signal {n} appears more than once')
    for s in m['signals']:
        if s.get('line') not in lines:
            p.append(f"signal {s.get('name')}: line {s.get('line')} is not in the model")
        if s.get('kind') not in SIGNAL_KINDS:
            p.append(f"signal {s.get('name')}: kind {s.get('kind')!r} is not one of {', '.join(SIGNAL_KINDS)}")
        s.setdefault('chainage', None)
        s.setdefault('source', '')
        s.setdefault('starts_movements', s.get('kind') in STARTS)
    return p


def line_of(m: Dict, lid: str) -> Optional[Dict]:
    return next((ln for ln in m['lines'] if ln['id'] == lid), None)


def gear_of(m: Dict, point: str) -> str:
    """'101' -> '101/102' (the crossover it belongs to)."""
    for pt in m['points']:
        if point in [e['point'] for e in pt['ends']] or point == pt['gear']:
            return pt['gear']
    return point

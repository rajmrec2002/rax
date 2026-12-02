"""
Movements and simultaneous movements from a station model.

Movements: from every signal that starts movements, walk the layout in the direction it reads.
* Train and calling-on movements end at the next main stop signal reading the same way, or
  leave into a block section at a line end where the line's traffic runs that way.
* Shunt movements end at the next stop signal, shunt signal or stop board reading the same way
  (or at a line end marked 'shunt limit').
* A facing point is taken both ways; a trailing point must lie for the line being run on.
  No movement crosses to another line and back, or runs into a dead end.
* Where the model has route arrows for a start signal, a movement onto a line the arrows do not
  name is set aside as 'not on route arrows'.

Pairs: CONFLICT (with reasons), RUN-THROUGH (one train: the second starts where the first ends)
or SIMULTANEOUS (two trains, both set at once).  Overlaps come from the model; a signal with
alternative overlaps (OV1 / OV2) keeps all of them, and a pair is simultaneous when some choice
works (the choice is named when only some work).  The largest sets that can all run together are
found with one overlap choice per movement.
"""

import itertools
from typing import Dict, List, Optional, Tuple

from .model import MAIN_STOP, SHUNT_STOP, line_of

MAX_SET_SEARCH = 400000          # recursion steps for the largest-set search


def _bounds(m: Dict, lid: str) -> List[float]:
    ln = line_of(m, lid)
    return sorted({t['from'] for t in ln['tracks']} | {t['to'] for t in ln['tracks']})


def _span_tracks(m: Dict, lid: str, a: float, b: float, eps: float) -> List[str]:
    lo, hi = min(a, b), max(a, b)
    seq = [t['name'] for t in sorted(line_of(m, lid)['tracks'], key=lambda t: t['from'])
           if t['to'] > lo + eps and t['from'] < hi - eps]
    return seq if a <= b else seq[::-1]


def prepare(m: Dict) -> Dict:
    """Signals snapped to the nearest joint of their line; the scale's tolerance."""
    xs = [t[k] for ln in m['lines'] for t in ln['tracks'] for k in ('from', 'to')]
    span = (max(xs) - min(xs)) if xs else 1.0
    eps = max(span * 1e-4, 1e-6)
    sig = {}
    for s in m['signals']:
        b = _bounds(m, s['line'])
        snap = s['kind'] in MAIN_STOP | SHUNT_STOP | {'calling-on'}     # distant and gate signals stay where they are
        x = min(b, key=lambda v: abs(v - s['at'])) if (b and snap) else s['at']
        sig[s['name']] = dict(s, x=x)
    return {'sig': sig, 'eps': eps}


def movements(m: Dict, prep: Optional[Dict] = None) -> Tuple[List[Dict], List[str]]:
    prep = prep or prepare(m)
    sig, eps = prep['sig'], prep['eps']
    notes: List[str] = []
    arrows: Dict[str, set] = {}
    for a in m.get('route_arrows', []):
        for s in a['signals']:
            arrows.setdefault(s, set()).add(a['line'])
    out: List[Dict] = []
    for s in sorted(sig.values(), key=lambda s: (s['kind'] not in MAIN_STOP and s['kind'] != 'calling-on', s['line'], s['x'])):
        if not s.get('starts_movements') or s['kind'] not in MAIN_STOP | {'calling-on', 'shunt', 'dwarf shunt'}:
            continue
        if s['reads'] not in ('left', 'right'):
            notes.append(f"{s['name']}: direction not known, no movements worked out")
            continue
        shunt = s['kind'] in ('shunt', 'dwarf shunt')
        d = 1 if s['reads'] == 'right' else -1
        found = []

        def walk(lid, x, legs, pts):
            evs = []
            for pt in m['points']:
                ends = pt['ends']
                for i, e in enumerate(ends):
                    if e['line'] != lid or (e['at'] - x) * d <= eps:
                        continue
                    other = ends[1 - i] if len(ends) == 2 else None
                    facing = other is not None and (other['at'] - e['at']) * d > 0
                    evs.append((e['at'], 'pt', (pt, e, other, facing)))
            for o in sig.values():
                if o['line'] == lid and o['reads'] == s['reads'] and o['name'] != s['name'] and (o['x'] - x) * d > eps:
                    if (o['kind'] in SHUNT_STOP) if shunt else (o['kind'] in MAIN_STOP):
                        evs.append((o['x'], 'sig', o))
            evs.sort(key=lambda e: e[0] * d)
            for ex, kind, obj in evs:
                if kind == 'sig':
                    found.append((obj['name'], legs + [(lid, x, ex)], pts, obj))
                    return
                pt, e, other, facing = obj
                if other is None:                       # single point (trap / turnout to a siding)
                    pts = pts + [(pt['gear'], 'N')]
                    continue
                if facing and other['line'] not in [l for l, _, _ in legs] + [lid]:
                    walk(other['line'], other['at'], legs + [(lid, x, ex)], pts + [(pt['gear'], 'R')])
                pts = pts + [(pt['gear'], 'N')]
            ln = line_of(m, lid)
            side = 'right_end' if d == 1 else 'left_end'
            end = ln[side]
            xe = max(t['to'] for t in ln['tracks']) if d == 1 else min(t['from'] for t in ln['tracks'])
            if end['type'] == 'block' and not shunt and ln.get('traffic', 'both') in ('both', s['reads']):
                found.append(('block ' + (end.get('name') or ('right' if d == 1 else 'left')), legs + [(lid, x, xe)], pts, None))
            elif end['type'] == 'shunt limit' and shunt:
                found.append(('shunt limit ' + (end.get('name') or ''), legs + [(lid, x, xe)], pts, None))

        walk(s['line'], s['x'], [], [])
        for to, legs, pts, dest in found:
            trk: List[str] = []
            for lid, a, b in legs:
                for t in _span_tracks(m, lid, a, b, eps):
                    if t not in trk:
                        trk.append(t)
            onto = legs[-1][0]
            mv = {'frm': s['name'], 'to': to, 'kind': 'shunt' if shunt else ('calling-on' if s['kind'] == 'calling-on' else 'train'),
                  'start_kind': s['kind'], 'lines': [l for l, _, _ in legs], 'tracks': trk,
                  'points': sorted(set(pts)), 'dest_kind': dest['kind'] if dest else 'line end',
                  'block': to if to.startswith('block') else '',
                  'ch_from': s.get('chainage'), 'ch_to': dest.get('chainage') if dest else None}
            if mv['ch_from'] is not None and mv['ch_to'] is not None:
                mv['length'] = round(abs(mv['ch_to'] - mv['ch_from']), 1)
            else:
                mv['length'] = None
            if s['name'] in arrows and onto not in arrows[s['name']]:
                notes.append(f"{s['name']} → {to}: onto line {onto}, which the route arrows do not give for {s['name']}; left out")
                continue
            out.append(mv)
    for i, mv in enumerate(out, 1):
        mv['id'] = f'M{i:02d}'
    _overlaps(m, out, sig, notes)
    return out, notes


def _overlaps(m: Dict, moves: List[Dict], sig: Dict, notes: List[str]):
    by_sig: Dict[str, List[Dict]] = {}
    for o in m.get('overlaps', []):
        pts = [(g, 'N') for g in o.get('points_normal', [])] + [(g, 'R') for g in o.get('points_reverse', [])]
        by_sig.setdefault(o['signal'], []).append({'name': o['name'], 'to': o['to'], 'length': o.get('length'),
                                                    'tracks': list(o.get('tracks', [])), 'points': pts, 'assumed': False})
    told = set()
    for mv in moves:
        mv['overlaps'] = []
        if mv['kind'] != 'train' or mv['block']:
            continue
        if mv['to'] in by_sig:
            mv['overlaps'] = by_sig[mv['to']]
        elif mv['start_kind'] in ('home', 'routing'):
            dest = sig.get(mv['to'])
            ov = _first_track_ahead(m, dest) if dest else None
            if ov:
                mv['overlaps'] = [ov]
                if mv['to'] not in told:
                    notes.append(f"{mv['to']}: no overlap in the model; the track just beyond it ({', '.join(ov['tracks'])}) is assumed")
                    told.add(mv['to'])


def _first_track_ahead(m: Dict, s: Dict) -> Optional[Dict]:
    d = 1 if s['reads'] == 'right' else -1
    seq = sorted((t for t in line_of(m, s['line'])['tracks'] if ((t['from'] + t['to']) / 2 - s['x']) * d > 0),
                 key=lambda t: t['from'] * d)
    if not seq:
        return None
    t = seq[0]
    pts = [(pt['gear'], 'N') for pt in m['points'] for e in pt['ends']
           if e['line'] == s['line'] and t['from'] <= e['at'] <= t['to']]
    return {'name': 'assumed', 'to': '', 'length': None, 'tracks': [t['name']], 'points': sorted(set(pts)), 'assumed': True}


def _clash(a: Dict, oa: Optional[Dict], b: Dict, ob: Optional[Dict], same_post: set) -> List[str]:
    why = []
    if a['frm'] == b['frm'] or frozenset((a['frm'], b['frm'])) in same_post:
        why.append(f"same signal post ({a['frm']}/{b['frm']})")
    pa = dict(a['points'] + (oa['points'] if oa else []))
    pb = dict(b['points'] + (ob['points'] if ob else []))
    for g in sorted(set(pa) & set(pb)):
        if pa[g] != pb[g]:
            why.append(f'points {g} {pa[g]} v {pb[g]}')
    ta, tb = set(a['tracks']), set(b['tracks'])
    va, vb = set(oa['tracks'] if oa else []), set(ob['tracks'] if ob else [])
    if ta & tb:
        why.append('route tracks ' + ', '.join(sorted(ta & tb)))
    x = (ta & vb) | (tb & va)
    if x:
        why.append('runs into overlap ' + ', '.join(sorted(x)))
    oo = (va & vb) - x - (ta & tb)
    if oo:
        why.append('same overlap ' + ', '.join(sorted(oo)))
    if a['block'] and a['block'] == b['block']:
        why.append('same block section')
    return why


def same_posts(m: Dict, prep: Dict) -> set:
    """Calling-on signals on the post of a main signal (same line, same place, same direction)."""
    out = set()
    sig = prep['sig']
    for a in sig.values():
        if a['kind'] == 'calling-on':
            for b in sig.values():
                if b['kind'] in MAIN_STOP and b['line'] == a['line'] and b['reads'] == a['reads'] and abs(b['x'] - a['x']) <= prep['eps'] * 10:
                    out.add(frozenset((a['name'], b['name'])))
    return out


def pairs(moves: List[Dict], posts: set) -> Dict[str, Tuple[str, List[str]]]:
    res = {}
    for a, b in itertools.combinations(moves, 2):
        follow = a['to'] == b['frm'] or b['to'] == a['frm']
        key = f"{a['id']}|{b['id']}"
        if follow:
            first, second = (a, b) if a['to'] == b['frm'] else (b, a)
            res[key] = ('RUN-THROUGH', [f"one train: {first['frm']}→{first['to']} then {second['frm']}→{second['to']}"])
            continue
        combos = [(oa, ob, _clash(a, oa, b, ob, posts)) for oa in (a['overlaps'] or [None]) for ob in (b['overlaps'] or [None])]
        good = [(oa, ob) for oa, ob, w in combos if not w]
        if good:
            note = []
            if len(good) < len(combos):
                oa, ob = good[0]
                if oa and len(a['overlaps']) > 1:
                    note.append(f"{a['frm']}→{a['to']} on {oa['name']}")
                if ob and len(b['overlaps']) > 1:
                    note.append(f"{b['frm']}→{b['to']} on {ob['name']}")
            res[key] = ('SIMULTANEOUS', ['only with ' + ' and '.join(note)] if note else [])
        else:
            res[key] = ('CONFLICT', sorted({x for _, _, w in combos for x in w}))
    return res


def largest_sets(moves: List[Dict], posts: set, kinds=None, limit: int = MAX_SET_SEARCH):
    """Largest sets of movements (one overlap choice each) that can all run together.
    Returns (sets, complete) - complete is False when the search was cut short."""
    mv = [x for x in moves if kinds is None or x['kind'] in kinds]
    var = [(x, o) for x in mv for o in (x['overlaps'] or [None])]
    n = len(var)
    adj = [set() for _ in range(n)]
    for i, j in itertools.combinations(range(n), 2):
        (a, oa), (b, ob) = var[i], var[j]
        if a is b or a['to'] == b['frm'] or b['to'] == a['frm']:
            continue
        if not _clash(a, oa, b, ob, posts):
            adj[i].add(j); adj[j].add(i)
    best: List[List[int]] = []
    steps = [0]

    def bk(R, P, X):
        steps[0] += 1
        if steps[0] > limit:
            return
        if not P and not X:
            if not best or len(R) > len(best[0]):
                best.clear()
            if not best or len(R) == len(best[0]):
                best.append(sorted(R))
            return
        if best and len(R) + len(P) < len(best[0]):
            return
        u = max(P | X, key=lambda v: len(adj[v] & P))
        for v in list(P - adj[u]):
            bk(R | {v}, P & adj[v], X & adj[v])
            P = P - {v}
            X = X | {v}

    bk(set(), set(range(n)), set())
    seen, out = set(), []
    for c in best:
        key = tuple(sorted(var[i][0]['id'] for i in c))
        if key in seen:
            continue
        seen.add(key)
        out.append([(var[i][0]['id'], var[i][1]['name'] if var[i][1] else '') for i in c])
    return out, steps[0] <= limit


def analyse(m: Dict) -> Dict:
    prep = prepare(m)
    moves, notes = movements(m, prep)
    posts = same_posts(m, prep)
    pr = pairs(moves, posts)
    sets_all, ok_all = largest_sets(moves, posts)
    sets_tr, ok_tr = largest_sets(moves, posts, kinds={'train', 'calling-on'})
    if not (ok_all and ok_tr):
        notes.append('the search for the largest sets was cut short (a big yard); the sets shown may not be the largest')
    stated = m['station'].get('routes_stated')
    if stated and stated != len(moves):
        notes.append(f'{len(moves)} movements worked out; the drawing states {stated} routes')
    return {'movements': moves, 'pairs': pr, 'sets': sets_all, 'sets_trains': sets_tr, 'notes': notes,
            'signals': prep['sig']}

"""
S-99 coverage: for every gear and every fault template that applies to it, can the rule run from
the logger's bits, and if not, what is missing.  Also the station's layout as the rules need it
(tracks either side, the tracks of each signal and route), joined to the gears of the bindings.

Status words:
  ARMED                 runs from bits today
  ARMED WITH STAND-IN   runs, with one input replaced by another (said in the note)
  NEEDS DECISION        an ASK binding, or an inferred shunt direction, decides it
  NEEDS LAYOUT          the track or signal is not on the mini diagram
  NEEDS TRACK LENGTH    over-speeding needs track lengths
  MISSING BITS          a relay that should be on the logger is not
  NOT ON LOGGER         needs button / route / timer relays the logger does not carry
  ZONAL DECISION        S-99 leaves it to the zonal railway
  NOT APPLICABLE        the rule does not apply to this gear
"""

import collections
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .binder import BindResult
from .sip import Layout
from .templates import TEMPLATES

ECRS = ['RECR', 'HECR', 'DECR', 'HHECR', 'UECR', 'SHECR', 'COECR', 'SH-ONECR']
ECR_REPEATERS = ['DECPR', 'HECPR', 'HHECPR', 'RECPR']
LAYOUT, LENGTH = 'NEEDS LAYOUT', 'NEEDS TRACK LENGTH'


@dataclass
class StationLayout:
    """The mini diagram, in the gear names of the bindings."""
    signals: Dict[str, Dict] = field(default_factory=dict)        # name -> kind, rear, first, second, faces ...
    routes: List[Tuple] = field(default_factory=list)              # (rid, frm, to, via, tracks, normal, reverse)
    neighbours: Dict[str, Tuple[str, str]] = field(default_factory=dict)
    point_tracks: Dict[str, List[str]] = field(default_factory=dict)
    berth: Dict[str, List[str]] = field(default_factory=dict)
    home_adv: Dict[str, str] = field(default_factory=dict)
    reception_points: List[str] = field(default_factory=list)
    track_rows: List[List] = field(default_factory=list)          # for the Tracks sheet
    not_on_sip: Dict[str, List[str]] = field(default_factory=lambda: {'signals': [], 'tracks': []})
    source: str = ''


def _token_set(gear: str) -> List[str]:
    g = gear.upper().rstrip('T') if gear.upper().endswith('T') else gear.upper()
    return [x for x in re.split(r'[_/]', g) if x]


def join_layout(lay: Optional[Layout], res: BindResult, source: str) -> StationLayout:
    st = StationLayout(source=source)
    gears = res.gears
    tracks = [g for g, v in gears.items() if v.type == 'Track Circuit']
    axles = [g for g, v in gears.items() if v.type in ('HASSDAC', 'MSDAC')]
    if lay is None:
        st.not_on_sip['tracks'] = tracks
        st.not_on_sip['signals'] = [g for g, v in gears.items() if v.type == 'Signal']
        return st

    def tpr_gear(label: str) -> str:
        """SIP label -> track gear of the bindings ('01AT' -> '01_01A_01BT', '3/4T' -> '3_4T')."""
        if not label:
            return ''
        if label in gears:
            return label
        alt = label.replace('/', '_')
        if alt in gears:
            return alt
        tok = label.upper()[:-1] if label.upper().endswith('T') else label.upper()
        for g in tracks:
            if tok in _token_set(g) or tok.replace('/', '_') == g.upper().rstrip('T'):
                return g
        return label

    def end_gear(text: str) -> str:
        """'block DN AXT ABC-TST' -> the axle-counter gear of that section, if one matches."""
        if not text.startswith('block'):
            return text
        up = text.upper()
        d = 'UP' if re.search(r'\bUP\b', up) else 'DN' if re.search(r'\bDN\b', up) else ''
        codes = set(re.findall(r'[A-Z]{2,5}', up)) - {'BLOCK', 'AXT', 'UP', 'DN', 'SECTION', res.station.upper()}
        for g in axles:
            parts = g.split()
            if any(c in parts or any(p.startswith(c) for p in parts) for c in codes) and (not d or d in parts):
                return g
        return text

    def ref(label: str) -> str:
        if label.startswith(('block', 'dead end', 'line end')):
            return end_gear(label)
        return tpr_gear(label)

    for t in lay.tracks:
        l, r = lay.neighbours(t.label)
        st.track_rows.append([t.label, lay.lines[t.line].name, ref(l), ref(r), tpr_gear(t.label)])
    by_gear = collections.defaultdict(list)
    for t in lay.tracks:
        by_gear[tpr_gear(t.label)].append(t)
    for g, ts in by_gear.items():
        ts = sorted(ts, key=lambda t: (t.line, t.xc))
        left = lay.neighbours(ts[0].label)[0]
        right = lay.neighbours(ts[-1].label)[1]
        st.neighbours[g] = (ref(left), ref(right))
    for xo in lay.crossovers:
        trs = []
        for end in (xo.left, xo.right):
            if end is None:
                continue
            li, x, _ = end
            t = next((t for t in lay.line_tracks(li) if t.x0 - 0.5 <= x <= t.x1 + 0.5), None)
            if t:
                trs.append(tpr_gear(t.label))
        st.point_tracks[xo.gear] = sorted(set(trs))
    # signal kinds and links
    adv = {r.frm for r in lay.routes if r.to.startswith('block')}
    for s in lay.signals.values():
        kind = s.kind
        if kind == 'Main':
            if s.rear.startswith('block'):
                kind = 'Home'
            elif s.name in adv:
                kind = 'Advanced starter'
            else:
                kind = 'Starter'
        st.signals[s.name] = {'kind': kind, 'line': lay.lines[s.line].name, 'faces': s.faces,
                              'rear': ref(s.rear), 'first': ref(s.first), 'second': ref(s.second),
                              'inferred': s.kind == 'Shunt', 'also': s.also, 'label': s.label}
        for a in s.also:
            st.signals[a] = dict(st.signals[s.name], kind='Shunt', inferred=False, also=[])
    for s in lay.signals.values():
        if s.kind == 'Calling-on':
            main = st.signals.get(s.name[2:])
            if main and main['kind'] == 'Home':
                st.signals[s.name]['rear'] = main['rear']
    homes = [n for n, v in st.signals.items() if v['kind'] == 'Home']
    for r in lay.routes:
        st.routes.append((r.rid, r.frm, r.to if not r.to.startswith('block') else end_gear(r.to) if end_gear(r.to) != r.to else r.to,
                          r.via, [tpr_gear(t) for t in r.tracks], r.normal, r.reverse))
        if r.to.startswith('block') and r.frm in st.signals:
            st.signals[r.frm]['block'] = end_gear(r.to)
    for n, v in st.signals.items():
        if v['kind'] in ('Starter', 'Advanced starter') and v['rear'] and not v['rear'].startswith(('block', 'dead', 'line')):
            st.berth.setdefault(v['rear'], []).append(n)
    for a, v in st.signals.items():
        if v['kind'] != 'Advanced starter':
            continue
        for h in homes:
            if st.signals[h]['faces'] == v['faces']:
                st.home_adv[h] = a
        for rid, frm, to, via, trs, pn, pr in st.routes:
            if to == 'S' + a and frm in st.signals and st.signals[frm]['kind'] == 'Starter' and not pr:
                st.home_adv[frm] = a
    st.reception_points = sorted({p for rid, frm, to, via, trs, pn, pr in st.routes if frm in homes for p in pr})
    sig_gears = [g for g, v in gears.items() if v.type == 'Signal']
    st.not_on_sip['signals'] = [g for g in sig_gears if g not in st.signals and not g.startswith('GS')]
    st.not_on_sip['tracks'] = [g for g in tracks if g not in st.neighbours]
    return st


def coverage(res: BindResult, sl: StationLayout, templates: Optional[Dict] = None):
    """Returns (coverage rows, issues)."""
    T = {k: {'category': v[0], 'name': v[1], 'class': v[2], 'page': v[3]} for k, v in TEMPLATES.items()}
    for k, v in (templates or {}).items():
        T[k] = v
    R = res.roles()
    gears = res.gears
    own = res.station.upper()
    src = f'from {sl.source}; confirm against selection table' if sl.source else ''
    cov: List[Dict] = []

    def c(g, key, status, uses='', missing='', note=''):
        t = T.get(key, {'category': '', 'name': key, 'class': '', 'page': ''})
        cov.append({'gear': g, 'template': key, 'fault': t['name'], 'category': t['category'], 'class': t['class'],
                    'spec_page': t['page'], 'status': status, 'uses_roles': uses, 'missing': missing, 'note': note})

    def direct(g, role, fault, cls, note=''):
        if R[g].get(role):
            cov.append({'gear': g, 'template': 'Direct', 'fault': fault, 'category': 'Direct alarm', 'class': cls,
                        'spec_page': '', 'status': 'ARMED', 'uses_roles': role, 'missing': '', 'note': note})

    def have(g, *roles):
        return [x for x in roles if R[g].get(x)]

    def t_(g):
        if g in gears and gears[g].type == 'Track Circuit':
            return g + ':TPR'
        return g + (':AXTPR' if g in gears else '')

    routes_of = collections.defaultdict(list)
    for r in sl.routes:
        routes_of[r[1]].append(r)

    for s in [g for g, v in gears.items() if v.type == 'Signal']:
        ecr, rep = have(s, *ECRS), have(s, *ECR_REPEATERS)
        sg = sl.signals.get(s)
        is_sh, is_co = s.startswith('SH'), s.startswith('CO')
        inf = bool(sg and sg.get('inferred'))
        c(s, 'Signal|1', 'ARMED' if ecr else ('ARMED WITH STAND-IN' if rep else 'MISSING BITS'), ','.join(ecr or rep),
          '' if ecr or rep else 'any ECR', 'ECR repeater stands in for the ECR' if (rep and not ecr) else '')
        pairs = [('HR', 'HECR'), ('DR', 'DECR'), ('HHR', 'HHECR'), ('COHR', 'COECR'), ('SHHR', 'SHECR')]
        okp = [f'{a}->{b}' for a, b in pairs if R[s].get(a) and R[s].get(b)]
        badp = [f'{b} (for {a})' for a, b in pairs if R[s].get(a) and not R[s].get(b)]
        c(s, 'Signal|2', 'ARMED WITH STAND-IN' if okp else 'MISSING BITS', ','.join(okp), ', '.join(badp) or ('' if okp else 'ECR for each control relay'),
          '"110V signal supply healthy" has no bit; stand-in: inverter/mains alarms all normal' if okp else '')
        c(s, 'Signal|3', 'ARMED WITH STAND-IN' if ecr else 'MISSING BITS', ','.join(ecr), '' if ecr else 'ECRs', 'supply-healthy stand-in')
        c(s, 'Signal|4', 'NOT ON LOGGER', '', 'UCR/U(R)S, GR2, EGGNR' + ('' if R[s].get('LR') else ', LR'),
          'button and route relays are not wired to the logger')
        hd = [p for p in okp if p.startswith(('HR', 'DR'))]
        for k in ('Signal|5', 'Signal|6'):
            c(s, k, 'ARMED' if hd else ('NOT APPLICABLE' if okp else 'MISSING BITS'), ','.join(hd), '' if hd or okp else 'HECR/DECR')
        c(s, 'Signal|7', 'NOT ON LOGGER', '', 'GNR, UNR, EGGNR')
        c(s, 'Signal|8', 'NOT ON LOGGER', 'LR' if R[s].get('LR') else '', 'G(R)LR/ASR/ALSR of each route')
        c(s, 'Signal|17', 'NOT ON LOGGER', '', 'GNR, EGGNR')
        if is_co:
            c(s, 'Signal|18', 'MISSING BITS', ','.join(ecr), 'COJSLR')
        if sg is None:
            for k in ('Signal|9', 'Signal|13', 'Signal|14', 'Signal|19'):
                c(s, k, LAYOUT, ','.join(ecr), 'signal not on the mini diagram', 'confirm whether this signal exists')
            continue
        if sg['kind'] == 'Distant':
            for k in ('Signal|9', 'Signal|13', 'Signal|14', 'Signal|19', 'Signal|16'):
                c(s, k, 'NOT APPLICABLE', '', '', 'distant signal stands in the block section')
        else:
            tr = lambda *ks: ','.join(t_(sg[k]) for k in ks)
            if R[s].get('RECR'):
                c(s, 'Signal|9', 'NEEDS DECISION' if inf else 'ARMED', 'RECR,' + tr('rear', 'first', 'second'), '',
                  f"T1={sg['rear']}, T2={sg['first']}, T3={sg['second']}; {src}" + ('; shunt direction not drawn' if inf else ''))
            else:
                c(s, 'Signal|9', 'NOT APPLICABLE' if (is_sh or is_co) else 'MISSING BITS', '', '' if (is_sh or is_co) else 'RECR',
                  'shunt / calling-on signal has no red ECR' if (is_sh or is_co) else '')
            for k in ('Signal|13', 'Signal|14', 'Signal|19'):
                st = 'NEEDS DECISION' if inf else ('ARMED' if ecr else 'MISSING BITS')
                c(s, k, st, ','.join(ecr) + ',' + tr('rear', 'first') + (',' + t_(sg['second']) if k == 'Signal|13' else ''),
                  '' if ecr else 'ECRs', f"approach={sg['rear']}, first controlling={sg['first']}; {src}" + ('; shunt direction not drawn' if inf else ''))
            if not (is_sh or is_co):
                if sg['kind'] == 'Home':
                    c(s, 'Signal|16', 'ARMED' if ecr else 'MISSING BITS', ','.join(ecr) + ',' + t_(sg['rear']), '', f"approach track {sg['rear']}; time to be set; {src}")
                else:
                    c(s, 'Signal|16', 'NOT APPLICABLE', '', '', 'rule is for home signals only')
        if R[s].get('DR') or R[s].get('DECR'):
            rts = routes_of.get(s, [])
            pts = sorted({p for r in rts for p in r[5] + r[6]})
            c(s, 'Signal|10', 'ARMED' if rts else LAYOUT, ','.join(have(s, 'DR', 'DECR')) + (',RWKR of ' + ','.join(pts) if pts else ''),
              '' if rts else 'routes of this signal', ('routes ' + ', '.join(r[0] for r in rts) + f'; {src}') if rts else '')
            if s in sl.home_adv:
                a = sl.home_adv[s]
                c(s, 'Signal|11', 'ARMED' if R[a].get('RECR') else 'MISSING BITS', ','.join(have(s, 'DR', 'DECR')) + f',{a}:RECR',
                  '' if R[a].get('RECR') else f'{a}RECR', f'advanced starter S{a}; {src}')
            else:
                c(s, 'Signal|11', 'NOT APPLICABLE', '', '', 'rule is for home and main line starter signals')
        if R[s].get('ASCR') and sg.get('block'):
            c(s, 'Signal|12', 'NEEDS DECISION', ','.join(have(s, 'HR', 'DR', 'ASCR')), 'line-clear relay of its block (candidate TGTR)',
              f"S{s} sends trains into {sg['block']}; {src}")

    points = [g for g, v in gears.items() if v.type == 'Point' and re.match(r'^\d{3}(-\d{3})?$', g)]
    for p in points:
        wk = have(p, 'NWKR', 'RWKR'); both = len(wk) == 2
        trg = sl.point_tracks.get(p, [])
        mw = '' if both else ', '.join(sorted({'NWKR', 'RWKR'} - set(wk)))
        st = 'ARMED' if both else 'MISSING BITS'
        c(p, 'Point|1', st if trg else ('MISSING BITS' if not both else LAYOUT), ','.join(wk + [x + ':TPR' for x in trg]), mw or ('' if trg else 'point-zone tracks'))
        c(p, 'Point|2', st, ','.join(wk), mw); c(p, 'Point|3', st, ','.join(wk), mw)
        c(p, 'Point|4', 'ARMED WITH STAND-IN' if both else 'MISSING BITS', ','.join(wk + [x + ':TPR' for x in trg]), mw or 'EWNR',
          'EWNR not wired; stand-in: no emergency point count (EWUYZCNT) during the window')
        c(p, 'Point|5', 'ZONAL DECISION', '', '', 'S-99: "Zonal Railway to decide"')
        nb = sorted({n for x in trg for n in sl.neighbours.get(x, ()) if n} - set(trg))
        c(p, 'Point|6', st if trg else LAYOUT, ','.join(wk + [x + ':TPR' for x in trg] + [t_(x) for x in nb]), mw,
          f'point tracks {", ".join(trg)}; tracks either side {", ".join(nb)}; {src}' if trg else '')
        if p in sl.reception_points:
            c(p, 'Point|7', 'ARMED' if both else 'MISSING BITS', ','.join(wk) + ',berthing TPRs', mw, f'reception points: decide between berthing lines; {src}')
        else:
            c(p, 'Point|7', 'NOT APPLICABLE' if sl.routes else LAYOUT, '', '', 'not a reception point to a berthing line' if sl.routes else '')
        c(p, 'Point|8', 'NEEDS DECISION', f'{own} POINTS:EMERG_POINT_OP_COUNT', '', 'station-level counter, not per point')
        chs = [g for g, v in gears.items() if v.type == 'Crank Handle' and p.replace('-', '/') in v.note]
        c(p, 'Point|9', 'NEEDS DECISION' if both and R[p].get('NCR') else 'MISSING BITS',
          ','.join(wk + have(p, 'NCR', 'RCR') + [x + ':CH_KEY_IN' for x in chs]), mw, 'CH_KEY_IN taken from CHn YCR (ASK)')
        for k in ('Point|10', 'Point|11', 'Point|12'):
            c(p, k, 'NEEDS DECISION' if both else 'MISSING BITS', ','.join(wk + have(p, 'NWPR', 'RWPR')), mw,
              'only if NWR/RWR are the point operating relays (NWPR/RWPR)')
        c(p, 'Point|13', st, ','.join(wk), mw)
        c(p, 'Point|14', 'ARMED' if both and R[p].get('NCR') else 'MISSING BITS', ','.join(wk + have(p, 'NCR', 'RCR')), mw, 'NCR/RCR from NWCR/RWCR (INFERRED)')

    for t in [g for g, v in gears.items() if v.type == 'Track Circuit']:
        nb = sl.neighbours.get(t)
        c(t, 'Track Circuit|1', 'ARMED', 'TPR')
        if nb is None:
            for k in ('Track Circuit|2', 'Track Circuit|3', 'Track Circuit|4'):
                c(t, k, LAYOUT, 'TPR', 'track not on the mini diagram', 'confirm where this track circuit is')
        else:
            c(t, 'Track Circuit|2', 'ARMED', f'TPR,{t_(nb[0])},{t_(nb[1])}', '', f'T1={nb[0]}, T3={nb[1]}; {src}')
            c(t, 'Track Circuit|3', LENGTH, f'TPR,{t_(nb[0])},{t_(nb[1])}', 'length of this track and sectional speed', 'lengths are not on the mini diagram')
            if t in sl.berth:
                sts = sl.berth[t]
                c(t, 'Track Circuit|4', 'ARMED', 'TPR,' + ','.join(f"{s}:{'/'.join(have(s, 'HECR', 'DECR')) or 'no ECR'},{t_(sl.signals[s]['first'])}" for s in sts), '',
                  'berthing track for ' + ', '.join('S' + s for s in sts) + f'; time to be set; {src}')
            else:
                c(t, 'Track Circuit|4', 'NOT APPLICABLE', '', '', 'not a berthing track')
        c(t, 'Track Circuit|5', 'NOT ON LOGGER', 'TPR', 'SHKR')

    for h in [g for g, v in gears.items() if v.type == 'HASSDAC']:
        v, pp = have(h, 'VPR1', 'VPR2'), have(h, 'PPR1', 'PPR2')
        c(h, 'HASSDAC|1', 'ZONAL DECISION', '', '', 'S-99: "Zonal Railway to decide"')
        c(h, 'HASSDAC|2', 'NEEDS DECISION', '', 'reset button relay', 'EBPUCNT counter or a reset co-operation relay may stand in (ASK)')
        for k in ('HASSDAC|3', 'HASSDAC|4', 'HASSDAC|5', 'HASSDAC|6'):
            c(h, k, 'ARMED' if len(v) == 2 else 'MISSING BITS', ','.join(v), '' if len(v) == 2 else 'VPR1/VPR2')
        for k in ('HASSDAC|7', 'HASSDAC|8', 'HASSDAC|9', 'HASSDAC|10', 'HASSDAC|11', 'HASSDAC|12'):
            c(h, k, 'MISSING BITS', ','.join(v + pp), 'auto RSTR / manual RSTR')
        for k in ('HASSDAC|13', 'HASSDAC|14', 'HASSDAC|15', 'HASSDAC|16'):
            c(h, k, 'ARMED' if len(v) == 2 and len(pp) == 2 else 'MISSING BITS', ','.join(v + pp), '' if len(v) == 2 and len(pp) == 2 else 'VPR/PPR')
    for m in [g for g, v in gears.items() if v.type == 'MSDAC']:
        ab = have(m, 'AXT(A)', 'AXT(B)'); both = len(ab) == 2
        for k in ('MSDAC|1', 'MSDAC|2', 'MSDAC|3', 'MSDAC|4'):
            c(m, k, 'ARMED' if both else 'MISSING BITS', ','.join(ab), '' if both else 'AXT(A)/AXT(B)', 'roles assumed from relay names (ASK)')
        for k in ('MSDAC|5', 'MSDAC|6', 'MSDAC|7', 'MSDAC|8', 'MSDAC|10', 'MSDAC|11', 'MSDAC|12', 'MSDAC|13', 'MSDAC|16', 'MSDAC|17'):
            c(m, k, 'MISSING BITS', ','.join(ab), 'auto RSTR / PPR(A) / PPR(B)')
        c(m, 'MSDAC|9', 'MISSING BITS', ','.join(ab), 'AXTR')
    for lc in [g for g, v in gears.items() if v.type == 'LC Gate']:
        c(lc, 'LC Gate|1', 'ARMED' if R[lc].get('LXOKR') and R[lc].get('LCYR') else 'NEEDS DECISION', ','.join(R[lc].keys()),
          '' if R[lc].get('LXOKR') else 'LXOKR (or LXCKR DN as stand-in)')
        c(lc, 'LC Gate|2', 'NEEDS DECISION', ','.join(R[lc].keys()), 'gate signal of this gate')
        c(lc, 'LC Gate|3', 'NEEDS DECISION', '', 'gate signal and route')
    for b in [g for g, v in gears.items() if v.type == 'Block' and g != 'BLOCK ?']:
        c(b, 'Block|1', 'NEEDS DECISION', '', 'LCPR, SR, and which signal departs into this section',
          'template is for double-line block; map BPAC/UFSBI relays (TGTR, ASCR) first')
        for role, f, cls in (('UFSBI_CPU_FAIL', 'UFSBI CPU failure', 'C'), ('UFSBI_SYSTEM_FAIL', 'UFSBI system failure', 'C'),
                             ('UFSBI_DCDC_FAIL', 'UFSBI DC-DC converter failure', 'MC'), ('LINK_FAIL', 'Block link failure', 'C'),
                             ('POWER_OFF', 'Block power off', 'C')):
            direct(b, role, f, cls)
        if R[b].get('MEDIA_A_OK') and R[b].get('MEDIA_B_OK'):
            cov.append({'gear': b, 'template': 'Direct', 'fault': 'One UFSBI media failed while the other is OK', 'category': 'Direct alarm',
                        'class': 'Warning', 'spec_page': '', 'status': 'ARMED', 'uses_roles': 'MEDIA_A_OK,MEDIA_B_OK', 'missing': '', 'note': 'redundant pair'})
    for ch in [g for g, v in gears.items() if v.type == 'Crank Handle' and re.match(r'^CH\d+$', g)]:
        c(ch, 'Crank Handle|1', 'MISSING BITS', f'CHYZR,{own} CRANK HANDLES:ECH', 'WLR of its points')
    RT, ST, PW = f'{own} ROUTES', f'{own} STATION', f'{own} POWER'
    for k, stt, miss, note in (('Route / Timer|1', 'NOT ON LOGGER', 'JSLR, NJPR', ''), ('Route / Timer|2', 'NOT ON LOGGER', 'GNR, UNR, EGGNR', ''),
                               ('Route / Timer|3', 'NOT ON LOGGER', 'JSLR, NJPR', ''), ('Route / Timer|4', 'NOT ON LOGGER', 'ASR, TSSLR/TPZR/TLSR/TRSR/UYR', ''),
                               ('Route / Timer|5', 'NEEDS DECISION' if R[RT].get('EMERG_ROUTE_RELEASE_COUNT') else 'NOT ON LOGGER', '', 'ERRBCNT counter (ASK)'),
                               ('Route / Timer|6', 'NOT ON LOGGER', 'EUYNR, WNR', ''),
                               ('Route / Timer|7', 'NEEDS DECISION' if R[RT].get('EMERG_OVERLAP_RELEASE_COUNT') else 'NOT ON LOGGER', '', 'UOSCNT counter (ASK)'),
                               ('Route / Timer|8', 'NOT ON LOGGER', 'G(R)LR', ''), ('Route / Timer|9', 'NOT ON LOGGER', 'JSLR, ASR', '')):
        c(RT, k, stt, '', miss, note)
    c(ST, 'Station / Panel / Misc|1', 'NOT ON LOGGER', '', 'button relays')
    c(ST, 'Station / Panel / Misc|2', 'ZONAL DECISION', '', '', 'S-99: "Zonal Railway to decide"')
    c(ST, 'Station / Panel / Misc|3', 'ARMED' if R[ST].get('RR_DOOR') else 'MISSING BITS', 'RR_DOOR (DN)' if R[ST].get('RR_DOOR') else '', '' if R[ST].get('RR_DOOR') else 'RR door relay')
    c(ST, 'Station / Panel / Misc|4', 'NOT ON LOGGER', '', 'GNR, UNR')
    c(ST, 'Station / Panel / Misc|5', 'ARMED' if R[ST].get('FIRE_ALARM') else 'MISSING BITS', 'FIRE_ALARM', '')
    eld = [k for k in R[PW] if k.startswith('ELD:')]
    ips = [k for k in R[PW] if k.startswith('IPS:')]
    fuse = [k for k in R[ST] if k.startswith('FUSE_ALARM')]
    recr_all = [s for s, v in gears.items() if v.type == 'Signal' and R[s].get('RECR')]
    c(PW, 'Power / IPS / ELD|1', 'NOT ON LOGGER', '', 'analogue voltage channels', 'digital stand-ins: TFBC, DL charger')
    c(PW, 'Power / IPS / ELD|2', 'ARMED' if fuse else 'MISSING BITS', f'{len(fuse)} fuse alarms', '')
    c(PW, 'Power / IPS / ELD|3', 'ARMED' if eld else 'MISSING BITS', f'{len(eld)} ELD inputs', '')
    c(PW, 'Power / IPS / ELD|4', 'ARMED' if recr_all else 'MISSING BITS', f'RECR of {len(recr_all)} signals: ' + ','.join(recr_all))
    c(PW, 'Power / IPS / ELD|5', 'NOT ON LOGGER', '', 'ASR')
    c(PW, 'Power / IPS / ELD|6', 'ARMED' if ips else 'MISSING BITS', f'{len(ips)} IPS inputs')
    c(PW, 'Power / IPS / ELD|7', 'ARMED' if ips else 'MISSING BITS', f'{len(ips)} IPS inputs')
    direct(f'{own} EI', 'EI_COMM_FAIL', 'EI communication link failure', 'C')

    # issues
    iss: List[Dict] = []

    def issue(sev, area, gear, finding, action, ref=''):
        iss.append({'severity': sev, 'area': area, 'gear': gear, 'finding': finding, 'action': action, 'ref': ref})
    for p in points:
        miss = sorted({'NWKR', 'RWKR'} - set(have(p, 'NWKR', 'RWKR')))
        if miss:
            issue('CRITICAL', 'Points', p, f'No {", ".join(miss)} bit: bobbing, failure, sluggish and detection rules cannot run.', 'Wire it to a spare input.')
    for s in [g for g, v in gears.items() if v.type == 'Signal' and not g.startswith(('SH', 'CO', 'GS'))]:
        if not have(s, *ECRS) and s not in sl.not_on_sip['signals']:
            issue('CRITICAL' if s not in ('DD', 'UD') and not s.startswith('DD') else 'HIGH', 'Signals', s,
                  f'No ECR wired (has {", ".join(sorted(R[s].keys()))}): lamp, bobbing and blanking rules cannot run.', "Wire the signal's ECRs.")
    axles = [g for g, v in gears.items() if v.type in ('HASSDAC', 'MSDAC')]
    if axles and not any(R[g].get(k) for g in axles for k in ('RSTR', 'AUTO_RSTR', 'MANUAL_RSTR')):
        issue('HIGH', 'Axle counters', ', '.join(axles), 'No auto or manual reset relay (RSTR) on the logger: 6 reset rules per section cannot run.', 'Wire RSTR, or accept the gap.')
    for g in axles:
        if gears[g].note.startswith('merges'):
            issue('MEDIUM', 'Axle counters', g, f'The contact sheet splits this section over several gear names ({gears[g].note[16:]}).', 'Use one name in the contact sheet.')
    for s in sl.not_on_sip['signals']:
        issue('MEDIUM', 'Layout', s, 'Signal has bits on the logger but is not on the mini diagram.', 'Confirm whether it exists and where.')
    for t in sl.not_on_sip['tracks']:
        issue('MEDIUM', 'Layout', t, 'Track relay has a bit on the logger but the track is not on the mini diagram.', 'Confirm the track circuit and its relay.')
    unpl = [b for b in res.bindings if b.gear == 'UNPLACED']
    if unpl:
        issue('MEDIUM', 'Bindings', 'UNPLACED', f'{len(unpl)} bits could not be placed: ' + ', '.join(f'{b.bit} {b.relay_name}' for b in unpl[:20]) + (' ...' if len(unpl) > 20 else ''),
              'Place them in the overrides file.')
    for n in res.notes:
        issue('MEDIUM', 'Axle counters', '', n, 'Confirm on site.')
    shunts = [n for n, v in sl.signals.items() if v.get('inferred')]
    if shunts:
        issue('LOW', 'Layout', ', '.join(shunts), 'The direction a shunt signal reads is not drawn unambiguously on the mini diagram.', 'Confirm on site.')
    if sl.source:
        issue('MEDIUM', 'Layout', own, f'Routes were derived from the mini diagram ({sl.source}); overlaps and isolation are not known.',
              'Check each route against the selection table.')
    return cov, iss

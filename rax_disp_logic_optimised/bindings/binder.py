"""
Role bindings: each live bit of a station's data logger -> the gear it belongs to and the
relay role it plays in the IRS: S: 99 fault logic (DR, HECR, NWKR, TPR, VPR1 ...).

Every binding carries a confidence:
  EXACT     the relay name is the S-99 role (101-102 NWKR -> NWKR)
  INFERRED  standard Indian Railways relay naming (NWCR -> NCR, OFFECR -> SHECR)
  ASK       the name does not settle it; an engineer decides
An engineer's corrections are given as an overrides file (bit -> gear, role ...) and win.
"""

import collections
import csv
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .contacts import Contact

E, I, X = 'EXACT', 'INFERRED', 'ASK'

SIGNAL_SUFFIX = {
    'DR': ('DR', E, ''), 'HHR': ('HHR', E, ''), 'HR': ('HR', E, ''),
    'AUHR': ('UHR-A', E, 'route indicator A'), 'BUHR': ('UHR-B', E, 'route indicator B'),
    'CUHR': ('UHR-C', E, 'route indicator C'),
    'DECR': ('DECR', E, ''), 'HHECR': ('HHECR', E, ''), 'HECR': ('HECR', E, ''),
    'RECR': ('RECR', E, ''), 'UECR': ('UECR', E, ''),
    'DECPR': ('DECPR', E, 'repeater of DECR'), 'HECPR': ('HECPR', E, 'repeater of HECR'),
    'HHECPR': ('HHECPR', E, 'repeater of HHECR'), 'RECPR': ('RECPR', E, 'repeater of RECR'),
    'DPR': ('DPR', E, 'repeater of DR'), 'DP1R': ('DPR', I, 'repeater of DR'),
    'OFFECR': ('SHECR', I, 'shunt OFF aspect ECR = S-99 SHECR'),
    'ONECR': ('SH-ONECR', I, 'shunt ON aspect ECR'),
    'ASCR': ('ASCR', I, 'advanced starter control relay (block)'),
    'SNR': ('SNR', X, 'block-linked signal normal relay?'), 'ASZR': ('ASZR', X, 'block-linked relay'),
    'GNR': ('GNR', E, 'signal button relay'), 'GNPR': ('GNPR', E, 'repeater of GNR'),
    'UCR': ('UCR', E, 'route checking relay'), 'ASR': ('ASR', I, 'approach stick / route relay'),
}
POINT_SUFFIX = {
    'NWKR': ('NWKR', E, ''), 'RWKR': ('RWKR', E, ''),
    'NWKR2': ('NWKR', X, 'second NWKR contact'),
    'NWCR': ('NCR', I, 'normal point control relay = S-99 NCR'),
    'RWCR': ('RCR', I, 'reverse point control relay = S-99 RCR'),
    'NWR': ('NWPR', X, 'taken as point operating (power) relay NWPR'),
    'RWR': ('RWPR', X, 'taken as point operating (power) relay RWPR'),
    '(N)WR': ('(N)WR', X, 'meaning not clear from name; differs from NWR'),
    '(R)WR': ('(R)WR', X, 'meaning not clear from name; differs from RWR'),
}
COUNTERS = {'ERRBCNT': 'EMERG_ROUTE_RELEASE_COUNT', 'RRBUCNT': 'ROUTE_RELEASE_BUTTON_COUNT',
            'UOSCNT': 'EMERG_OVERLAP_RELEASE_COUNT', 'EWUYZCNT': 'EMERG_POINT_OP_COUNT', 'EBPUCNT': 'EBPU_COUNT',
            'COGGBCNT': 'CALLING_ON_COUNT', 'COCYNCNT': 'COCYN_COUNT', 'ECHYNCNT': 'EMERG_CH_RELEASE_COUNT'}
STOP_WORDS = {'VPR1', 'VPR2', 'PPR1', 'PPR2', 'AXTPR', 'HADAC', 'HASSDAC', 'MSDAC', 'SSDAC', 'AXT', 'UP', 'DN',
              'FINAL', 'RELAY', 'SYS', 'TPR', 'IBS', 'IBH', 'UFSBI', 'MEDIA', 'OK', 'FAIL', 'ACTIVE', 'BAD', 'KEY',
              'POWER', 'ON', 'OFF', 'LINK', 'SM', 'LCB', 'CPU', 'SINGLE', 'SYSTEM', 'CONV', 'QUAD', 'CABLE', 'CUT',
              'ALARAM', 'ALARM', 'SHKR', 'MODEM', 'MUX', 'C/O', 'RAR', 'RESET', 'RST', 'PB', 'COOP', 'CO',
              'OFC', 'DC', 'IN', 'COM', 'DD', 'UD', 'NVLOP', 'SMKEY', 'EXT', 'INT', 'SIG', 'TRACK', 'SIDE'}


@dataclass
class Binding:
    dl: str
    bit: int
    relay_name: str
    gear: str
    gear_type: str
    role: str
    true_when: str
    confidence: str
    note: str = ''
    sheet_gear_id: str = ''
    sheet_function: str = ''


@dataclass
class Gear:
    gear: str
    type: str
    bits: int = 0
    sheet_ids: List[str] = field(default_factory=list)
    note: str = ''


@dataclass
class BindResult:
    station: str
    bindings: List[Binding]
    gears: Dict[str, Gear]
    live: int
    spare: int
    notes: List[str]

    def roles(self) -> Dict[str, Dict[str, List[int]]]:
        r: Dict[str, Dict[str, List[int]]] = collections.defaultdict(lambda: collections.defaultdict(list))
        for b in self.bindings:
            r[b.gear][b.role].append(b.bit)
        return r


def norm(s: str) -> str:
    return re.sub(r'\s+', '', s).upper()


def _code_candidates(name: str, own: str, brackets: Optional[set] = None) -> List[str]:
    """Words that may be station codes: in brackets, or joined by '-' / '_' to the own code or a bracket code."""
    up = name.upper().replace('HADAC', ' HADAC')
    out = []
    for grp in re.findall(r'\(([A-Z]{3,5}(?:\s*-\s*[A-Z]{3,5})?)\)', up):
        out += re.findall(r'[A-Z]{3,5}', grp)
    for a, b in re.findall(r'\b([A-Z]{2,5})\s*[-_]\s*([A-Z]{2,5})\b', up):
        if own in (a, b):
            out.append(b if a == own else a)
    return [t for t in out if t not in STOP_WORDS and t != own and len(t) >= 3]


def _known_codes(names: List[str], own: str) -> set:
    """Station codes used in this logger's relay names."""
    brackets = {t for n in names for grp in re.findall(r'\(([A-Z]{3,5}(?:\s*-\s*[A-Z]{3,5})?)\)', n.upper())
                for t in re.findall(r'[A-Z]{3,5}', grp)} - STOP_WORDS - {own}
    cnt = collections.Counter()
    for n in names:
        cnt.update(set(_code_candidates(n, own, brackets)))
    first = collections.Counter(m.group(1) for n in names for m in [re.match(r'^([A-Z]{3,5})[\s-]', n.upper())] if m)
    known = {c for c in cnt if c not in STOP_WORDS}
    known |= {c for c, k in first.items() if k >= 5 and c not in STOP_WORDS and c != own and not c.startswith(('ELD', 'IPS', 'FIRE', 'MAINS'))}
    return known


def _codes(name: str, own: str, known: Optional[set] = None) -> List[str]:
    """Other station codes named in a relay name ('TST-ABC UP HADAC' at TST -> ['ABC'])."""
    toks = re.findall(r'[A-Z]{2,5}', name.upper().replace('HADAC', ' HADAC'))
    if known is None:
        return [t for t in toks if t not in STOP_WORDS and t != own.upper() and not re.match(r'^(VPR|PPR|AXT|ELD|IPS)', t)]
    return [t for t in toks if t in known]


def read_overrides(path: Optional[str]) -> Dict[int, List[Dict[str, str]]]:
    """CSV with columns bit, gear, gear_type, role, confidence, true_when, note (dl optional)."""
    if not path:
        return {}
    out: Dict[int, List[Dict[str, str]]] = collections.defaultdict(list)
    with open(path, newline='', encoding='utf-8-sig') as f:
        for r in csv.DictReader(f):
            r = {k.strip().lower(): (v or '').strip() for k, v in r.items() if k}
            try:
                out[int(float(r.get('bit', '')))].append(r)
            except ValueError:
                continue
    return out


def bind(station: str, contacts: List[Contact], ch_table: Optional[Dict[int, List[str]]] = None,
         overrides: Optional[Dict[int, List[Dict[str, str]]]] = None) -> BindResult:
    own = station.strip().upper().split()[0] if station.strip() else ''
    ch_table = ch_table or {}
    overrides = overrides or {}
    live = [c for c in contacts if not c.spare]
    rows: List[Binding] = []
    gears: Dict[str, Gear] = collections.OrderedDict()
    notes: List[str] = []

    def add(c: Contact, gear, gtype, role, conf, true_when='UP', note=''):
        rows.append(Binding(c.dl, c.bit, c.name.strip(), gear, gtype, role, true_when, conf, note, c.gear_id, c.function))
        g = gears.setdefault(gear, Gear(gear, gtype))
        g.bits += 1
        if c.gear_id and c.gear_id not in g.sheet_ids:
            g.sheet_ids.append(c.gear_id)

    # station codes used in this logger's names, to tell a short code (ABC) from a longer one (ABCD)
    known = _known_codes([c.name for c in live], own)
    all_codes = collections.Counter(code for c in live for code in _codes(c.name, own, known))

    def canon(code):
        longer = [k for k in all_codes if k != code and k.startswith(code)]
        return max(longer, key=lambda k: all_codes[k]) if len(longer) == 1 else code

    axle: Dict[tuple, List] = collections.defaultdict(list)
    for c in live:
        name, n, gtype = c.name.strip(), norm(c.name), c.gear_type
        if c.bit in overrides:
            for o in overrides[c.bit]:
                if o.get('dl') and (o['dl'].lstrip('0') or '0') != (c.dl.lstrip('0') or '0'):
                    continue
                add(c, o.get('gear') or 'UNPLACED', o.get('gear_type') or gtype, o.get('role') or n,
                    (o.get('confidence') or E).upper(), o.get('true_when') or 'UP', o.get('note') or 'engineer override')
            if any(not o.get('dl') or (o['dl'].lstrip('0') or '0') == (c.dl.lstrip('0') or '0') for o in overrides[c.bit]):
                continue
        # axle counters (HASSDAC / MSDAC): grouped after the loop
        if gtype == 'HASSDAC' or re.search(r'\b(VPR|PPR)[12]?\b|AXT\s*PR|AXTPR', name.upper()):
            m = re.search(r'\b(VPR1|VPR2|PPR1|PPR2)\b', name.upper().replace('-', ' '))
            role = m.group(1) if m else ('AXTPR' if 'AXTPR' in n or re.search(r'AXT\s*PR', name.upper()) else '')
            ab = re.search(r'(?:SYS[-_ ]?|\s|^)([AB])\s*AXT|AXT\s*([AB])\b|SYS[-_ ]?([AB])\b', name.upper())
            if ab and role in ('', 'AXTPR'):
                role = f'AXT({next(g for g in ab.groups() if g)})'
            if not role:
                add(c, 'UNPLACED', gtype, n, X, '?', 'axle-counter relay: role not clear from the name')
                continue
            d = 'UP' if re.search(r'\bUP\b|UP[A-Z]*IBS|\bUP_', name.upper()) else 'DN' if re.search(r'\bDN\b|DN[A-Z]*IBS|\bDN_', name.upper()) else ''
            others = [canon(x) for x in _codes(name, own, known)]
            ibs = 'IBS' in name.upper()
            key = ((' '.join(sorted(set(others))) or ('IBS' if ibs else '?')), d, 'MSDAC' if role.startswith('AXT(') else 'HADAC')
            axle[key].append((c, role))
            continue
        m = re.match(r'^(\d{3})(?:\s*[-_]\s*(\d{3}))?[\s_\-]*(.+)$', name)
        if gtype == 'Point' and m:
            gk = f'{m.group(1)}-{m.group(2)}' if m.group(2) else m.group(1)
            role, conf, note = POINT_SUFFIX.get(norm(m.group(3)), (norm(m.group(3)), X, 'unknown point relay suffix'))
            add(c, gk, 'Point', role, conf, 'UP', note)
            continue
        if gtype == 'Track Circuit' and 'TPR' in n:
            gid = c.gear_id or re.sub(r'\s*TPR$', '', name, flags=re.I).replace(' ', '') + 'T'
            add(c, gid, 'Track Circuit', 'TPR', E)
            continue
        m = re.match(r'^(?:(\w+)\.)?(CO\d+|\d+)\s*LR$', name)
        if m:
            sigs = [m.group(1), m.group(2)] if m.group(1) else [m.group(2)]
            for s in sigs:
                add(c, s, 'Signal', 'LR', I, 'UP', 'route locking relay' + (f'; shared by {" and ".join(sigs)}' if len(sigs) > 1 else ''))
            continue
        m = re.match(r'^CH\s?(\d+)\s*(ZYR|YCR)$', name)
        if m:
            ch = int(m.group(1))
            pts = '/'.join(ch_table.get(ch, [])) or '?'
            dup = [k for k, v in ch_table.items() if k != ch and v == ch_table.get(ch)]
            if m.group(2) == 'ZYR':
                add(c, f'CH{ch}', 'Crank Handle', 'CHYZR', X if (dup or pts == '?') else I, 'UP',
                    f'crank-handle transmission relay; CH{ch} works points {pts}' + (f' (CH table also gives these to CH{dup[0]})' if dup else ''))
            else:
                add(c, f'CH{ch}', 'Crank Handle', 'CH_KEY_IN', X, 'UP', f'YCR taken as CH key-in proving; CH{ch} works points {pts}')
            continue
        if gtype == 'Signal':
            m = re.match(r'^(SH\s?\d+|CO\d+|(?:DD|UD)(?:[-_][A-Z]{3,5}(?=[-_\s]))?|GS\d+|\d+)[\s_\-]*(.+)$', name)
            if m:
                sig = norm(m.group(1)).replace('_', '-')
                suf = norm(m.group(2)).lstrip('-_')
                role, conf, note = SIGNAL_SUFFIX.get(suf, (suf, X, 'unknown signal relay suffix'))
                if sig.startswith('CO') and role == 'HECR':
                    role, note = 'COECR', 'calling-on ECR = S-99 COECR'
                if sig.startswith('CO') and role == 'HR':
                    role, note = 'COHR', 'calling-on control relay'
                if sig.startswith('SH') and role == 'HR':
                    role, note = 'SHHR', 'shunt control relay'
                add(c, sig, 'Signal', role, conf, 'UP', note)
                continue
            add(c, 'UNPLACED', 'Signal', n, X, '?', 'signal name not recognised')
            continue
        if gtype == 'LC Gate':
            m = re.match(r'^(LC\s?\d+)?\s*(.+)$', name)
            lc = norm(m.group(1)) if m.group(1) else 'LC'
            suf = norm(m.group(2))
            role, conf, tw, note = {
                'YR': ('LCYR', E, 'UP', 'gate slot relay'),
                'XCKPR': ('LXCKPR', I, 'UP', 'gate closed-and-locked proving; S-99 LXOKR could be taken as this relay DN'),
                'XCKR': ('LXCKR', I, 'UP', 'gate closed-and-locked proving; S-99 LXOKR could be taken as this relay DN'),
                'XOKR': ('LXOKR', E, 'UP', 'gate open proving'),
                'YPR': ('LCYPR', I, 'UP', 'repeater of the slot relay'),
            }.get(suf, (suf, X, 'UP', ''))
            add(c, lc, 'LC Gate', role, conf, tw, note)
            continue
        if gtype == 'Block':
            m = re.match(r'^(\d+)\s*(ASCR|SNR|ASZR)$', n)
            if m:
                role, conf, note = SIGNAL_SUFFIX[m.group(2)]
                add(c, m.group(1), 'Signal', role, conf, 'UP', note + f'; links signal {m.group(1)} to a block section')
                continue
            if re.search(r'IBH|MUX', name.upper()):
                add(c, 'IBH MUX', 'Block', _block_role(norm(re.sub(r'\b\w+\s+IBH\s+MUX', '', name.upper()))), I, 'UP', 'intermediate block hut multiplexer')
                continue
            if 'IBS' in name.upper():
                d = 'UP' if re.search(r'(^|_|\s)UP', name.upper()) else 'DN' if re.search(r'(^|_|\s)DN', name.upper()) else ''
                add(c, f'IBS {d}'.strip(), 'Block', n, X, 'UP', 'intermediate block signal relay: role to be given')
                continue
            others = [canon(x) for x in _codes(name, own, known)]
            pre = next((k for k in known if n.startswith(k) and len(n) > len(k) + 2), None)
            if not others and pre:
                others, name = [pre], name[len(pre):]
            gk = f'BLOCK {others[0]}' if others else 'BLOCK ?'
            base = norm(re.sub(r'\([^)]*\)', '', re.sub(r'^[A-Z]{2,5}[\s\-]', '', name)))
            add(c, gk, 'Block', _block_role(base), I if others else X, 'UP', '' if others else 'block section not named')
            continue
        sr = _station_role(own, n, name, lambda x: canon(x), known)
        if sr:
            g, gt, role, conf, tw, note = sr
            add(c, g, gt, role, conf, tw, note)
            continue
        add(c, 'UNPLACED', gtype, n, X, '?', 'no rule placed this bit')

    # axle counters: one gear per section; a name with no UP/DN joins the section of the same station that lacks it
    groups = {k: v for k, v in axle.items()}
    for (other, d, kind), items in list(groups.items()):
        if d or (other, d, kind) not in groups:
            continue
        roles = {r for _, r in items}
        cands = [k for k in groups if k[0] == other and k[2] == kind and k[1] and not (roles & {r for _, r in groups[k]})]
        if len(cands) == 1:
            groups[cands[0]] += [(c, r) for c, r in items]
            for c, r in items:
                notes.append(f'bit {c.bit} "{c.name.strip()}" names no UP/DN; placed with the {other} {cands[0][1]} section')
            del groups[(other, d, kind)]
    for (other, d, kind), items in groups.items():
        gk = ' '.join(x for x in ('AXLE COUNTER' if kind == 'HADAC' else 'MSDAC', other, d) if x)
        sheet_ids = sorted({c.gear_id for c, _ in items if c.gear_id})
        for c, r in items:
            conf = E if r in ('VPR1', 'VPR2', 'PPR1', 'PPR2') and d else (I if d else X)
            add(c, gk, 'MSDAC' if kind == 'MSDAC' else 'HASSDAC', r, conf, 'UP',
                f'sheet named this section "{c.gear_id}"' if len(sheet_ids) > 1 and c.gear_id else '')
        if len(sheet_ids) > 1:
            gears[gk].note = 'merges sheet gears: ' + ', '.join(sheet_ids)
    for ch, pts in ch_table.items():
        if f'CH{ch}' in gears:
            gears[f'CH{ch}'].note = f'works points {"/".join(pts)}'
    rows.sort(key=lambda b: (b.bit, b.gear))
    return BindResult(station, rows, gears, len(live), len(contacts) - len(live), notes)


def _block_role(bn: str) -> str:
    for k, v in (('MEDIAAOK', 'MEDIA_A_OK'), ('MEDIAA(6Q)OK', 'MEDIA_A_OK'), ('MEDIABOK', 'MEDIA_B_OK'), ('MEDIAB(OFC)OK', 'MEDIA_B_OK'),
                 ('MEDIAABAD', 'MEDIA_A_BAD'), ('MEDIABBAD', 'MEDIA_B_BAD')):
        if bn.startswith(k) or k in bn:
            return v
    if 'MEDIAA' in bn and 'OK' in bn: return 'MEDIA_A_OK'
    if 'MEDIAB' in bn and 'OK' in bn: return 'MEDIA_B_OK'
    if 'MEDIAA' in bn and 'ACTIVE' in bn: return 'MEDIA_A_ACTIVE'
    if 'MEDIAB' in bn and 'ACTIVE' in bn: return 'MEDIA_B_ACTIVE'
    if 'C/OPOWERON' in bn: return 'MEDIA_CHANGEOVER_POWER_ON'
    if 'POWERON' in bn: return 'POWER_ON'
    if 'POWEROFF' in bn: return 'POWER_OFF'
    if 'LINKFAIL' in bn: return 'LINK_FAIL'
    if 'LINKOK' in bn: return 'LINK_OK'
    if 'SMKEY' in bn: return 'UFSBI_SM_KEY'
    if 'LCBKEY' in bn: return 'UFSBI_LCB_KEY'
    if 'SHKRKEY' in bn: return 'UFSBI_SHKR_KEY'
    if 'CPUFAIL' in bn: return 'UFSBI_CPU_FAIL'
    if 'SYSTEMFAIL' in bn or 'SYSTEM.FAIL' in bn: return 'UFSBI_SYSTEM_FAIL'
    if 'DC-DC' in bn: return 'UFSBI_DCDC_FAIL'
    return re.sub(r'^B1', 'BI', bn)


def _station_role(own: str, n: str, name: str, canon, known=None):
    S, P = f'{own} STATION', f'{own} POWER'
    other = next((canon(x) for x in _codes(name, own, known)), '')
    if n == 'RRDOOR': return (S, 'Station / Panel / Misc', 'RR_DOOR', E, 'DN', 'door relay drops when the door opens')
    if n == 'R_ROOM_CNT': return (S, 'Station / Panel / Misc', 'RR_DOOR_COUNT', X, 'pulse', 'relay room opening counter?')
    if 'UFSBI' in n and 'DC-DC' in n: return (f'BLOCK {other or "?"}', 'Block', 'UFSBI_DCDC_FAIL', I, 'UP', '')
    if 'UFSBI' in n: return (f'BLOCK {other or "?"}', 'Block', _block_role(n), I, 'UP', '')
    if 'FUSE' in n: return (S, 'Station / Panel / Misc', 'FUSE_ALARM:' + name.strip(), I, 'UP', '')
    if n.startswith('FIREALARM'): return (S, 'Station / Panel / Misc', 'FIRE_ALARM', I, 'UP', name.strip())
    if 'CABLECUT' in n or 'CUTALAR' in n: return (S, 'Station / Panel / Misc', 'CABLE_CUT_ALARM:' + (other or '?'), I, 'UP', '')
    if n == 'SMKEY_IN': return (S, 'Station / Panel / Misc', 'SM_KEY_IN', E, 'UP', '')
    if n.startswith('NVLOP'): return (f'{own} EI', 'Station / Panel / Misc', 'EI_COMM_FAIL', I, 'UP', 'EI link ' + name.strip())
    if re.match(r'^FC[O0]P?\d?R$', n): return (f'{own} EI', 'Station / Panel / Misc', n.replace('FC0', 'FCO'), X, '?', 'Ansaldo EI relay; meaning to be given')
    if n in COUNTERS: return (f'{own} ROUTES', 'Route / Timer', COUNTERS[n], X, 'pulse', 'EI counter relay; meaning to be confirmed')
    if n == 'RRBUR': return (f'{own} ROUTES', 'Route / Timer', 'ROUTE_RELEASE_BUTTON', X, 'UP', '')
    if n == 'EWUYR': return (f'{own} POINTS', 'Point', 'EMERG_POINT_BUTTON', X, 'UP', '')
    if re.match(r'^E[._]?CH', n):
        return (f'{own} CRANK HANDLES', 'Crank Handle', 'ECHP' if 'P' in n[3:] else 'ECH', I, 'UP', f'emergency crank-handle relay "{name.strip()}"')
    if n.startswith('ELD'): return (P, 'Power / IPS / ELD', 'ELD:' + name[3:].strip(), I, 'UP', 'ELD contact; alarm assumed UP')
    if 'TFBC' in n: return (P, 'Power / IPS / ELD', 'TFBC_FAIL:' + ('UP' if 'UP' in n else 'DN'), I, 'UP', 'alarm assumed UP')
    if 'DLCHARGER' in n: return (P, 'Power / IPS / ELD', 'DL_CHARGER_FAIL', I, 'UP', 'alarm assumed UP')
    for k, role in (('DC-DC', 'IPS:DC-DC'), ('DC.DC', 'IPS:DC-DC'), ('INVERTER', 'IPS:' + name.strip()), ('CALLSNT', 'IPS:CALL S&T'),
                    ('50%DOD', 'IPS:50% DOD'), ('MAINSFAIL', 'IPS:MAINS FAIL'), ('SMR', 'IPS:SMR'), ('SPD', 'IPS:SPD'),
                    ('BATTERY', 'IPS:BATTERY'), ('TRANSFORMER', 'IPS:TRANSFORMER'), ('TRU', 'IPS:TRU'), ('FAN', 'IPS:FAN')):
        if k in n:
            return (P, 'Power / IPS / ELD', role, I, 'UP', 'alarm assumed UP')
    return None


def write_overrides_template(path: str, result: BindResult):
    """The ASK rows as an overrides file an engineer can correct and feed back."""
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['dl', 'bit', 'relay_name', 'gear', 'gear_type', 'role', 'confidence', 'true_when', 'note'])
        for b in result.bindings:
            if b.confidence == X:
                w.writerow([b.dl, b.bit, b.relay_name, b.gear, b.gear_type, b.role, X, b.true_when, b.note])
    return os.path.basename(path)

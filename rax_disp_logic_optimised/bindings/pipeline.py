"""One binding run: contact sheet + mini diagram (+ templates, overrides) -> workbook, pack, ASK file."""

import datetime as _dt
import hashlib
import os
import re
from typing import Dict, Optional

from .binder import bind, read_overrides, write_overrides_template
from .contacts import read_contacts, read_templates, select, stations
from .coverage import coverage, join_layout
from .export import summary, write_pack, write_workbook


def _sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def safe(s: str) -> str:
    return re.sub(r'[^A-Za-z0-9_.-]+', '_', s).strip('_') or 'STN'


def list_stations(contacts_path: str):
    return sorted(stations(read_contacts(contacts_path)), key=lambda d: (d['location'], d['dl']))


def run(contacts_path: str, station: str, out_dir: str, dl: Optional[str] = None, sip_path: Optional[str] = None,
        templates_path: Optional[str] = None, overrides_path: Optional[str] = None, sip_page: int = 1,
        progress=None) -> Dict:
    def say(msg):
        if progress:
            progress(msg)

    os.makedirs(out_dir, exist_ok=True)
    say('Reading the contact sheet')
    contacts = read_contacts(contacts_path)
    mine = select(contacts, station, dl)
    if not mine:
        known = ', '.join(sorted({c.location for c in contacts})[:30])
        raise ValueError(f'No contacts for "{station}"' + (f' on DL {dl}' if dl else '') + f'. Locations in the file: {known}')
    dls = sorted({c.dl for c in mine})
    if len(dls) > 1 and not dl:
        raise ValueError(f'"{station}" has contacts on more than one data logger ({", ".join(dls)}): choose one')
    dl = dl or dls[0]
    lay, warnings = None, []
    if sip_path:
        say('Reading the mini diagram')
        from .sip import read_sip
        lay = read_sip(sip_path, page=sip_page)
        warnings += lay.warnings
        if not lay.tracks:
            warnings.append('No track circuits were found on the mini diagram: is it a vector PDF (not a scan)?')
    else:
        warnings.append('No mini diagram given: layout rules are left as NEEDS LAYOUT')
    say('Binding bits to gears and roles')
    res = bind(station, mine, lay.ch_table if lay else {}, read_overrides(overrides_path))
    templates = read_templates(templates_path or (contacts_path if contacts_path.lower().endswith(('.xlsx', '.xlsm')) else None))
    sl = join_layout(lay, res, os.path.basename(sip_path) if sip_path else '')
    say('Checking S-99 coverage')
    cov, iss = coverage(res, sl, templates)
    for w in (lay.warnings if lay else []):
        if w.startswith('CH table'):
            iss.append({'severity': 'HIGH', 'area': 'Mini diagram', 'gear': '', 'finding': w, 'action': 'Correct the CH table on the drawing.', 'ref': ''})
    sources = [{'file': os.path.basename(p), 'sha256': _sha(p), 'role': r}
               for p, r in ((contacts_path, 'contacts'), (sip_path, 'mini diagram'), (templates_path, 'fault templates'),
                            (overrides_path, 'overrides')) if p]
    result = {'bind': res, 'layout': sl, 'coverage': cov, 'issues': iss, 'warnings': warnings, 'dl': dl,
              'sources': sources, 'built': _dt.datetime.now().strftime('%Y-%m-%d %H:%M')}
    stem = f'{safe(station)}_DL{safe(dl)}'
    say('Writing the outputs')
    files = []
    p = os.path.join(out_dir, f'{stem}_S99_bindings.xlsx'); write_workbook(p, result); files.append(os.path.basename(p))
    p = os.path.join(out_dir, f'{stem}_binding_pack.json'); write_pack(p, result); files.append(os.path.basename(p))
    if any(b.confidence == 'ASK' for b in res.bindings):
        p = os.path.join(out_dir, f'{stem}_overrides_ASK.csv'); write_overrides_template(p, res); files.append(os.path.basename(p))
    result['files'] = files
    return summary(result)

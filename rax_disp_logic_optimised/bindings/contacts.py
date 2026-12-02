"""
Read data-logger contact sheets (one row per digital input).

Accepted files:
* the fault generator workbook exported as .xlsx (its 'All_Raw_Contacts' sheet),
  or that sheet saved as .csv;
* a contact list of one data logger (.csv / .xlsx / .xls) with at least a bit
  number and a relay name column.

Columns are found by their header text, not their position.  The optional
columns (gear ID, gear type, function ...) are used when present; otherwise the
gear type is worked out from the relay name.
"""

import csv
import io
import os
import re
from dataclasses import dataclass
from typing import Dict, List, Optional

HEADERS = {
    'dl': ('DL NO', 'DL', 'DATALOGGER', 'DATA LOGGER', 'LOGGER', 'DL_NO'),
    'location': ('LOCATION CODE', 'LOCATION', 'STATION', 'STATION CODE', 'LOCATION_CODE'),
    'bit': ('RELAYBIT_NO', 'RELAY BIT NO', 'BIT NO', 'BIT', 'CHANNEL', 'CHANNEL NO', 'DI NO', 'INPUT NO', 'SR NO'),
    'name': ('RELAYBIT_NAME', 'RELAY BIT NAME', 'RELAY NAME', 'NAME', 'DESCRIPTION', 'SIGNAL NAME', 'INPUT NAME'),
    'asset': ('ASSET_CATEGORY', 'ASSET CATEGORY'),
    'sub_asset': ('SUBASSET', 'SUB ASSET', 'SUB_ASSET'),
    'relay_type': ('RELAY TYPE', 'RELAY_TYPE'),
    'function': ('FUNCTION TYPE', 'FUNCTION', 'FUNCTION_TYPE'),
    'gear_id': ('MAPPED_GEAR_ID', 'GEAR ID', 'GEAR_ID', 'MAPPED GEAR ID'),
    'gear_type': ('MAPPED_GEAR_TYPE', 'GEAR TYPE', 'GEAR_TYPE', 'MAPPED GEAR TYPE'),
}
SHEET_NAMES = ('ALL_RAW_CONTACTS', 'RAW_CONTACTS', 'CONTACTS')


@dataclass
class Contact:
    dl: str
    location: str
    bit: int
    name: str
    asset: str = ''
    sub_asset: str = ''
    relay_type: str = ''
    function: str = ''
    gear_id: str = ''
    gear_type: str = ''

    @property
    def spare(self) -> bool:
        n = self.name.strip().upper()
        return not n or n.startswith(('SPARE', 'SAPRE')) or self.gear_type.upper() == 'SPARE'


def _norm(h) -> str:
    return re.sub(r'\s+', ' ', str(h or '').replace('\n', ' ')).strip().upper()


def _find_header(rows: List[List[str]]):
    for i, row in enumerate(rows[:15]):
        cols = {}
        heads = [_norm(c) for c in row]
        for key, names in HEADERS.items():
            for j, h in enumerate(heads):
                if h in names and key not in cols:
                    cols[key] = j
        if 'bit' in cols and 'name' in cols:
            return i, cols
    return None, {}


def _rows_csv(data: bytes) -> List[List[str]]:
    for enc in ('utf-8-sig', 'cp1252', 'latin-1'):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    return list(csv.reader(io.StringIO(text)))


def _rows_xlsx(path: str) -> List[List[str]]:
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    names = {n.upper(): n for n in wb.sheetnames}
    order = [names[n] for n in SHEET_NAMES if n in names] + list(wb.sheetnames)
    for sn in order:
        ws = wb[sn]
        rows = [['' if v is None else str(v) for v in r] for r in ws.iter_rows(values_only=True)]
        if _find_header(rows)[0] is not None:
            wb.close()
            return rows
    wb.close()
    return []


def _rows_xls(path: str) -> List[List[str]]:
    import pandas as pd
    for sn, df in pd.read_excel(path, sheet_name=None, header=None, dtype=str).items():
        rows = df.fillna('').astype(str).values.tolist()
        if _find_header(rows)[0] is not None:
            return rows
    return []


def read_contacts(path: str) -> List[Contact]:
    ext = os.path.splitext(path)[1].lower()
    if ext in ('.xlsx', '.xlsm'):
        rows = _rows_xlsx(path)
    elif ext in ('.xls', '.ods'):
        rows = _rows_xls(path)
    else:
        with open(path, 'rb') as f:
            rows = _rows_csv(f.read())
    hi, cols = _find_header(rows)
    if hi is None:
        raise ValueError(f'{os.path.basename(path)}: no header with a bit number and a relay name column found')
    out = []
    for row in rows[hi + 1:]:
        def get(k):
            j = cols.get(k)
            return str(row[j]).strip() if j is not None and j < len(row) and row[j] is not None else ''
        b = get('bit')
        try:
            bit = int(float(b))
        except ValueError:
            continue
        c = Contact(dl=re.sub(r'\.0$', '', get('dl')), location=get('location'), bit=bit, name=get('name'),
                    asset=get('asset'), sub_asset=get('sub_asset'), relay_type=get('relay_type'),
                    function=get('function'), gear_id=get('gear_id'), gear_type=get('gear_type'))
        if not c.gear_type:
            c.gear_type, c.gear_id = classify(c.name)
        out.append(c)
    return out


def stations(contacts: List[Contact]) -> List[Dict]:
    """Location + logger, with how many bits are live."""
    seen: Dict[tuple, Dict] = {}
    for c in contacts:
        k = (c.location, c.dl)
        d = seen.setdefault(k, {'location': c.location, 'dl': c.dl, 'bits': 0, 'live': 0})
        d['bits'] += 1
        d['live'] += 0 if c.spare else 1
    return list(seen.values())


def select(contacts: List[Contact], location: str, dl: Optional[str] = None) -> List[Contact]:
    loc = location.strip().upper()
    out = [c for c in contacts if c.location.strip().upper() == loc]
    if dl:
        want = str(dl).strip().lstrip('0') or '0'
        out = [c for c in out if (c.dl.strip().lstrip('0') or '0') == want]
    return out


def classify(name: str):
    """Gear type and gear id from a relay name, for contact lists that carry neither."""
    n = name.strip().upper()
    if not n or n.startswith(('SPARE', 'SAPRE')):
        return 'SPARE', ''
    m = re.match(r'^(.+?)\s*TPR$', n)
    if m and not re.search(r'AXT|VPR|PPR', n):
        return 'Track Circuit', re.sub(r'\s+', '', m.group(1)) + 'T'
    if re.search(r'VPR|PPR|AXT|HADAC|MSDAC|SSDAC', n):
        return 'HASSDAC', n
    m = re.match(r'^(\d{3})(?:\s*[-_]\s*(\d{3}))?[\s_\-]*\(?[NR]?\)?\s*W', n)
    if m:
        return 'Point', f'{m.group(1)}-{m.group(2)}' if m.group(2) else m.group(1)
    if re.search(r'(^|[\s_-])(H|D|HH|R|U)?(E?C?P?R)$', n) and re.match(r'^(SH\s?\d+|CO\d+|DD|UD|GS\d+|\d+)[\s_\-]*[A-Z]', n):
        return 'Signal', re.match(r'^(SH\s?\d+|CO\d+|DD|UD|GS\d+|\d+)', n).group(1).replace(' ', '')
    if re.search(r'ELD|IPS|INVERTER|MAINS|DOD|SMR|CHARGER|DC-DC|TFBC|SPD', n):
        return 'Power / IPS / ELD', ''
    if re.search(r'UFSBI|BPAC|TGT|TCF|BLOCK|MEDIA', n):
        return 'Block', ''
    if re.match(r'^LC\s?\d+', n):
        return 'LC Gate', re.match(r'^(LC\s?\d+)', n).group(1).replace(' ', '')
    return 'Station / Panel / Misc', ''


# S-99 fault templates: key -> (category, fault name, class, spec page).  Only names and classes:
# the logic text comes from the Fault_Templates sheet when it is given.
def read_templates(path: Optional[str]) -> Dict[str, Dict[str, str]]:
    """Fault_Templates sheet of the generator workbook (or a CSV of it): Lookup_Key -> fields."""
    if not path:
        return {}
    ext = os.path.splitext(path)[1].lower()
    if ext in ('.xlsx', '.xlsm'):
        from openpyxl import load_workbook
        wb = load_workbook(path, read_only=True, data_only=True)
        sheet = next((n for n in wb.sheetnames if n.upper() == 'FAULT_TEMPLATES'), None)
        if sheet is None:
            wb.close()
            return {}
        rows = [['' if v is None else str(v) for v in r] for r in wb[sheet].iter_rows(values_only=True)]
        wb.close()
    else:
        with open(path, 'rb') as f:
            rows = _rows_csv(f.read())
    hi = next((i for i, r in enumerate(rows[:10]) if any(_norm(c) == 'LOOKUP_KEY' for c in r)), None)
    if hi is None:
        return {}
    head = [_norm(c) for c in rows[hi]]
    idx = {h: j for j, h in enumerate(head)}
    out = {}
    for r in rows[hi + 1:]:
        def g(h):
            j = idx.get(h)
            return str(r[j]).strip() if j is not None and j < len(r) else ''
        key = g('LOOKUP_KEY')
        if key:
            out[key] = {'category': g('CATEGORY'), 'name': g('FAULT NAME'), 'class': g('CLASSIFICATION'),
                        'page': g('SPEC PAGE'), 'logic': g('FAULT LOGIC')}
    return out

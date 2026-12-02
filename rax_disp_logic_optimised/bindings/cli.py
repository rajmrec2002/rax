"""
rax-bindings: build a station's S-99 role bindings from its contact sheet and mini diagram.

    rax-bindings CONTACTS --list
    rax-bindings CONTACTS --station TST --sip TST_SIP.pdf [--dl 5] [--templates T.xlsx]
                 [--overrides fixes.csv] [-o OUT_DIR]
"""

import argparse
import json
import sys


def main(argv=None):
    ap = argparse.ArgumentParser(prog='rax-bindings', description=__doc__.split('\n\n')[0])
    ap.add_argument('contacts', help='contact sheet: the generator workbook (.xlsx), its All_Raw_Contacts as .csv, or one logger\'s list')
    ap.add_argument('--list', action='store_true', help='list the locations / loggers in the file and stop')
    ap.add_argument('--station', help='location code as written in the contact sheet, e.g. TST')
    ap.add_argument('--dl', help='data logger number, when the location has more than one')
    ap.add_argument('--sip', help='mini diagram / SIP of the station (vector PDF)')
    ap.add_argument('--page', type=int, default=1, help='page of the PDF with the yard (default 1)')
    ap.add_argument('--templates', help='Fault_Templates sheet (.xlsx or .csv); default: from the contacts workbook')
    ap.add_argument('--overrides', help='engineer corrections: CSV of bit, gear, gear_type, role, confidence, true_when, note')
    ap.add_argument('-o', '--out', default='.', help='output folder (default: here)')
    a = ap.parse_args(argv)
    from .pipeline import list_stations, run
    if a.list:
        for s in list_stations(a.contacts):
            print(f"{s['location']:<28} DL {s['dl']:<6} {s['live']:>5} live of {s['bits']}")
        return 0
    if not a.station:
        ap.error('--station is needed (use --list to see the locations)')
    try:
        out = run(a.contacts, a.station, a.out, dl=a.dl, sip_path=a.sip, templates_path=a.templates,
                  overrides_path=a.overrides, sip_page=a.page, progress=lambda m: print('..', m, file=sys.stderr))
    except ValueError as e:
        print(f'rax-bindings: {e}', file=sys.stderr)
        return 2
    print(json.dumps(out, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())

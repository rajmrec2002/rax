"""
rax-movements: every movement of a station and which can run at the same time.

    rax-movements --mini BOOK.pdf --page 12 [--chainage STN_CH.csv] [--station STN] [-o OUT]
    rax-movements --model STN_model.json [-o OUT]          (a model from an earlier run, corrected)
    rax-movements --sip STN_SIP.pdf [--page 1] [-o OUT]    (scanned SIP read by Claude; RAX_SIP_AI=1)
"""

import argparse
import json
import sys


def main(argv=None):
    ap = argparse.ArgumentParser(prog='rax-movements', description=__doc__.split('\n\n')[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument('--mini', help='mini diagram drawn in CAD (vector PDF)')
    src.add_argument('--model', help='station model JSON (from an earlier run, corrected by hand)')
    src.add_argument('--sip', help='SIP / completion signalling plan PDF, read by Claude (needs RAX_SIP_AI=1)')
    ap.add_argument('--page', type=int, default=1, help='page of the PDF (default 1)')
    ap.add_argument('--chainage', help='chainage file GR_NO, GR_CH (as for the dispensation app)')
    ap.add_argument('--station', default='', help='station name for the outputs')
    ap.add_argument('-o', '--out', default='.', help='output folder (default: here)')
    a = ap.parse_args(argv)
    from .pipeline import run
    try:
        out = run(a.out, model_json=a.model, mini_pdf=a.mini, page=a.page, sip_pdf=a.sip, chainage=a.chainage,
                  station=a.station, progress=lambda s: print('..', s, file=sys.stderr))
    except (ValueError, RuntimeError, OSError) as e:
        print(f'rax-movements: {e}', file=sys.stderr)
        return 2
    print(json.dumps(out, indent=1, ensure_ascii=False))
    return 1 if out.get('problems') else 0


if __name__ == '__main__':
    sys.exit(main())

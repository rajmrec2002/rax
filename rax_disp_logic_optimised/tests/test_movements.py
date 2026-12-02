"""Movements: station model, movement search, simultaneous pairs, outputs, SIP reader (OCR), CLI, server."""
import copy
import csv
import json
import os

import pytest

pytest.importorskip('reportlab')

from sip_fixture import EXPECTED_ROUTES, make_sip  # noqa: E402

from rax_disp_logic_optimised.movements import model as M  # noqa: E402
from rax_disp_logic_optimised.movements.analyse import analyse  # noqa: E402
from rax_disp_logic_optimised.movements.from_mini import from_mini_pdf  # noqa: E402
from rax_disp_logic_optimised.movements.pipeline import run  # noqa: E402


def _sig(name, kind, line, at, reads, starts=None):
    return {'name': name, 'kind': kind, 'line': line, 'at': at, 'reads': reads,
            'starts_movements': kind in M.STARTS if starts is None else starts, 'chainage': at, 'source': 'test'}


def small_model():
    """Main line L1 (trains left to right, block at both ends) and loop L2 (dead ends), two crossovers."""
    m = M.empty('TST', axis='chainage')
    m['lines'] = [
        {'id': 'L1', 'name': 'DN MAIN', 'kind': 'main', 'traffic': 'right',
         'left_end': {'type': 'block', 'name': 'AAA-TST'}, 'right_end': {'type': 'block', 'name': 'TST-BBB'},
         'tracks': [{'name': '1T', 'from': -600, 'to': -400}, {'name': '101T', 'from': -400, 'to': -200},
                    {'name': '3T', 'from': -200, 'to': 200}, {'name': '103T', 'from': 200, 'to': 400},
                    {'name': '5T', 'from': 400, 'to': 600}]},
        {'id': 'L2', 'name': 'LOOP', 'kind': 'loop', 'traffic': 'both',
         'left_end': {'type': 'dead end', 'name': ''}, 'right_end': {'type': 'dead end', 'name': ''},
         'tracks': [{'name': '102T', 'from': -350, 'to': -200}, {'name': '4T', 'from': -200, 'to': 200},
                    {'name': '104T', 'from': 200, 'to': 350}]},
    ]
    m['points'] = [
        {'gear': '101/102', 'tws': False, 'ends': [{'point': '101', 'line': 'L1', 'at': -300, 'chainage': -300},
                                                   {'point': '102', 'line': 'L2', 'at': -250, 'chainage': -250}]},
        {'gear': '103/104', 'tws': False, 'ends': [{'point': '104', 'line': 'L2', 'at': 250, 'chainage': 250},
                                                   {'point': '103', 'line': 'L1', 'at': 300, 'chainage': 300}]},
    ]
    m['signals'] = [
        _sig('S1', 'home', 'L1', -400, 'right'), _sig('CO1', 'calling-on', 'L1', -400, 'right'),
        _sig('S3', 'starter', 'L1', 200, 'right'), _sig('S4', 'starter', 'L2', 200, 'right'),
        _sig('SH7', 'shunt', 'L2', 200, 'left'), _sig('SB1', 'stop board', 'L1', -400, 'left'),
        _sig('DD', 'distant', 'L1', -600, 'right'),
    ]
    m['overlaps'] = [
        {'signal': 'S3', 'name': 'OV 3', 'to': 'dead end', 'length': 200, 'tracks': ['103T'], 'points_normal': ['103/104'], 'points_reverse': []},
        {'signal': 'S4', 'name': 'OV1 4', 'to': 'dead end', 'length': 150, 'tracks': ['104T'], 'points_normal': ['103/104'], 'points_reverse': []},
        {'signal': 'S4', 'name': 'OV2 4', 'to': 'S3', 'length': 200, 'tracks': ['104T', '103T'], 'points_normal': [], 'points_reverse': ['103/104']},
    ]
    return m


def by_route(res):
    return {(x['frm'], x['to']): x for x in res['movements']}


def pair(res, a, b):
    r = by_route(res)
    i, j = r[a]['id'], r[b]['id']
    return res['pairs'].get(f'{i}|{j}') or res['pairs'][f'{j}|{i}']


def test_movements_of_small_model():
    res = analyse(small_model())
    assert set(by_route(res)) == {('S1', 'S3'), ('S1', 'S4'), ('CO1', 'S3'), ('CO1', 'S4'), ('S3', 'block TST-BBB'),
                                  ('S4', 'block TST-BBB'), ('SH7', 'SB1')}
    r = by_route(res)
    assert r[('S1', 'S4')]['points'] == [('101/102', 'R')] and r[('S1', 'S4')]['tracks'] == ['101T', '102T', '4T']
    assert r[('S1', 'S3')]['points'] == [('101/102', 'N')] and r[('S1', 'S3')]['length'] == 600
    assert r[('SH7', 'SB1')]['tracks'] == ['4T', '102T', '101T'] and r[('SH7', 'SB1')]['kind'] == 'shunt'
    assert all(x['frm'] not in ('SB1', 'DD') for x in res['movements'])        # stop boards and distants start nothing
    assert [o['name'] for o in r[('S1', 'S4')]['overlaps']] == ['OV1 4', 'OV2 4'] and r[('CO1', 'S4')]['overlaps'] == []


def test_pairs_of_small_model():
    res = analyse(small_model())
    assert pair(res, ('S1', 'S3'), ('S1', 'S4'))[0] == 'CONFLICT'                 # same signal
    assert 'same signal post (S1/CO1)' in pair(res, ('S1', 'S3'), ('CO1', 'S4'))[1]
    assert pair(res, ('S1', 'S3'), ('S3', 'block TST-BBB'))[0] == 'RUN-THROUGH'
    w = pair(res, ('S3', 'block TST-BBB'), ('S4', 'block TST-BBB'))
    assert w[0] == 'CONFLICT' and 'same block section' in w[1] and 'points 103/104 N v R' in w[1]
    s, why = pair(res, ('S1', 'S4'), ('S3', 'block TST-BBB'))                    # only with S4's dead-end overlap
    assert s == 'SIMULTANEOUS' and why == ['only with S1→S4 on OV1 4']
    assert pair(res, ('SH7', 'SB1'), ('S1', 'S3'))[0] == 'CONFLICT'               # 101T in both
    assert len(res['sets'][0]) >= 2 and all(len(c) == len(res['sets'][0]) for c in res['sets'])


def test_route_arrows_and_assumed_overlap():
    m = small_model()
    m['route_arrows'] = [{'line': 'L1', 'signals': ['S1', 'CO1']}, {'line': 'L2', 'signals': ['CO1']}]
    res = analyse(m)
    assert ('S1', 'S4') not in by_route(res) and ('CO1', 'S4') in by_route(res)
    assert any('S1 → S4' in n and 'route arrows' in n for n in res['notes'])
    m = small_model()
    m['overlaps'] = []
    res = analyse(m)
    ov = by_route(res)[('S1', 'S3')]['overlaps']
    assert ov and ov[0]['assumed'] and ov[0]['tracks'] == ['103T'] and any('assumed' in n for n in res['notes'])


def test_model_validation():
    m = small_model()
    m['signals'].append(dict(m['signals'][0]))
    m['points'][0]['ends'][0]['line'] = 'L9'
    p = M.validate(m)
    assert any('S1 appears more than once' in x for x in p) and any('L9' in x for x in p)


@pytest.fixture(scope='module')
def tst_pdf(tmp_path_factory):
    p = str(tmp_path_factory.mktemp('mv') / 'TST_SIP.pdf')
    make_sip(p)
    return p


def test_from_mini_diagram(tst_pdf, tmp_path):
    ch = tmp_path / 'ch.csv'
    ch.write_text('GR_NO,GR_CH\nS1,-500\nS3,300\nPT101,-350\nWB,-900\n')
    m = from_mini_pdf(tst_pdf, station='TST', chainage=str(ch))
    assert M.validate(m) == []
    kinds = {s['name']: s['kind'] for s in m['signals']}
    assert kinds == {'S1': 'home', 'S3': 'advanced starter', 'S5': 'starter', 'S2': 'home', 'S4': 'advanced starter'}
    assert {ln['id']: ln['traffic'] for ln in m['lines']} == {'L1': 'left', 'L2': 'right', 'L3': 'right'}
    assert next(s for s in m['signals'] if s['name'] == 'S1')['chainage'] == -500
    assert any(e['chainage'] == -350 for pt in m['points'] for e in pt['ends'] if e['point'] == '101')
    assert any(g['name'] == 'WB' for g in m['other_gears'])
    res = analyse(m)
    got = {(x['frm'].lstrip('S'), 'S' + x['to'][1:] if x['to'].startswith('S') else 'block section',
            tuple(g for g, p in x['points'] if p == 'N'), tuple(g for g, p in x['points'] if p == 'R')) for x in res['movements']}
    want = {(f, t, tuple(g.replace('-', '/') for g in n), tuple(g.replace('-', '/') for g in r)) for f, t, n, r in EXPECTED_ROUTES}
    assert got == want
    assert by_route(res)[('S1', 'S3')]['length'] == 800


def test_pipeline_outputs(tmp_path):
    mp = tmp_path / 'm.json'
    M.save(small_model(), str(mp))
    s = run(str(tmp_path / 'out'), model_json=str(mp))
    assert s['movements'] == 7 and not s['problems']
    assert sorted(s['files']) == sorted(['TST_model.json', 'TST_movements.xlsx', 'TST_draft_TOC.xlsx', 'TST_diagram.svg',
                                         'TST_results.json', 'TST_CH.csv'])
    out = tmp_path / 'out'
    rows = list(csv.reader(open(out / 'TST_CH.csv')))
    assert rows[0] == ['GR_NO', 'GR_CH'] and ['S1', '-400'] in rows and ['PT103', '300'] in rows
    from rax_disp_logic_optimised.io.preprocessor import read_toc_file
    toc = read_toc_file(str(out / 'TST_draft_TOC.xlsx'))
    s1s4 = toc[(toc['FROM'] == 'S1') & (toc['TO'] == 'S4')]
    assert len(s1s4) == 2 and set(s1s4['OV-SET']) == {'OV1 4', 'OV2 4'} and set(s1s4['RT-PT-R']) == {'101/102R'}
    assert 'SH7' in (out / 'TST_diagram.svg').read_text() and '<svg' in (out / 'TST_diagram.svg').read_text()
    from openpyxl import load_workbook
    wb = load_workbook(out / 'TST_movements.xlsx', read_only=True)
    assert {'Summary', 'Movements', 'Matrix', 'Pairs', 'Largest sets', 'Signals', 'Chainage'} <= set(wb.sheetnames)
    wb.close()
    again = json.load(open(out / 'TST_results.json'))
    assert again['model']['station']['name'] == 'TST' and len(again['movements']) == 7
    s2 = run(str(tmp_path / 'out2'), model_json=str(out / 'TST_results.json'))      # a results file loads as a model
    assert s2['movements'] == 7


def test_pipeline_stops_on_a_bad_model(tmp_path):
    m = small_model()
    m['lines'][0]['tracks'] = []
    mp = tmp_path / 'bad.json'
    json.dump(m, open(mp, 'w'))
    with pytest.raises(ValueError, match='no track circuits'):
        run(str(tmp_path / 'o'), model_json=str(mp))


# ---------------------------------------------------------------- SIP read with image processing and OCR
def _sip_ok():
    from rax_disp_logic_optimised.movements.sip_scan import available
    return available()[0]


@pytest.fixture(scope='module')
def sip_scan_pdf(tmp_path_factory):
    if not _sip_ok():
        pytest.skip('SIP reader needs opencv, pytesseract, pypdfium2 and the Tesseract program')
    from sip_scan_fixture import make_sip as make_sip_drawing
    p = str(tmp_path_factory.mktemp('sip') / 'TST_SIP.pdf')
    make_sip_drawing(p)
    return p


@pytest.fixture(scope='module')
def sip_model(sip_scan_pdf, tmp_path_factory):
    from rax_disp_logic_optimised.movements.sip_scan import read_sip
    check = str(tmp_path_factory.mktemp('chk') / 'check.png')
    return read_sip(sip_scan_pdf, station='TST', check_path=check), check


def test_sip_strip_points_and_tables(sip_model):
    m, check = sip_model
    assert M.validate(m) == [] and os.path.getsize(check) > 1000
    ch = {s['name']: s['chainage'] for s in m['signals']}
    assert ch == {'S1': -655.0, 'S3': 345.0, 'S5': 245.0, 'S2': 605.0, 'S4': -595.0, 'DSH09': 425.0}
    xo = {p['gear']: sorted((e['point'], e['line'], e['chainage']) for e in p['ends']) for p in m['points']}
    assert xo == {'101/102': [('101', 'L2', -450.0), ('102', 'L3', -300.0)],
                  '103/104': [('103', 'L2', 400.0), ('104', 'L3', 300.0)]}
    assert m['ch_table'] == [{'ch': 'CH1', 'points': ['101', '102']}, {'ch': 'CH2', 'points': ['103', '104']}]
    assert m['overlaps'] == [{'signal': 'S5', 'name': 'OV1 5', 'to': 'dead end', 'length': 200.0, 'tracks': ['104T'],
                              'points_normal': ['103/104'], 'points_reverse': []}]


def test_sip_lines_and_signals(sip_model):
    m, _ = sip_model
    assert [(ln['id'], ln['traffic'], ln['left_end']['type'], ln['right_end']['type']) for ln in m['lines']] == \
        [('L1', 'left', 'block', 'block'), ('L2', 'right', 'block', 'block'), ('L3', 'right', 'line end', 'dead end')]
    names = [[t['name'] for t in ln['tracks']] for ln in m['lines']]
    assert names[0] == ['11T', '12T', '13T'] and names[1] == ['1T', '101T', '3T', '103T', '5T'] and names[2][1:] == ['6T', '104T']
    sig = {s['name']: (s['kind'], s['line'], s['reads'], s['starts_movements']) for s in m['signals']}
    assert sig == {'S1': ('home', 'L2', 'right', True), 'S3': ('advanced starter', 'L2', 'right', True),
                   'S5': ('starter', 'L3', 'right', True), 'S2': ('home', 'L1', 'left', True),
                   'S4': ('advanced starter', 'L1', 'left', True), 'DSH09': ('stop board', 'L3', 'right', False)}
    assert {'line': 'L3', 'signals': ['S1']} in m['route_arrows']


def test_sip_movements(sip_model):
    m, _ = sip_model
    res = analyse(copy.deepcopy(m))
    got = {(x['frm'], x['to'], tuple(x['points'])) for x in res['movements']}
    assert got == {('S1', 'S3', (('101/102', 'N'),)), ('S1', 'S5', (('101/102', 'R'),)), ('S2', 'S4', ()),
                   ('S3', 'block right', (('103/104', 'N'),)), ('S4', 'block left', ()), ('S5', 'block right', (('103/104', 'R'),))}
    assert by_route(res)[('S1', 'S5')]['tracks'] == ['101T', '102T', '6T']


def test_sip_parsing_helpers():
    from rax_disp_logic_optimised.movements import sip_scan as SS
    assert SS.parse_strip_name('$12,14') == ('signal', ['S12', 'S14'])
    assert SS.parse_strip_name('S16,SH8') == ('signal', ['S16', 'SH8'])
    assert SS.parse_strip_name('DSH-03,04') == ('signal', ['DSH03', 'DSH04'])
    assert SS.parse_strip_name('—PTNo.115_') == ('point', ['115'])
    assert SS.parse_strip_name('DIEND')[0] == 'dead end' and SS.parse_strip_name('D/END')[0] == 'dead end'
    assert SS.parse_strip_name('=M L.No.1 & 2')[0] == 'fouling mark'
    assert SS.parse_strip_name('L.C.92') == ('lc gate', ['92'])
    assert SS._value('463.50.') == 463.5 and SS._value('46350') == 463.5 and SS._value('abc') is None
    assert SS.norm_signal('Co.46') == 'CO46' and SS.norm_signal('GS -4') == 'GS4'


def test_cli(tst_pdf, tmp_path, capsys):
    from rax_disp_logic_optimised.movements import cli
    assert cli.main(['--mini', tst_pdf, '--station', 'TST', '-o', str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)['movements'] == 6
    assert cli.main(['--model', str(tmp_path / 'nope.json'), '-o', str(tmp_path)]) == 2
    assert 'nope.json' in capsys.readouterr().err


# ---------------------------------------------------------------- server
@pytest.fixture
def client(tmp_path, monkeypatch):
    pytest.importorskip('fastapi')
    pytest.importorskip('httpx')
    from fastapi.testclient import TestClient
    from rax_disp_logic_optimised.server.app import create_app
    from rax_disp_logic_optimised.server.config import ServerConfig
    cfg = ServerConfig(host='127.0.0.1', port=0, data_dir=str(tmp_path / 'srv'), workers=1, token='k', keep_days=0)
    with TestClient(create_app(cfg)) as c:
        yield c


def test_server_page_and_runs(client, tst_pdf, tmp_path):
    page = client.get('/movements')
    assert page.status_code == 200 and 'Movements' in page.text and '{{' not in page.text
    assert 'href="/movements"' in client.get('/').text and 'href="/movements"' in client.get('/bindings').text
    h = {'Authorization': 'Bearer k'}
    assert client.get('/api/movements/info').status_code == 401
    with open(tst_pdf, 'rb') as f:
        r = client.post('/api/movements/run', headers=h, data={'source': 'mini', 'station': 'TST'},
                        files={'pdf': ('TST_SIP.pdf', f.read(), 'application/pdf')})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j['movements'] == 6 and 'TST_draft_TOC.xlsx' in j['files']
    svg = client.get(f"/api/movements/runs/{j['id']}/files/TST_diagram.svg?token=k")
    assert svg.status_code == 200 and b'<svg' in svg.content
    assert client.get(f"/api/movements/runs/{j['id']}/download", headers=h).content[:2] == b'PK'
    mp = tmp_path / 'm.json'
    M.save(small_model(), str(mp))
    r = client.post('/api/movements/run', headers=h, data={'source': 'model'}, files={'model': ('m.json', mp.read_bytes())})
    assert r.status_code == 200 and r.json()['movements'] == 7
    assert len(client.get('/api/movements/runs', headers=h).json()) == 2


def test_server_reads_a_sip(client, sip_scan_pdf):
    h = {'Authorization': 'Bearer k'}
    with open(sip_scan_pdf, 'rb') as f:
        r = client.post('/api/movements/run', headers=h, data={'source': 'sip', 'station': 'TST'},
                        files={'pdf': ('TST_SIP.pdf', f.read(), 'application/pdf')})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j['movements'] == 6 and 'TST_SIP_check.png' in j['files'] and 'TST_CH.csv' in j['files']
    info = client.get('/api/movements/info', headers=h).json()
    assert info['sip'] is _sip_ok()
    if not info['sip']:
        with open(tst_pdf, 'rb') as f:
            r = client.post('/api/movements/run', headers=h, data={'source': 'sip'}, files={'pdf': ('s.pdf', f.read())})
        assert r.status_code == 503
    assert client.post('/api/movements/run', headers=h, data={'source': 'mini'}).status_code == 400
    assert client.delete(f"/api/movements/runs/{j['id']}", headers=h).status_code == 204
    assert client.get(f"/api/movements/runs/{j['id']}/files/TST_model.json", headers=h).status_code == 404


def test_small_model_is_not_changed_by_analysis():
    m = small_model()
    before = copy.deepcopy(m)
    analyse(m)
    assert m == before
    assert os.path.basename(__file__) == 'test_movements.py'

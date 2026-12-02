"""S-99 bindings: mini diagram reader, binder, coverage, outputs, command line and server page."""
import csv
import json
import os

import pytest

pytest.importorskip('reportlab')

from sip_fixture import EXPECTED_ROUTES, make_contacts, make_sip  # noqa: E402

from rax_disp_logic_optimised.bindings import cli  # noqa: E402
from rax_disp_logic_optimised.bindings.binder import bind  # noqa: E402
from rax_disp_logic_optimised.bindings.contacts import classify, read_contacts, select  # noqa: E402
from rax_disp_logic_optimised.bindings.coverage import coverage, join_layout  # noqa: E402
from rax_disp_logic_optimised.bindings.pipeline import list_stations, run  # noqa: E402
from rax_disp_logic_optimised.bindings.sip import read_sip  # noqa: E402


@pytest.fixture(scope='module')
def station(tmp_path_factory):
    d = tmp_path_factory.mktemp('tst')
    sip, contacts = str(d / 'TST_SIP.pdf'), str(d / 'contacts.csv')
    make_sip(sip)
    make_contacts(contacts)
    return sip, contacts


def test_sip_lines_tracks_points(station):
    lay = read_sip(station[0])
    assert [ln.colour for ln in lay.lines] == ['green', 'green', 'blue']
    assert [t.label for t in lay.line_tracks(1)] == ['1T', '101T', '3T', '103T', '5T']
    assert lay.neighbours('3T') == ('101T', '103T')
    assert lay.neighbours('1T') == ('block section', '101T')
    assert lay.neighbours('102T') == ('line end', '6T')
    assert sorted(x.gear for x in lay.crossovers) == ['101-102', '103-104']
    assert lay.ch_table == {1: ['101', '102'], 2: ['103', '104']}
    assert lay.warnings == []


def test_sip_signals_and_routes(station):
    lay = read_sip(station[0])
    s = {k: (v.faces, v.rear, v.first) for k, v in lay.signals.items()}
    assert s == {'1': ('right', '1T', '101T'), '3': ('right', '3T', '103T'), '5': ('right', '6T', '104T'),
                 '2': ('left', '13T', '12T'), '4': ('left', '12T', '11T')}
    got = {(r.frm, r.to, tuple(r.normal), tuple(r.reverse)) for r in lay.routes}
    assert got == EXPECTED_ROUTES
    loop = next(r for r in lay.routes if r.frm == '1' and r.to == 'S5')
    assert loop.tracks[:2] == ['101T', '102T']


def test_sip_on_another_paper_size(tmp_path):
    from reportlab.lib.pagesizes import A2, landscape
    p = str(tmp_path / 'big.pdf')
    make_sip(p, pagesize=landscape(A2))
    assert {(r.frm, r.to) for r in read_sip(p).routes} == {(f, t) for f, t, _, _ in EXPECTED_ROUTES}


def test_sip_signal_on_line_without_tracks(tmp_path):
    p = str(tmp_path / 'strip.pdf')
    make_sip(p, strip=True)                  # used to stop with IndexError in the route search
    lay = read_sip(p)
    assert '7' in lay.signals and {(r.frm, r.to) for r in lay.routes} >= {(f, t) for f, t, _, _ in EXPECTED_ROUTES}


def test_contacts_and_classify(station):
    cs = read_contacts(station[1])
    assert {(s['location'], s['dl'], s['live']) for s in list_stations(station[1])} == {('TST', '5', 32), ('OTH', '7', 1)}
    assert len(select(cs, 'tst')) == 34 and len(select(cs, 'TST', '05')) == 34 and not select(cs, 'TST', '7')
    assert classify('3 TPR') == ('Track Circuit', '3T')
    assert classify('101-102 NWKR') == ('Point', '101-102')
    assert classify('1 HECR')[0] == 'Signal'
    assert classify('SPARE')[0] == 'SPARE'


def test_bind_roles_and_axle_counter_merge(station):
    lay = read_sip(station[0])
    res = bind('TST', select(read_contacts(station[1]), 'TST'), lay.ch_table)
    roles = res.roles()
    assert roles['1']['HECR'] == [14] and roles['1']['DR'] == [13]
    assert roles['101-102']['NWKR'] == [24] and roles['101-102']['RWKR'] == [25]
    assert roles['3T']['TPR'] == [3]
    ac = res.gears['AXLE COUNTER ABC UP']
    assert ac.bits == 4 and roles['AXLE COUNTER ABC UP']['PPR2'] == [31]
    assert any('31' in n and 'ABC UP' in n for n in res.notes)
    ask = [b for b in res.bindings if b.confidence == 'ASK']
    assert [b.bit for b in ask] == [32]
    assert res.live == 32 and res.spare == 2


def test_overrides_win(station, tmp_path):
    ov = tmp_path / 'fix.csv'
    ov.write_text('dl,bit,gear,gear_type,role,confidence,true_when,note\n5,32,1,Signal,RECR,EXACT,UP,checked on site\n')
    from rax_disp_logic_optimised.bindings.binder import read_overrides
    res = bind('TST', select(read_contacts(station[1]), 'TST'), {}, read_overrides(str(ov)))
    b = next(b for b in res.bindings if b.bit == 32)
    assert (b.gear, b.role, b.confidence, b.note) == ('1', 'RECR', 'EXACT', 'checked on site')


def test_coverage_with_and_without_layout(station):
    lay = read_sip(station[0])
    res = bind('TST', select(read_contacts(station[1]), 'TST'), lay.ch_table)
    cov, _ = coverage(res, join_layout(lay, res, 'TST_SIP.pdf'))
    st = {c['status'] for c in cov}
    assert 'ARMED' in st and 'NEEDS LAYOUT' not in {c['status'] for c in cov if c['gear'] == '3T'}
    cov0, _ = coverage(res, join_layout(None, res, ''))
    assert any(c['status'] == 'NEEDS LAYOUT' for c in cov0)


def test_pipeline_outputs(station, tmp_path):
    sip, contacts = station
    out = tmp_path / 'out'
    s = run(contacts, 'TST', str(out), sip_path=sip)
    assert s['station'] == 'TST' and s['dl'] == '5' and s['routes'] == 6 and s['bindings'] == 32
    assert sorted(s['files']) == sorted(os.listdir(out)) == ['TST_DL5_S99_bindings.xlsx', 'TST_DL5_binding_pack.json',
                                                             'TST_DL5_overrides_ASK.csv']
    pack = json.load(open(out / 'TST_DL5_binding_pack.json', encoding='utf-8'))
    assert pack['format'] == 'rax-s99-binding-pack' and pack['station'] == 'TST'
    assert {x['role'] for x in pack['sources']} == {'contacts', 'mini diagram'}
    assert len(pack['layout']['routes']) == 6 and len(pack['bits']) == 32
    with open(out / 'TST_DL5_overrides_ASK.csv', encoding='utf-8') as f:
        rows = list(csv.DictReader(f))
    assert [r['bit'] for r in rows] == ['32']
    from openpyxl import load_workbook
    wb = load_workbook(out / 'TST_DL5_S99_bindings.xlsx', read_only=True)
    assert {'Summary', 'Bindings', 'Coverage', 'Issues', 'Routes'} <= set(wb.sheetnames)
    wb.close()


def test_pipeline_errors(station, tmp_path):
    with pytest.raises(ValueError, match='Locations in the file: OTH, TST'):
        run(station[1], 'XYZ', str(tmp_path))
    s = run(station[1], 'TST', str(tmp_path))          # no mini diagram: still runs
    assert any('No mini diagram' in w for w in s['warnings']) and s['routes'] == 0


def test_cli(station, tmp_path, capsys):
    assert cli.main([station[1], '--list']) == 0
    assert 'TST' in capsys.readouterr().out
    assert cli.main([station[1], '--station', 'TST', '--sip', station[0], '-o', str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)['routes'] == 6
    assert cli.main([station[1], '--station', 'NOPE', '-o', str(tmp_path)]) == 2


# ---------------------------------------------------------------- server page and API
@pytest.fixture
def client(tmp_path):
    pytest.importorskip('fastapi')
    pytest.importorskip('httpx')
    from fastapi.testclient import TestClient
    from rax_disp_logic_optimised.server.app import create_app
    from rax_disp_logic_optimised.server.config import ServerConfig
    cfg = ServerConfig(host='127.0.0.1', port=0, data_dir=str(tmp_path / 'srv'), workers=1, token='k', keep_days=0)
    with TestClient(create_app(cfg)) as c:
        yield c


def test_server_page_and_run(client, station):
    sip, contacts = station
    page = client.get('/bindings')
    assert page.status_code == 200 and 'S-99 Bindings' in page.text and '{{' not in page.text
    assert 'href="/bindings"' in client.get('/').text            # tab on the dispensation page
    assert client.post('/api/bindings/stations', files={'contacts': ('c.csv', b'x')}).status_code == 401
    h = {'Authorization': 'Bearer k'}
    with open(contacts, 'rb') as f:
        r = client.post('/api/bindings/stations', headers=h, files={'contacts': ('contacts.csv', f.read())})
    assert r.status_code == 200, r.text
    up = r.json()
    assert {s['location'] for s in up['stations']} == {'TST', 'OTH'}
    with open(sip, 'rb') as f:
        r = client.post('/api/bindings/run', headers=h, data={'upload': up['upload'], 'station': 'TST'},
                        files={'sip': ('TST_SIP.pdf', f.read(), 'application/pdf')})
    assert r.status_code == 200, r.text
    run_ = r.json()
    assert run_['routes'] == 6 and len(run_['files']) == 3
    assert [x['id'] for x in client.get('/api/bindings/runs', headers=h).json()] == [run_['id']]
    f = client.get(f"/api/bindings/runs/{run_['id']}/files/TST_DL5_binding_pack.json?token=k")
    assert f.status_code == 200 and f.json()['station'] == 'TST'
    z = client.get(f"/api/bindings/runs/{run_['id']}/download", headers=h)
    assert z.status_code == 200 and z.content[:2] == b'PK'
    assert client.get(f"/api/bindings/runs/{run_['id']}/files/..%2Fmeta.json", headers=h).status_code == 404
    assert client.get('/api/bindings/runs/../files/x', headers=h).status_code == 404
    assert client.delete(f"/api/bindings/runs/{run_['id']}", headers=h).status_code == 204
    assert client.get('/api/bindings/runs', headers=h).json() == []


def test_server_bad_station(client, station):
    h = {'Authorization': 'Bearer k'}
    with open(station[1], 'rb') as f:
        r = client.post('/api/bindings/run', headers=h, data={'station': 'XYZ'},
                        files={'contacts': ('contacts.csv', f.read())})
    assert r.status_code == 422 and 'XYZ' in r.json()['detail']
    r = client.post('/api/bindings/run', headers=h, data={'station': 'TST', 'upload': 'nope'})
    assert r.status_code == 404

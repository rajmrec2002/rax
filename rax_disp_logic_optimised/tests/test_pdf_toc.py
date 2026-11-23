"""TOC drawn as a vector PDF (selection table): read by its grid lines."""
import pandas as pd
import pytest

pytest.importorskip('reportlab')
pytest.importorskip('pdfminer')

from reportlab.lib.pagesizes import A4, landscape  # noqa: E402

import pdf_fixture as F  # noqa: E402
from helpers import NO_END, NO_HS  # noqa: E402
from rax_disp_logic_optimised.io.pdf_toc import (  # noqa: E402
    PdfTocError, check_rows, convert, main, parse_pages, read_selection_table, to_toc_dataframe,
)
from rax_disp_logic_optimised.io.preprocessor import detect_toc_format, read_toc_file  # noqa: E402

LISTS = {'RT-PT-N', 'RT-PT-R', 'RT-TC', 'OV-PT-N', 'OV-PT-R', 'OV-TC', 'ISO', 'ISO-TC'}


def _want(key, text, vertical=False):
    if key in LISTS:
        return ', '.join(t.strip() for t in text.replace('\n', ',').split(',') if t.strip())
    if key == 'REMARKS' and not vertical:
        return text
    return text.replace('\n', ' ')


def _wrong(rows, expected, keys=None, vertical=()):
    bad = []
    for i, (got, exp) in enumerate(zip(rows, expected)):
        for k, v in exp.items():
            if keys is None or k in keys:
                if got.get(k, '') != _want(k, v, (i, k) in vertical):
                    bad.append((i, k, got.get(k, ''), _want(k, v, (i, k) in vertical)))
    return bad


def test_every_cell_read_cover_skipped_split_row_joined(tmp_path):
    rows = F.ROWS * 3
    pdf = F.make_pdf(str(tmp_path / 't.pdf'), rows, rows_per_page=6, split_last=True,
                     vertical_cells={(2, 'REMARKS')})
    t = read_selection_table(pdf)
    assert t.mapping == 'header'
    assert t.pages_read == [2, 3, 4] and t.pages_skipped == [(1, 'no table grid')]
    assert len(t.rows) == 15
    assert _wrong(t.rows, rows, vertical={(2, 'REMARKS')}) == []
    # the row broken over the page end is one row again, and that is reported
    assert any('joined to SR NO 1' in w for _, w in t.warnings)
    assert t.rows[2]['REMARKS'] == 'S3 JKCL2M CO3 JKCL2D'          # written bottom to top
    assert t.rows[0]['PAGE'] == '2'


@pytest.mark.parametrize('kw', [
    dict(repeat_header=False),                      # header on the first page only
    dict(rotate_page=True),                         # page stored portrait, shown landscape
    dict(pagesize=landscape(A4), scale=0.7),        # other paper and scale
    dict(fake_bold=False),
], ids=['no-repeated-header', 'rotated-page', 'a4-scaled', 'no-bold'])
def test_other_drawings_read_the_same(tmp_path, kw):
    rows = F.ROWS * 3
    t = read_selection_table(F.make_pdf(str(tmp_path / 't.pdf'), rows, rows_per_page=6,
                                        split_last=True, **kw))
    assert len(t.rows) == 15 and _wrong(t.rows, rows) == []


def test_columns_found_by_header_not_position(tmp_path):
    # no SIG RTE / CRANK HANDLE / APPROACH LOCK, and isolation before the overlap
    cols = [c for c in F.STANDARD if c[0] not in ('CH', 'AL', 'SIGRTE', 'ISO', 'ISO-TC')]
    iso = [c for c in F.STANDARD if c[0] in ('ISO', 'ISO-TC')]
    j = [c[0] for c in cols].index('OV-SET')
    cols = cols[:j] + iso + cols[j:]
    t = read_selection_table(F.make_pdf(str(tmp_path / 't.pdf'), F.ROWS, columns=cols))
    assert t.mapping == 'header'
    assert 'CH' not in t.columns and t.columns.index('ISO') < t.columns.index('OV-PT-N')
    present = {c[0] for c in cols}
    assert _wrong(t.rows, F.ROWS, keys=present) == []


def test_unreadable_header_assumes_standard_order_and_says_so(tmp_path):
    t = read_selection_table(F.make_pdf(str(tmp_path / 't.pdf'), F.ROWS, labels=False))
    assert t.mapping == 'default'
    assert any('standard 22-column order' in w for _, w in t.warnings)
    assert _wrong(t.rows, F.ROWS) == []


def test_no_table_is_an_error(tmp_path):
    from reportlab.pdfgen import canvas
    p = str(tmp_path / 'blank.pdf')
    c = canvas.Canvas(p); c.drawString(100, 700, 'Notes only'); c.showPage(); c.save()
    with pytest.raises(PdfTocError, match='No selection table rows'):
        read_selection_table(p)


def test_page_ranges():
    assert parse_pages('', 4) == [1, 2, 3, 4]
    assert parse_pages('2-3, 4', 4) == [2, 3, 4]
    assert parse_pages('3-', 5) == [3, 4, 5]
    with pytest.raises(PdfTocError):
        parse_pages('x', 4)


def test_toc_columns_and_route_from_sig_rte(tmp_path):
    rows = [dict(r) for r in F.ROWS]
    rows[0]['UN'] = ''                       # route button missing: taken from SIG RTE S3/A
    t = read_selection_table(F.make_pdf(str(tmp_path / 't.pdf'), rows))
    toc = to_toc_dataframe(t)
    assert list(toc.columns[:4]) == ['FROM', 'TO', 'GN', 'UN']
    assert toc.loc[0, 'UN'] == 'A' and toc.loc[1, 'UN'] == 'DMABM2'
    assert toc.loc[2, 'CH'] == 'CH1' and toc.loc[3, 'YR'] == 'G1' and toc.loc[1, 'HHG'] == 'YY'


def test_rows_the_app_cannot_use_are_listed(tmp_path):
    rows = [dict(r) for r in F.ROWS]
    rows[1]['UN'] = rows[1]['SIGRTE'] = ''
    t = read_selection_table(F.make_pdf(str(tmp_path / 't.pdf'), rows))
    probs = check_rows(t)
    assert any('SR NO 2' in w and 'no route button' in p for w, p in probs)


def test_excel_output_loads_as_formatted_toc(tmp_path):
    pdf = F.make_pdf(str(tmp_path / 't.pdf'), F.ROWS, rows_per_page=3, split_last=True)
    out, t = convert(pdf)
    assert out.endswith('t_TOC.xlsx')
    sheets = pd.read_excel(out, sheet_name=None)
    assert list(sheets) == ['TOC', 'SELECTION TABLE', 'CHECK']
    assert len(sheets['TOC']) == 5 and 'PDF PAGE' in sheets['SELECTION TABLE']
    assert detect_toc_format(out)                # field 01 reads it as a formatted TOC


def test_read_toc_file_uses_the_grid_reader(tmp_path):
    pdf = F.make_pdf(str(tmp_path / 't.pdf'), F.ROWS)
    toc = read_toc_file(pdf)
    assert list(toc['UN']) == ['DMABM1', 'DMABM2', 'JKCL2D', '01D', 'UMAB']
    assert toc.loc[2, 'RT-TC'].startswith('3AT, 3BT, 101T, 102T')


def test_dispensation_run_from_pdf_saves_what_was_read(tmp_path):
    from rax_disp_logic_optimised.processing.pipeline import run_dispensation
    pdf = F.make_pdf(str(tmp_path / 't.pdf'), F.ROWS, rows_per_page=3, split_last=True)
    res = run_dispensation(pdf, str(tmp_path / 'out'), 'TST', NO_HS, NO_END, 18, t_str='T')
    assert 'PDF-TOC' in res.paths
    chk = pd.read_excel(res.paths['TOC-CHECK'])
    assert (chk['SET'] == 'TOC PDF').any()
    assert pd.read_excel(res.paths['SQSH'], index_col=0).shape == (5, 5)


def test_command_line(tmp_path, capsys):
    pdf = F.make_pdf(str(tmp_path / 't.pdf'), F.ROWS)
    assert main([pdf, '-o', str(tmp_path / 'x.xlsx'), '--pages', '2-']) == 0
    assert '5 row(s) from page(s) 2' in capsys.readouterr().out
    assert main([str(tmp_path / 'x.xlsx')]) == 2                # not a PDF: error, no crash

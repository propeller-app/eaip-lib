"""Offline tests for ENR 2.2 MATZ parsing and export.

All page text here is invented; it mirrors the published table shape without
copying any saved NATS page or its rows.
"""

import contextlib
import io
import json
import os
import pathlib
import tempfile
import unittest

from eaip.enr22 import match_icao, parse_enr22
from eaip.export import (MATZ_FAILURES_FILE, MATZ_FILE, export_matz,
                         write_matz_file)
from scripts.export_all import cli


HEADER = (
    '<tr>'
    '<th><p>MATZ Designation/<br/>Mid-point of Longest Runway</p></th>'
    '<th><p>AD<br/>Elevation<br/>(FT)<br/>(AMSL)</p></th>'
    '<th><p>MATZ Core Radius/Limits</p></th>'
    '<th><p>1st Stub<br/>Heading<br/>°T to AD/Distance/Limits</p></th>'
    '<th><p>2nd Stub<br/>Heading<br/>°T to AD/Distance</p></th>'
    '<th><p>Controlling<br/>Aerodrome/ATS unit '
    'callsign/frequency/channel/language</p></th>'
    '<th><p>Hours of applicability</p></th>'
    '<th><p>Remarks</p></th>'
    '</tr>'
)
NUMBERS = ('<tr>' + ''.join(f'<td>{n}</td>' for n in range(1, 9))
           + '</tr>')
FIXTURES = pathlib.Path(__file__).parent / 'fixtures'
ENR_FILES = ('EG-ENR-2.1.html', 'EG-ENR-4.1.html', 'EG-ENR-5.1.html')
MATZ_PAGE = 'EG-ENR-2.2.html'


def row(name, elevation, core, stub_1, stub_2, control, hours='—',
        remarks='—'):
    cells = (name, elevation, core, stub_1, stub_2)
    html = ''.join(f'<td><p>{cell}</p></td>' for cell in cells)
    html += '<td>' + ''.join(
        f'<p>{part}</p>' for part in control.split('|')) + '</td>'
    html += f'<td><p>{hours}</p></td><td><p>{remarks}</p></td>'
    return '<tr>' + html + '</tr>'


def page(rows):
    return (
        '<html><body><div id="ENR-2.2">'
        '<div id="ENR-2.2.2.4">'
        '<h6 class="Sub-title"><span class="Numbering">2.4</span> '
        'MATZ Participating Aerodromes</h6>'
        '<table>' + HEADER + NUMBERS + ''.join(rows) + '</table>'
        '</div></div></body></html>'
    )


STANDARD = row(
    'Teston<br/>510000N 0010000W', '100',
    'Radius: 5 NMUpper Limit: 3100 FT ALT Lower Limit: SFC',
    '090<br/>5 NM<br/>Upper Limit: 3100 FT ALT<br/>'
    'Lower Limit: 1100 FT ALT',
    '270<br/>5 NM<br/>Upper Limit: 3100 FT ALT<br/>'
    'Lower Limit: 1100 FT ALT',
    'Teston|TESTON APPROACH|123.450 MHz|English',
    'Mon-Fri: 0900-1700')
MISSING = row(
    'Missing Stub<br/>510100N 0010100W', '200',
    'Radius: 3 NMUpper Limit: 3200 FT ALT Lower Limit: SFC',
    '—', '—',
    'Teston|TESTON APPROACH|123.455|English')
ODD = row(
    'Odd Limits<br/>510200N 0010200W', '300',
    'Radius: 5 NMUpper Limit: 3300 FT ALT Lower Limit: SFC',
    '135<br/>4 NM<br/>Upper Limit: 3300 FT ALT<br/>Lower Limit: SFC',
    '315<br/>4 NM<br/>Upper Limit: 3300 FT ALT<br/>Lower Limit: 1300FT ALT',
    'Odd|ODD RADAR|130.000|English',
    remarks='Non-standard extension to both stubs.')
REMARK_ONLY = row(
    'Remark Only<br/>510300N 0010300W', '400',
    'See Remark', 'See Remark', 'See Remark',
    'Remark|REMARK RADAR|131.000|English',
    remarks='Non-standard MATZ with the following dimensions: a rectangle.')
REMARK_EXTRA = row(
    'Remark Extra<br/>510400N 0010400W', '500',
    'See Remark or the Remarks column', 'See Remark', 'See Remark',
    'Remark|REMARK RADAR|132.000|English',
    remarks='Non-standard MATZ with dimensions in the Remarks column.')


class TestParseEnr22(unittest.TestCase):

    def test_parses_one_record_per_data_row(self):
        records, failures = parse_enr22(page([STANDARD, MISSING, ODD,
                                              REMARK_ONLY]))
        self.assertEqual(failures, [])
        self.assertEqual([record['name'] for record in records],
                         ['Teston', 'Missing Stub', 'Odd Limits',
                          'Remark Only'])

    def test_standard_row_keeps_published_values(self):
        records, _ = parse_enr22(page([STANDARD]))
        record = records[0]
        self.assertEqual(record['centre'],
                         {'lat': 51.0, 'lng': -1.0})
        self.assertEqual(record['elevation_ft'], 100)
        self.assertEqual(record['radius_nm'], 5)
        self.assertEqual(record['upper_limit'], '3100 FT ALT')
        self.assertEqual(record['lower_limit'], 'SFC')
        self.assertEqual(record['stub_1'], {
            'heading_true': 90,
            'distance_nm': 5,
            'upper_limit': '3100 FT ALT',
            'lower_limit': '1100 FT ALT',
        })
        self.assertEqual(record['stub_2']['heading_true'], 270)
        self.assertEqual(record['controlling_unit'], 'Teston')
        self.assertEqual(record['callsign'], 'TESTON APPROACH')
        self.assertEqual(record['frequencies'], ['123.450'])
        self.assertEqual(record['hours'], 'Mon-Fri: 0900-1700')
        self.assertIsNone(record['remarks'])
        self.assertFalse(record['non_standard'])

    def test_missing_stubs_and_hours_are_null(self):
        records, _ = parse_enr22(page([MISSING]))
        self.assertIsNone(records[0]['stub_1'])
        self.assertIsNone(records[0]['stub_2'])
        self.assertIsNone(records[0]['hours'])

    def test_unusual_limit_spacing_is_preserved(self):
        records, _ = parse_enr22(page([ODD]))
        self.assertEqual(records[0]['stub_1']['lower_limit'], 'SFC')
        self.assertEqual(records[0]['stub_2']['lower_limit'],
                         '1300FT ALT')

    def test_non_standard_geometry_keeps_source_text_and_null_stubs(self):
        records, failures = parse_enr22(page([REMARK_ONLY]))
        record = records[0]
        self.assertEqual(failures, [])
        self.assertTrue(record['non_standard'])
        self.assertEqual(record['non_standard_source'],
                         'Non-standard MATZ with the following dimensions: '
                         'a rectangle.')
        self.assertEqual(record['radius_nm'], 'See Remark')
        self.assertIsNone(record['stub_1'])
        self.assertIsNone(record['stub_2'])

    def test_core_see_remark_with_extra_text_is_a_failure(self):
        records, failures = parse_enr22(page([REMARK_EXTRA]))
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['radius_nm'],
                         'See Remark or the Remarks column')
        self.assertEqual(failures, [{
            'row': 3,
            'name': 'Remark Extra',
            'reason': 'unparseable core radius/limits',
            'source': 'See Remark or the Remarks column',
        }])

    def test_wrong_cell_count_is_reported_not_dropped_silently(self):
        short = ('<tr><td><p>Short Row</p></td><td><p>100</p></td></tr>')
        records, failures = parse_enr22(page([short, STANDARD]))
        self.assertEqual([record['name'] for record in records], ['Teston'])
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0]['row'], 3)
        self.assertEqual(failures[0]['name'], 'Short Row')
        self.assertIn('expected 8 columns', failures[0]['reason'])


class TestIcaoMatch(unittest.TestCase):

    def setUp(self):
        self.airfields = [
            {'name': 'Teston', 'id': 'EGAA'},
            {'name': 'Clash', 'id': 'EGX1'},
        ]
        self.vfr_sites = [
            {'name': 'Missing  Stub', 'icao': 'EGAB'},
            {'name': 'Clash', 'icao': 'EGX2'},
            {'name': 'No Code', 'icao': None},
        ]

    def test_exact_case_and_spacing_match_only(self):
        self.assertEqual(
            match_icao('  teston ', self.airfields, self.vfr_sites), 'EGAA')
        self.assertEqual(
            match_icao('missing stub', self.airfields, self.vfr_sites), 'EGAB')
        self.assertIsNone(
            match_icao('Teston North', self.airfields, self.vfr_sites))
        self.assertIsNone(
            match_icao('No Code', self.airfields, self.vfr_sites))

    def test_conflicting_codes_return_none(self):
        self.assertIsNone(
            match_icao('Clash', self.airfields, self.vfr_sites))


class TestExportMatz(unittest.TestCase):

    def test_export_attaches_icao_and_writes_both_files(self):
        airfields = [{'name': 'Teston', 'id': 'EGAA'}]
        records, failures = export_matz(
            page([STANDARD, MISSING]), airfields=airfields)
        self.assertEqual(failures, [])
        self.assertEqual(records[0]['icao'], 'EGAA')
        self.assertIsNone(records[1]['icao'])

        with tempfile.TemporaryDirectory() as directory:
            result = write_matz_file(
                page([STANDARD, MISSING]), directory,
                airfields=airfields)
            self.assertEqual(result['failures'], [])
            matz = json.loads(
                (pathlib.Path(directory) / 'matz_raw.json').read_text(
                    encoding='utf-8'))
            failures_file = json.loads(
                (pathlib.Path(directory) / 'matz_failures.json').read_text(
                    encoding='utf-8'))
        self.assertEqual(len(matz), 2)
        self.assertEqual(matz[0]['icao'], 'EGAA')
        self.assertEqual(failures_file, [])


class TestExportAllMatz(unittest.TestCase):

    def make_pages(self, directory, matz=None):
        pages = pathlib.Path(directory)
        for name in ENR_FILES:
            os.symlink(FIXTURES / name, pages / name)
        if matz is not None:
            (pages / MATZ_PAGE).write_text(matz, encoding='utf-8')
        return pages

    def run_export(self, pages, out):
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            return cli(['--pages-dir', str(pages), '--out-dir', out])

    def assert_stale_files_removed(self, out):
        output = pathlib.Path(out)
        self.assertFalse((output / MATZ_FILE).exists())
        self.assertFalse((output / MATZ_FAILURES_FILE).exists())
        self.assertEqual((output / 'keep.json').read_text(encoding='utf-8'),
                         '{"keep": true}')

    def test_stale_matz_files_removed_when_page_is_missing(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            pages = self.make_pages(directory)
            output = pathlib.Path(out)
            (output / MATZ_FILE).write_text('stale', encoding='utf-8')
            (output / MATZ_FAILURES_FILE).write_text(
                'stale', encoding='utf-8')
            (output / 'keep.json').write_text(
                '{"keep": true}', encoding='utf-8')
            self.assertEqual(self.run_export(pages, out), 0)
            self.assert_stale_files_removed(out)

    def test_stale_matz_files_removed_when_page_is_unparseable(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            pages = self.make_pages(directory, '<html><body></body></html>')
            output = pathlib.Path(out)
            (output / MATZ_FILE).write_text('stale', encoding='utf-8')
            (output / MATZ_FAILURES_FILE).write_text(
                'stale', encoding='utf-8')
            (output / 'keep.json').write_text(
                '{"keep": true}', encoding='utf-8')
            self.assertEqual(self.run_export(pages, out), 1)
            self.assert_stale_files_removed(out)


if __name__ == '__main__':
    unittest.main()

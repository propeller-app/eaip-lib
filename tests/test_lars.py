import contextlib
import io
import json
import os
import pathlib
import tempfile
import unittest

from eaip.export import (LARS_FAILURES_FILE, LARS_FILE, parse_lars,
                         write_lars_file)
from scripts.export_all import (AD2_FAILURES_FILE, ENR_FAILURES_FILE,
                                OUTPUT_FILES, cli, main)


FIXTURES = pathlib.Path(__file__).parent / 'fixtures'
ENR_FILES = ('EG-ENR-2.1.html', 'EG-ENR-4.1.html', 'EG-ENR-5.1.html')
LARS_PAGE = 'EG-ENR-1.6.html'

# Invented page, not NATS data. It copies the table shape inspected in the
# cached ENR 1.6 page: five columns, multi-line header cells, a unit with
# several frequencies/radii, sector rows with blank cells and a <br>-split
# Availability/Remarks cell.
LARS_HTML = '''<html><body>
<div id="ENR-1.6.4.1.6"><span class="Numbering">4.1.6 </span>
<strong>ATS Units Participating in the Lower Airspace Radar</strong>
<table><thead><tr>
<th><p>Unit</p></th>
<th><p>Position</p></th>
<th><p>Frequency</p><p>(MHz)/Channel</p></th>
<th><p>Service Radius</p><p>(NM)</p></th>
<th><p>Availability/ Remarks</p></th>
</tr></thead><tbody>
<tr>
<td><p>Alpha Radar</p></td>
<td><p>510000N 0010000W</p></td>
<td><p>120.000</p></td>
<td><p>30</p></td>
<td><p>0800-1700.</p></td>
</tr>
<tr>
<td><p>Beta Radar (West)</p></td>
<td><p>520000N 0020000W</p></td>
<td><p>121.000</p><p>121.500</p></td>
<td><p>40</p><p>50</p></td>
<td><p>0900-1800.</p><p>See note 1.</p></td>
</tr>
<tr>
<td><p>Beta Radar (East)</p></td>
<td><p>520000N 0020000W</p></td>
<td><p>122.000</p></td>
<td></td>
<td></td>
</tr>
<tr>
<td><p>Gamma Radar</p></td>
<td><p>530000N 0030000W</p></td>
<td><p>123.000</p></td>
<td><p>See ENR 6-11</p></td>
<td><p>H24.<br/>Opening hours may vary.</p></td>
</tr>
</tbody></table></div>
</body></html>
'''

BROKEN_ROWS = '''
<tr><td><p>Broken Radar</p></td><td><p>540000N 0040000W</p></td>
<td><p>124.000</p></td><td><p>20</p></td></tr>
<tr><td></td><td><p>550000N 0050000W</p></td>
<td><p>125.000</p></td><td><p>30</p></td><td><p>H24.</p></td></tr>
'''

EXPECTED = [
    {
        'unit': 'Alpha Radar',
        'position': ['510000N 0010000W'],
        'frequency': ['120.000'],
        'radius': ['30'],
        'hours': ['0800-1700.'],
        'source': 'ENR-1.6',
    },
    {
        'unit': 'Beta Radar (West)',
        'position': ['520000N 0020000W'],
        'frequency': ['121.000', '121.500'],
        'radius': ['40', '50'],
        'hours': ['0900-1800.', 'See note 1.'],
        'source': 'ENR-1.6',
    },
    {
        'unit': 'Beta Radar (East)',
        'position': ['520000N 0020000W'],
        'frequency': ['122.000'],
        'radius': [],
        'hours': [],
        'source': 'ENR-1.6',
    },
    {
        'unit': 'Gamma Radar',
        'position': ['530000N 0030000W'],
        'frequency': ['123.000'],
        'radius': ['See ENR 6-11'],
        'hours': ['H24.', 'Opening hours may vary.'],
        'source': 'ENR-1.6',
    },
]


def broken_html():
    return LARS_HTML.replace('</tbody>', BROKEN_ROWS + '</tbody>')


class TestParseLars(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.records, cls.failures = parse_lars(LARS_HTML)

    def test_one_entry_per_row_in_page_order(self):
        self.assertEqual(self.records, EXPECTED)
        self.assertEqual(self.failures, [])

    def test_multiple_cell_values_stay_as_lists(self):
        west = self.records[1]
        self.assertEqual(west['frequency'], ['121.000', '121.500'])
        self.assertEqual(west['radius'], ['40', '50'])
        self.assertEqual(west['hours'], ['0900-1800.', 'See note 1.'])

    def test_blank_cells_are_empty_lists(self):
        east = self.records[2]
        self.assertEqual(east['radius'], [])
        self.assertEqual(east['hours'], [])

    def test_printed_radius_and_reference_are_kept(self):
        gamma = self.records[3]
        self.assertEqual(gamma['radius'], ['See ENR 6-11'])
        self.assertEqual(gamma['hours'], ['H24.', 'Opening hours may vary.'])

    def test_no_entry_matches_icao_or_chooses_a_frequency(self):
        self.assertTrue(all(isinstance(record['unit'], str)
                            for record in self.records))
        self.assertTrue(all(isinstance(record['frequency'], list)
                            for record in self.records))

    def test_missing_paragraph_raises(self):
        with self.assertRaisesRegex(ValueError, '4\\.1\\.6'):
            parse_lars('<html><body></body></html>')

    def test_unexpected_header_raises(self):
        html = LARS_HTML.replace('<p>Unit</p>', '<p>Station</p>')
        with self.assertRaisesRegex(ValueError, 'header'):
            parse_lars(html)

    def test_rows_with_wrong_cell_count_are_reported(self):
        records, failures = parse_lars(broken_html())
        self.assertEqual(records, EXPECTED)
        self.assertEqual(len(failures), 2)
        self.assertEqual(failures[0], {
            'row': 6,
            'name': 'Broken Radar',
            'reason': 'expected 5 columns, found 4',
        })
        self.assertEqual(failures[1], {
            'row': 7,
            'name': '',
            'reason': 'missing unit',
        })

    def test_failed_rows_are_not_silently_dropped(self):
        records, failures = parse_lars(broken_html())
        self.assertEqual(len(records) + len(failures), 6)


class TestWriteLarsFile(unittest.TestCase):

    def test_writes_entries_and_failures(self):
        with tempfile.TemporaryDirectory() as directory:
            result = write_lars_file(broken_html(), directory)
            self.assertEqual(result['lars'], EXPECTED)
            self.assertEqual(len(result['failures']), 2)
            self.assertEqual(
                json.loads((pathlib.Path(directory) / LARS_FILE).read_text(
                    encoding='utf-8')),
                EXPECTED)
            self.assertEqual(
                json.loads(
                    (pathlib.Path(directory) / LARS_FAILURES_FILE).read_text(
                        encoding='utf-8')),
                result['failures'])


class TestExportAllLars(unittest.TestCase):

    def make_pages(self, directory, lars=True):
        pages = pathlib.Path(directory)
        for name in ENR_FILES:
            os.symlink(FIXTURES / name, pages / name)
        if lars:
            (pages / LARS_PAGE).write_text(LARS_HTML, encoding='utf-8')
        return pages

    def test_writes_lars_and_prints_counts(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            pages = self.make_pages(directory)
            output = io.StringIO()
            with contextlib.redirect_stdout(output), \
                    contextlib.redirect_stderr(io.StringIO()):
                result = main(out_dir=out, pages_dir=pages)
            self.assertEqual(result['lars']['lars'], EXPECTED)
            self.assertEqual(result['lars']['failures'], [])
            for filename in OUTPUT_FILES + (LARS_FILE, LARS_FAILURES_FILE):
                self.assertTrue((pathlib.Path(out) / filename).is_file(),
                                filename)
            text = output.getvalue()
            self.assertIn(f'{LARS_FILE}: 4 entries', text)
            self.assertIn(f'{LARS_FAILURES_FILE}: 0 failures', text)

    def test_missing_lars_page_is_reported_and_exits_as_before(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            pages = self.make_pages(directory, lars=False)
            output = io.StringIO()
            error = io.StringIO()
            with contextlib.redirect_stdout(output), \
                    contextlib.redirect_stderr(error):
                result = main(out_dir=out, pages_dir=pages)
            self.assertIsNone(result['lars'])
            self.assertFalse((pathlib.Path(out) / LARS_FILE).exists())
            self.assertFalse(
                (pathlib.Path(out) / LARS_FAILURES_FILE).exists())
            self.assertIn(f'{LARS_FILE}: not written', output.getvalue())
            self.assertIn(LARS_PAGE, output.getvalue())
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                code = cli(['--pages-dir', str(pages), '--out-dir', out])
            self.assertEqual(code, 0)

    def test_invalid_lars_page_still_writes_every_other_output(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            pages = self.make_pages(directory)
            (pages / LARS_PAGE).write_text(
                '<html><body></body></html>', encoding='utf-8')
            output = io.StringIO()
            error = io.StringIO()
            with contextlib.redirect_stdout(output), \
                    contextlib.redirect_stderr(error):
                code = cli(['--pages-dir', str(pages), '--out-dir', out])
            self.assertEqual(code, 1)
            for filename in OUTPUT_FILES + (AD2_FAILURES_FILE,
                                            ENR_FAILURES_FILE):
                self.assertTrue((pathlib.Path(out) / filename).is_file(),
                                filename)
            self.assertFalse((pathlib.Path(out) / LARS_FILE).exists())
            self.assertFalse(
                (pathlib.Path(out) / LARS_FAILURES_FILE).exists())
            text = output.getvalue() + error.getvalue()
            self.assertIn(f'{LARS_FILE}: not written', text)
            self.assertIn('4.1.6', text)
            self.assertNotIn('Traceback', text)

    def test_stale_lars_files_removed_when_page_is_missing(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            pages = self.make_pages(directory, lars=False)
            output = pathlib.Path(out)
            (output / LARS_FILE).write_text('stale', encoding='utf-8')
            (output / LARS_FAILURES_FILE).write_text('stale', encoding='utf-8')
            (output / 'keep.json').write_text(
                '{"keep": true}', encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                code = cli(['--pages-dir', str(pages), '--out-dir', out])
            self.assertEqual(code, 0)
            self.assertFalse((output / LARS_FILE).exists())
            self.assertFalse((output / LARS_FAILURES_FILE).exists())
            self.assertEqual((output / 'keep.json').read_text(
                encoding='utf-8'), '{"keep": true}')

    def test_stale_lars_files_removed_when_page_is_invalid(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            pages = self.make_pages(directory)
            (pages / LARS_PAGE).write_text(
                '<html><body></body></html>', encoding='utf-8')
            output = pathlib.Path(out)
            (output / LARS_FILE).write_text('stale', encoding='utf-8')
            (output / LARS_FAILURES_FILE).write_text('stale', encoding='utf-8')
            (output / 'keep.json').write_text(
                '{"keep": true}', encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                code = cli(['--pages-dir', str(pages), '--out-dir', out])
            self.assertEqual(code, 1)
            self.assertFalse((output / LARS_FILE).exists())
            self.assertFalse((output / LARS_FAILURES_FILE).exists())
            self.assertEqual((output / 'keep.json').read_text(
                encoding='utf-8'), '{"keep": true}')

    def test_lars_failures_are_printed_and_exit_one(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            pages = self.make_pages(directory)
            (pages / LARS_PAGE).write_text(broken_html(), encoding='utf-8')
            error = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(error):
                code = cli(['--pages-dir', str(pages), '--out-dir', out])
            self.assertEqual(code, 1)
            self.assertIn('skipped Broken Radar', error.getvalue())
            self.assertIn('expected 5 columns, found 4', error.getvalue())
            failures = json.loads(
                (pathlib.Path(out) / LARS_FAILURES_FILE).read_text(
                    encoding='utf-8'))
            self.assertEqual(len(failures), 2)


if __name__ == '__main__':
    unittest.main()

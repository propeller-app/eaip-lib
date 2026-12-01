import contextlib
import io
import json
import os
import pathlib
import tempfile
import unittest

from eaip.airspace.boundary import parse_boundaries
from eaip.enr21 import parse_enr21
from eaip.export import (export_airspaces, export_airspaces_with_ad2,
                         write_airspace_files)
from scripts.export_all import ENR_FAILURES_FILE, cli, main


FIXTURES = pathlib.Path(__file__).parent / 'fixtures'
ENR_FILES = ('EG-ENR-4.1.html', 'EG-ENR-5.1.html')

GOOD_BOUNDARY = ('570000N 0010000W - 571000N 0010000W '
                 '- 570000N 0010000W')
BROKEN_BOUNDARY = ('570000N 0010000W - nonsense - '
                   '570000N 0010000W')


def _html(records):
    """
    A minimal ENR-2.1 page holding ``(row_id, name, boundary)`` records.
    """
    rows = []
    for row_id, name, boundary in records:
        rows.append(
            f'<tr row_id="{row_id}"><td>'
            f'<span class="SD">{name}</span>'
            '<span class="sdParams">TAIRSPACE;TXT_NAME</span><br>'
            f'{boundary}<br>'
            'Upper limit: FL 100<br>Lower limit: SFC<br>Class: D'
            '</td><td>-</td><td>-</td></tr>')
    return '<html><body><table>' + ''.join(rows) + '</table></body></html>'


def _records():
    return [
        ('1', 'GOOD CTA', GOOD_BOUNDARY),
        ('2', 'BROKEN CTA', BROKEN_BOUNDARY),
        ('3', 'OTHER CTA', GOOD_BOUNDARY),
    ]


class TestExportAirspacesBoundaryFailures(unittest.TestCase):

    def setUp(self):
        self.records = parse_enr21(_html(_records()))
        self.boundaries, self.failed = parse_boundaries(self.records)

    def test_failed_record_is_skipped_and_reported(self):
        result = export_airspaces(self.records, self.boundaries, self.failed)
        self.assertEqual([entry['name'] for entry in result['ctas']],
                         ['GOOD CTA', 'OTHER CTA'])
        self.assertEqual(len(result['enr_failures']), 1)
        failure = result['enr_failures'][0]
        self.assertEqual(set(failure),
                         {'name', 'row_id', 'error', 'boundary_text'})
        self.assertEqual(failure['name'], 'BROKEN CTA')
        self.assertEqual(failure['row_id'], '2')
        self.assertIn('unparsed fragment after "-"', failure['error'])
        self.assertEqual(failure['boundary_text'],
                         ' '.join(BROKEN_BOUNDARY.split()))

    def test_only_the_failed_record_is_missing(self):
        result = export_airspaces(self.records, self.boundaries, self.failed)
        names = {entry['name'] for entry in result['ctas']}
        self.assertNotIn('BROKEN CTA', names)
        self.assertEqual(len(names), 2)

    def test_other_errors_still_abort(self):
        # A valid boundary with an invalid class is not a boundary failure.
        html = _html([('1', 'BAD CLASS CTA', GOOD_BOUNDARY)]).replace(
            'Class: D', 'Class: DD')
        records = parse_enr21(html)
        boundaries, failed = parse_boundaries(records)
        self.assertEqual(failed, [])
        with self.assertRaisesRegex(ValueError, 'class'):
            export_airspaces(records, boundaries, failed)

    def test_missing_boundary_not_reported_as_failure_still_aborts(self):
        with self.assertRaisesRegex(ValueError, 'missing boundary'):
            export_airspaces(self.records, {}, [])


class TestWriteAirspaceFilesBoundaryFailures(unittest.TestCase):

    def test_writes_entry_files_and_does_not_raise(self):
        with tempfile.TemporaryDirectory() as directory:
            result = write_airspace_files(_html(_records()), directory)
            self.assertEqual([entry['name'] for entry in result['ctas']],
                             ['GOOD CTA', 'OTHER CTA'])
            self.assertEqual(result['enr_failures'][0]['name'], 'BROKEN CTA')
            self.assertEqual(
                json.loads((pathlib.Path(directory) / 'ctas.json').read_text(
                    encoding='utf-8')),
                result['ctas'])

    def test_ad2_merge_survives_an_enr_boundary_failure(self):
        result = export_airspaces_with_ad2(_html(_records()), {})
        self.assertEqual([entry['name'] for entry in result['ctas']],
                         ['GOOD CTA', 'OTHER CTA'])
        self.assertEqual(result['enr_failures'][0]['name'], 'BROKEN CTA')


class TestExportAllEnrFailures(unittest.TestCase):

    def test_fixture_run_writes_empty_list(self):
        with tempfile.TemporaryDirectory() as directory:
            with contextlib.redirect_stdout(io.StringIO()):
                main(out_dir=directory, fixtures_dir=FIXTURES)
            path = pathlib.Path(directory) / ENR_FAILURES_FILE
            self.assertTrue(path.is_file())
            self.assertEqual(json.loads(path.read_text(encoding='utf-8')), [])

    def test_summary_names_each_skipped_record_and_exits_one(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            pages = pathlib.Path(directory)
            (pages / 'EG-ENR-2.1.html').write_text(
                _html(_records()), encoding='utf-8')
            for name in ENR_FILES:
                os.symlink(FIXTURES / name, pages / name)
            error = io.StringIO()
            output = io.StringIO()
            with contextlib.redirect_stderr(error), \
                    contextlib.redirect_stdout(output):
                code = cli(['--pages-dir', str(pages), '--out-dir', out])
            self.assertEqual(code, 1)
            self.assertIn('BROKEN CTA', error.getvalue())
            self.assertIn('1 failures', output.getvalue())
            path = pathlib.Path(out) / ENR_FAILURES_FILE
            failures = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(len(failures), 1)
            self.assertEqual(failures[0]['name'], 'BROKEN CTA')
            self.assertEqual(failures[0]['row_id'], '2')
            self.assertIn('unparsed fragment after "-"',
                          failures[0]['error'])


if __name__ == '__main__':
    unittest.main()

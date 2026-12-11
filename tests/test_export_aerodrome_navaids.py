import contextlib
import datetime
import io
import json
import pathlib
import tempfile
import unittest

from eaip import get_airfield_from_raw_html
from eaip.export import (AERODROME_NAVAIDS_FILE,
                         AERODROME_NAVAIDS_SKIPPED_FILE,
                         export_aerodrome_navaids,
                         write_aerodrome_navaids_file)
from scripts.export_all import OUTPUT_FILES, export_all, main


FIXTURES = pathlib.Path(__file__).parent / 'fixtures'
SOURCE = 'AD-2.19'
EAIP_DATE = datetime.datetime(2026, 1, 22)

# Printed AD 2.19 rows from the 2026-11-26 eAIP page cache (EGAC and EGLL).
NDB_HB = [
    'NDB (L)\n1.04°W (2027)', 'HB', '420.000 kHz',
    '0630-2130  (0530-2030) and by arrangement.',
    '543716.09N 0055218.87W', '',
    'On AD. Range 15 NM. Excessive needle swings may occur during the '
    'approach to Runway 04 between 1.5 NM and 1.0 NM from threshold.',
]
NDB_WOD = [
    'NDB', 'WOD', '352.000 kHz', 'H24',
    '512710.02N 0005243.68W', '', 'Range 25 NM.',
]
ILS_LOC = [
    'ILS/LOC\nI\n1.04°W (2027)', 'IHBD', '108.100 MHz', 'HO',
    '543736.23N 0055143.89W', '', '(RWY 04)',
]

NAVAID_KEYS = {
    'id', 'name', 'type', 'aerodrome', 'location', 'frequency', 'hours',
    'remarks', 'source',
}


def _html(rows, icao='EGAC'):
    """A minimal AD 2 page carrying only AD 2.1 and AD 2.19."""
    body = ''.join(
        '<tr>' + ''.join(f'<td>{cell}</td>' for cell in row) + '</tr>'
        for row in [[], []] + list(rows))
    return (
        f'<html><body><div id="AD-2.{icao}">'
        f'<div id="{icao}-AD-2.1"><h4 class="Title">'
        f'{icao} AD 2.1 AERODROME LOCATION INDICATOR AND NAME</h4>'
        f'<p>{icao} — TEST AERODROME</p></div>'
        f'<div id="{icao}-AD-2.19"><h4 class="Title">'
        f'{icao} AD 2.19 RADIO NAVIGATION AND LANDING AIDS</h4>'
        f'<table>{body}</table></div>'
        '</div></body></html>')


def _airfield(rows, icao='EGAC'):
    return get_airfield_from_raw_html(_html(rows, icao=icao), EAIP_DATE)


class TestExportAerodromeNavaids(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.exported = export_aerodrome_navaids(
            [_airfield([NDB_HB, ILS_LOC, NDB_WOD])])
        cls.by_id = {entry['id']: entry
                     for entry in cls.exported['navaids']}

    def test_only_ndb_rows_are_exported(self):
        self.assertEqual([entry['id'] for entry in self.exported['navaids']],
                         ['HB', 'WOD'])
        self.assertEqual(self.exported['skipped'], [])

    def test_entry_shape(self):
        for entry in self.exported['navaids']:
            self.assertEqual(set(entry), NAVAID_KEYS)
            self.assertEqual(entry['type'], 'NDB')
            self.assertEqual(entry['aerodrome'], 'EGAC')
            self.assertEqual(entry['source'], SOURCE)
            self.assertEqual(set(entry['location']), {'lat', 'lng'})
            self.assertEqual(set(entry['frequency']), {'value', 'unit'})
            self.assertEqual(entry['frequency']['unit'], 'kHz')
            self.assertIsInstance(entry['location']['lat'], float)
            self.assertIsInstance(entry['location']['lng'], float)

    def test_hb_ndb_is_exported_as_printed(self):
        entry = self.by_id['HB']
        # AD 2.19 prints no NDB name, only the ident.
        self.assertEqual(entry['name'], 'HB')
        self.assertEqual(entry['frequency'],
                         {'value': '420.000', 'unit': 'kHz'})
        self.assertEqual(entry['hours'],
                         '0630-2130  (0530-2030) and by arrangement.')
        self.assertAlmostEqual(entry['location']['lat'], 54.621136,
                               delta=1e-6)
        self.assertAlmostEqual(entry['location']['lng'], -5.871908,
                               delta=1e-6)
        self.assertEqual(
            entry['remarks'],
            'On AD. Range 15 NM. Excessive needle swings may occur during '
            'the approach to Runway 04 between 1.5 NM and 1.0 NM from '
            'threshold.')

    def test_wod_ndb_keeps_its_hours_and_remarks(self):
        entry = self.by_id['WOD']
        self.assertEqual(entry['frequency'],
                         {'value': '352.000', 'unit': 'kHz'})
        self.assertEqual(entry['hours'], 'H24')
        self.assertEqual(entry['remarks'], 'Range 25 NM.')
        self.assertAlmostEqual(entry['location']['lat'], 51.452783,
                               delta=1e-6)
        self.assertAlmostEqual(entry['location']['lng'], -0.878800,
                               delta=1e-6)

    def test_blank_hours_and_remarks_are_null(self):
        row = ['NDB', 'HB', '420.000 kHz', '', '543716.09N 0055218.87W',
               '', '']
        entry = export_aerodrome_navaids([_airfield([row])])['navaids'][0]
        self.assertIsNone(entry['hours'])
        self.assertIsNone(entry['remarks'])


class TestExportAerodromeNavaidsRules(unittest.TestCase):

    def test_missing_frequency_is_skipped(self):
        row = ['NDB', 'HB', '', 'H24', '543716.09N 0055218.87W', '', '']
        result = export_aerodrome_navaids([_airfield([row])])
        self.assertEqual(result['navaids'], [])
        self.assertEqual(result['skipped'], [{
            'id': 'HB',
            'name': 'HB',
            'type': 'NDB',
            'aerodrome': 'EGAC',
            'reason': 'missing frequency',
        }])

    def test_missing_location_is_skipped(self):
        row = ['NDB', 'HB', '420.000 kHz', 'H24', '', '', 'On AD.']
        result = export_aerodrome_navaids([_airfield([row])])
        self.assertEqual(result['navaids'], [])
        self.assertEqual(result['skipped'][0]['reason'], 'missing location')

    def test_missing_ident_is_skipped(self):
        row = ['NDB', '', '420.000 kHz', 'H24',
               '543716.09N 0055218.87W', '', 'On AD.']
        result = export_aerodrome_navaids([_airfield([row])])
        self.assertEqual(result['navaids'], [])
        self.assertEqual(result['skipped'][0]['reason'], 'missing ident')

    def test_non_ndb_rows_are_ignored_not_skipped(self):
        result = export_aerodrome_navaids([_airfield([ILS_LOC])])
        self.assertEqual(result['navaids'], [])
        self.assertEqual(result['skipped'], [])


class TestWriteAerodromeNavaidsFile(unittest.TestCase):

    def test_writes_the_file_without_a_sidecar(self):
        pages = {'EG-AD-2.EGAC.html': _html([NDB_HB, NDB_WOD])}
        with tempfile.TemporaryDirectory() as directory:
            result = write_aerodrome_navaids_file(pages, directory)
            self.assertEqual(len(result['navaids']), 2)
            self.assertEqual(result['skipped'], [])
            self.assertEqual(
                sorted(path.name for path in
                       pathlib.Path(directory).iterdir()),
                [AERODROME_NAVAIDS_FILE])
            with open(pathlib.Path(directory) / AERODROME_NAVAIDS_FILE,
                      encoding='utf-8') as handle:
                self.assertEqual(json.load(handle), result['navaids'])

    def test_stale_sidecar_is_removed(self):
        pages = {'EG-AD-2.EGAC.html': _html([NDB_HB])}
        with tempfile.TemporaryDirectory() as directory:
            for filename in (AERODROME_NAVAIDS_FILE,
                             AERODROME_NAVAIDS_SKIPPED_FILE):
                (pathlib.Path(directory) / filename).write_text(
                    'stale', encoding='utf-8')
            write_aerodrome_navaids_file(pages, directory)
            self.assertFalse(
                (pathlib.Path(directory)
                 / AERODROME_NAVAIDS_SKIPPED_FILE).exists())

    def test_sidecar_is_written_when_a_row_is_skipped(self):
        row = ['NDB', 'HB', '', 'H24', '543716.09N 0055218.87W', '', '']
        pages = {'EG-AD-2.EGAC.html': _html([row])}
        with tempfile.TemporaryDirectory() as directory:
            result = write_aerodrome_navaids_file(pages, directory)
            self.assertEqual(result['skipped'][0]['reason'],
                             'missing frequency')
            with open(pathlib.Path(directory)
                      / AERODROME_NAVAIDS_SKIPPED_FILE,
                      encoding='utf-8') as handle:
                self.assertEqual(json.load(handle), result['skipped'])


class TestExportAllWiring(unittest.TestCase):

    def test_export_all_writes_aerodrome_navaids(self):
        self.assertIn(AERODROME_NAVAIDS_FILE, OUTPUT_FILES)
        with tempfile.TemporaryDirectory() as directory:
            result = export_all(out_dir=directory, fixtures_dir=FIXTURES)
            self.assertEqual(result['aerodrome_navaids']['navaids'], [])
            self.assertEqual(result['aerodrome_navaids']['skipped'], [])
            path = pathlib.Path(directory) / AERODROME_NAVAIDS_FILE
            self.assertTrue(path.is_file())
            self.assertEqual(json.loads(path.read_text(encoding='utf-8')),
                             [])
            self.assertFalse(
                (pathlib.Path(directory)
                 / AERODROME_NAVAIDS_SKIPPED_FILE).exists())

    def test_main_prints_the_count_and_absent_sidecar(self):
        with tempfile.TemporaryDirectory() as directory:
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout), \
                    contextlib.redirect_stderr(io.StringIO()):
                main(out_dir=directory, fixtures_dir=FIXTURES)
            printed = stdout.getvalue()
        self.assertIn(f'{AERODROME_NAVAIDS_FILE}: 0 entries', printed)
        self.assertIn(f'{AERODROME_NAVAIDS_SKIPPED_FILE}: not written',
                      printed)


if __name__ == '__main__':
    unittest.main()

import contextlib
import io
import json
import pathlib
import tempfile
import unittest
from unittest import mock

from eaip.enr41 import parse_enr41
from eaip.export import (NAVAIDS_FILE, NAVAIDS_SKIPPED_FILE, export_navaids,
                         write_navaids_file)
from scripts.export_all import OUTPUT_FILES, export_all, main


FIXTURES = pathlib.Path(__file__).parent / 'fixtures'
ENR41 = FIXTURES / 'EG-ENR-4.1.html'

NAVAID_KEYS = {
    'id', 'name', 'type', 'location', 'frequency', 'channel',
    'paired_frequency_mhz', 'elevation_ft', 'hours', 'remarks', 'source',
}


def _synthetic(kind='NDB', frequency=None, channel=None, paired=None,
               elevation=None):
    """One ENR-4.1-shaped record, invented for the export rules."""
    components = {'NDB': ['NDB'], 'DME': ['DME'], 'VOR': ['VOR']}
    return {
        'row_id': f'NAV-{kind}-XXX',
        'id': 'XXX',
        'name': 'TEST',
        'type': kind,
        'components': components[kind],
        'frequency': frequency,
        'paired_frequency': paired,
        'dme': {'channel': channel} if channel is not None else None,
        'location': {'text': '510000.00N 0010000.00W',
                     'lat': 51.0, 'lng': -1.0},
        'elevation': elevation,
        'magnetic_variation': None,
        'declination': None,
        'hours': 'H24',
        'hours_annotations': [],
        'fra_relevance': None,
        'remarks': 'Test remark.',
    }


class TestExportNavaids(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.records = parse_enr41(ENR41.read_text(encoding='utf-8'))
        cls.exported = export_navaids(cls.records)
        cls.by_id = {entry['id']: entry for entry in cls.exported['navaids']}

    def test_counts(self):
        # 54 rows: 21 with a VOR component are not part of this export;
        # the 31 DME-only rows and 2 NDBs are.
        self.assertEqual(len(self.records), 54)
        self.assertEqual(len(self.exported['navaids']), 33)
        self.assertEqual(self.exported['skipped'], [])
        self.assertEqual(
            {kind: sum(1 for entry in self.exported['navaids']
                       if entry['type'] == kind)
             for kind in ('DME', 'NDB')},
            {'DME': 31, 'NDB': 2})

    def test_entry_shape(self):
        ids = [entry['id'] for entry in self.exported['navaids']]
        self.assertEqual(len(ids), len(set(ids)))
        for entry in self.exported['navaids']:
            self.assertEqual(set(entry), NAVAID_KEYS)
            self.assertIn(entry['type'], {'NDB', 'DME'})
            self.assertEqual(entry['source'], 'ENR-4.1')
            self.assertEqual(set(entry['location']), {'lat', 'lng'})
            self.assertIsInstance(entry['location']['lat'], float)
            self.assertIsInstance(entry['location']['lng'], float)
            self.assertIsInstance(entry['name'], str)
            self.assertEqual(entry['hours'], 'H24')
            if entry['frequency'] is not None:
                self.assertEqual(set(entry['frequency']), {'value', 'unit'})
            if entry['elevation_ft'] is not None:
                self.assertIsInstance(entry['elevation_ft'], float)

    def test_hen_ndb(self):
        entry = self.by_id['HEN']
        self.assertEqual(entry['name'], 'HENTON')
        self.assertEqual(entry['type'], 'NDB')
        self.assertEqual(entry['frequency'],
                         {'value': '433.500', 'unit': 'kHz'})
        self.assertIsNone(entry['channel'])
        self.assertIsNone(entry['paired_frequency_mhz'])
        self.assertIsNone(entry['elevation_ft'])
        self.assertAlmostEqual(entry['location']['lat'], 51.759742,
                               delta=1e-6)
        self.assertAlmostEqual(entry['location']['lng'], -0.790292,
                               delta=1e-6)
        self.assertEqual(
            entry['remarks'],
            'No associated En-route navigational dependency.\n\n\n'
            'Range 30 NM.')

    def test_wod_ndb(self):
        entry = self.by_id['WOD']
        self.assertEqual(entry['name'], 'WOODLEY')
        self.assertEqual(entry['frequency'],
                         {'value': '352.000', 'unit': 'kHz'})

    def test_bky_dme(self):
        entry = self.by_id['BKY']
        self.assertEqual(entry['name'], 'BARKWAY')
        self.assertEqual(entry['type'], 'DME')
        self.assertIsNone(entry['frequency'])
        self.assertEqual(entry['channel'], '109Y')
        self.assertEqual(entry['paired_frequency_mhz'], 116.25)
        self.assertEqual(entry['elevation_ft'], 486.0)
        self.assertAlmostEqual(entry['location']['lat'], 51.989769,
                               delta=1e-6)
        self.assertAlmostEqual(entry['location']['lng'], 0.061908,
                               delta=1e-6)
        self.assertEqual(
            entry['remarks'],
            'No associated En-route VOR.\n'
            'DME DOC: 120 NM/50,000 FT.')

    def test_every_dme_has_a_channel(self):
        dmes = [entry for entry in self.exported['navaids']
                if entry['type'] == 'DME']
        self.assertEqual(len(dmes), 31)
        self.assertTrue(
            all(isinstance(entry['channel'], str) for entry in dmes))
        self.assertTrue(all(entry['frequency'] is None for entry in dmes))

    def test_one_dme_has_no_paired_frequency(self):
        dmes = [entry for entry in self.exported['navaids']
                if entry['type'] == 'DME']
        self.assertEqual(
            sum(1 for entry in dmes
                if entry['paired_frequency_mhz'] is not None),
            30)
        self.assertIsNone(self.by_id['LON']['paired_frequency_mhz'])

    def test_vor_rows_are_not_exported(self):
        self.assertNotIn('ADN', self.by_id)
        self.assertNotIn('PTH', self.by_id)


class TestExportNavaidsRules(unittest.TestCase):

    def test_missing_ndb_frequency_is_skipped(self):
        result = export_navaids([_synthetic('NDB')])
        self.assertEqual(result['navaids'], [])
        self.assertEqual(result['skipped'], [{
            'id': 'XXX',
            'name': 'TEST',
            'type': 'NDB',
            'reason': 'missing frequency',
        }])

    def test_missing_dme_channel_is_skipped(self):
        result = export_navaids([_synthetic('DME')])
        self.assertEqual(result['navaids'], [])
        self.assertEqual(result['skipped'][0]['reason'], 'missing channel')

    def test_dme_without_paired_frequency_is_exported(self):
        result = export_navaids([_synthetic('DME', channel='109Y')])
        self.assertEqual(result['skipped'], [])
        entry = result['navaids'][0]
        self.assertEqual(entry['channel'], '109Y')
        self.assertIsNone(entry['paired_frequency_mhz'])

    def test_ndb_frequency_keeps_the_printed_text(self):
        record = _synthetic(
            'NDB', frequency={'text': '433.500', 'value': 433.5,
                              'unit': 'kHz'})
        entry = export_navaids([record])['navaids'][0]
        self.assertEqual(entry['frequency'],
                         {'value': '433.500', 'unit': 'kHz'})

    def test_elevation_not_in_feet_is_skipped(self):
        record = _synthetic(
            'DME', channel='109Y',
            elevation={'text': '100', 'value': 100.0, 'unit': 'M'})
        result = export_navaids([record])
        self.assertEqual(result['navaids'], [])
        self.assertEqual(result['skipped'][0]['reason'],
                         'elevation in M, not FT')

    def test_paired_frequency_not_in_mhz_is_skipped(self):
        record = _synthetic(
            'DME', channel='109Y',
            paired={'text': '116.250', 'value': 116.25, 'unit': 'kHz'})
        result = export_navaids([record])
        self.assertEqual(result['navaids'], [])
        self.assertEqual(result['skipped'][0]['reason'],
                         'paired frequency in kHz, not MHz')

    def test_vor_row_is_ignored(self):
        result = export_navaids([_synthetic('VOR')])
        self.assertEqual(result['navaids'], [])
        self.assertEqual(result['skipped'], [])


class TestWriteNavaidsFile(unittest.TestCase):

    def test_writes_navaids_without_a_sidecar(self):
        with tempfile.TemporaryDirectory() as directory:
            result = write_navaids_file(
                ENR41.read_text(encoding='utf-8'), directory)
            self.assertEqual(len(result['navaids']), 33)
            self.assertEqual(result['skipped'], [])
            self.assertEqual(
                sorted(path.name for path in
                       pathlib.Path(directory).iterdir()),
                [NAVAIDS_FILE])
            with open(pathlib.Path(directory) / NAVAIDS_FILE,
                      encoding='utf-8') as handle:
                self.assertEqual(json.load(handle), result['navaids'])

    def test_stale_sidecar_is_removed(self):
        with tempfile.TemporaryDirectory() as directory:
            for filename in (NAVAIDS_FILE, NAVAIDS_SKIPPED_FILE):
                (pathlib.Path(directory) / filename).write_text(
                    'stale', encoding='utf-8')
            write_navaids_file(ENR41.read_text(encoding='utf-8'), directory)
            self.assertFalse(
                (pathlib.Path(directory) / NAVAIDS_SKIPPED_FILE).exists())

    def test_sidecar_is_written_when_a_row_is_skipped(self):
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch('eaip.export.parse_enr41',
                           return_value=[_synthetic('NDB')]):
            result = write_navaids_file('<html></html>', directory)
            self.assertEqual(result['skipped'][0]['reason'],
                             'missing frequency')
            with open(pathlib.Path(directory) / NAVAIDS_SKIPPED_FILE,
                      encoding='utf-8') as handle:
                self.assertEqual(json.load(handle), result['skipped'])


class TestExportAllWiring(unittest.TestCase):

    def test_export_all_writes_navaids(self):
        self.assertIn(NAVAIDS_FILE, OUTPUT_FILES)
        with tempfile.TemporaryDirectory() as directory:
            result = export_all(out_dir=directory, fixtures_dir=FIXTURES)
            self.assertEqual(len(result['navaids']['navaids']), 33)
            self.assertEqual(result['navaids']['skipped'], [])
            path = pathlib.Path(directory) / NAVAIDS_FILE
            self.assertTrue(path.is_file())
            self.assertFalse(
                (pathlib.Path(directory) / NAVAIDS_SKIPPED_FILE).exists())
            with open(path, encoding='utf-8') as handle:
                self.assertEqual(json.load(handle),
                                 result['navaids']['navaids'])

    def test_main_prints_the_count_and_absent_sidecar(self):
        with tempfile.TemporaryDirectory() as directory:
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout), \
                    contextlib.redirect_stderr(io.StringIO()):
                main(out_dir=directory, fixtures_dir=FIXTURES)
            printed = stdout.getvalue()
        self.assertIn(f'{NAVAIDS_FILE}: 33 entries', printed)
        self.assertIn(f'{NAVAIDS_SKIPPED_FILE}: not written', printed)


if __name__ == '__main__':
    unittest.main()

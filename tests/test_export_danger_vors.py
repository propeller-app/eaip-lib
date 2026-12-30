import json
import pathlib
import re
import tempfile
import unittest

from eaip.enr41 import parse_enr41
from eaip.enr51 import parse_enr51, parse_enr51_boundaries
from eaip.export import (export_danger, export_vors,
                         write_danger_vors_files)


ENR51 = pathlib.Path(__file__).parent / 'fixtures' / 'EG-ENR-5.1.html'
ENR41 = pathlib.Path(__file__).parent / 'fixtures' / 'EG-ENR-4.1.html'

DANGER_KEYS = {
    'name', 'upper_limit', 'lower_limit', 'ident', 'eaip_ident', 'boundary',
    'section', 'approximate', 'exclusions', 'source', 'markers',
    'activated_by_notam',
}
MARKERS = ('suacs', 'suaais', 'preflight', 'si')
UPPER_RE = re.compile(r'^(FL\d+|UNL|\d+ FT (ALT|AGL))$')
VORS_KEYS = {
    'id', 'location', 'frequency', 'dme', 'rotation', 'name', 'type',
    'source', 'rotation_source',
}


def _synthetic_vor(ident='XXX', declination=None, magnetic_variation=None):
    return {
        'id': ident,
        'name': 'TEST',
        'type': 'VOR',
        'components': ['VOR'],
        'frequency': {'text': '123.450', 'value': 123.45, 'unit': 'MHz'},
        'dme': None,
        'location': {'text': '510000.00N 0010000.00W',
                     'lat': 51.0, 'lng': -1.0},
        'elevation': None,
        'magnetic_variation': magnetic_variation,
        'declination': declination,
    }


def _synthetic_danger(upper='1000 FT ALT', lower='SFC', remarks=None,
                      activation=None):
    return {
        'ident': 'EGX001',
        'name': 'TEST',
        'section': 'Danger Area',
        'remarks': remarks,
        'activation': list(activation or []),
        'limits': {
            'upper': {'text': upper, 'value': None, 'uom': None,
                      'code': None, 'annotation': None},
            'lower': None if lower is None else {
                'text': lower, 'value': None, 'uom': None,
                'code': None, 'annotation': None},
        },
    }


class TestExportDanger(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.enr51_html = ENR51.read_text(encoding='utf-8')
        cls.records = parse_enr51(cls.enr51_html)
        cls.boundaries, cls.failed = parse_enr51_boundaries(cls.records)
        cls.exported = export_danger(cls.records, cls.boundaries)

    def test_counts(self):
        # 1307 records = 268 exported + 1039 skipped.
        # EGR<n>U records are unmanned-only (fixture line 16178): 812 skipped
        # as "uas_only", including 2 whose upper limit is UNL.
        # Exported upper forms: ALT 166 + FL 59 + UNL 43 = 268.
        # Skipped reason remaining: "As Per AUP / UUP" 227. No record is
        # skipped for UNL any more.
        self.assertEqual(len(self.records), 1307)
        self.assertEqual(self.failed, [])
        self.assertEqual(len(self.exported['danger']), 268)
        self.assertEqual(len(self.exported['skipped']), 1039)
        self.assertEqual(
            {reason: sum(1 for entry in self.exported['skipped']
                         if entry['reason'] == reason)
             for reason in ('uas_only', 'As Per AUP / UUP', 'UNL')},
            {'uas_only': 812, 'As Per AUP / UUP': 227, 'UNL': 0})

    def test_entry_shape(self):
        for entry in self.exported['danger']:
            self.assertEqual(set(entry), DANGER_KEYS)
            self.assertIsInstance(entry['name'], str)
            self.assertTrue(entry['name'])
            self.assertIsInstance(entry['ident'], str)
            self.assertTrue(entry['ident'])
            self.assertIsInstance(entry['upper_limit'], str)
            self.assertIsInstance(entry['lower_limit'], str)
            self.assertIn(entry['section'],
                          {'Danger Area', 'Prohibited Area',
                           'Restricted Area'})
            self.assertIsInstance(entry['approximate'], bool)
            self.assertIsInstance(entry['exclusions'], list)
            self.assertIsInstance(entry['markers'], list)
            self.assertEqual(entry['markers'], [marker for marker in MARKERS
                                                if marker in entry['markers']])
            self.assertIsInstance(entry['activated_by_notam'], bool)
            self.assertEqual(entry['source'], 'ENR-5.1')
            self.assertTrue(entry['boundary'])
            for point in entry['boundary']:
                self.assertEqual(set(point), {'lat', 'lng'})
                self.assertIsInstance(point['lat'], float)
                self.assertIsInstance(point['lng'], float)
            self.assertEqual(entry['boundary'][0], entry['boundary'][-1])
        idents = [entry['ident'] for entry in self.exported['danger']]
        self.assertEqual(len(idents), len(set(idents)))

    def test_every_exported_upper_is_a_known_form(self):
        # UNL is exported as printed; the renderer must handle it without
        # expecting a digit in every label.
        for entry in self.exported['danger']:
            self.assertRegex(entry['upper_limit'], UPPER_RE)
        self.assertTrue(any(entry['upper_limit'] == 'UNL'
                            for entry in self.exported['danger']))

    def test_uas_only_records_are_skipped_before_unl(self):
        # Fixture line 16178: idents starting EGR<n>U (n = one digit) apply to
        # Unmanned Aircraft Systems only. 810 have a numeric upper limit and
        # 2 (EGR4U011A, EGR4U012) print UNL; the uas_only check comes first.
        skipped = {entry['ident']: entry['reason']
                   for entry in self.exported['skipped']}
        uas = [ident for ident in skipped if re.match(r'^EGR\dU', ident)]
        self.assertEqual(len(uas), 812)
        self.assertTrue(all(skipped[ident] == 'uas_only' for ident in uas))
        self.assertEqual(skipped['EGR4U011A'], 'uas_only')
        self.assertEqual(skipped['EGR4U012'], 'uas_only')
        exported = [entry['ident'] for entry in self.exported['danger']]
        self.assertFalse(any(re.match(r'^EGR\dU', ident) for ident in exported))
        self.assertNotIn('EGR1U001A', exported)

    def test_manned_d_p_r_records_are_unchanged(self):
        # Removing the EGR<n>U records leaves every other exported record.
        by_ident = {entry['eaip_ident']: entry
                    for entry in self.exported['danger']}
        for ident, section in (('EGD001', 'Danger Area'),
                               ('EGP611', 'Prohibited Area'),
                               ('EGP813', 'Prohibited Area'),
                               ('EGR323', 'Restricted Area'),
                               ('EGR610A', 'Restricted Area')):
            self.assertEqual(by_ident[ident]['section'], section)
        self.assertEqual(
            {section: sum(1 for entry in self.exported['danger']
                          if entry['section'] == section)
             for section in ('Danger Area', 'Prohibited Area',
                             'Restricted Area')},
            {'Danger Area': 219, 'Prohibited Area': 2,
             'Restricted Area': 47})
        # All non-UAS records with a numeric upper limit or UNL are exported.
        expected = {
            record['ident'] for record in self.records
            if not re.match(r'^EGR\dU', record['ident'])
            and ((upper := ((record['limits'].get('upper') or {})
                            .get('text') or '')) == 'UNL'
                 or re.search(r'\d', upper) is not None)}
        self.assertEqual(set(by_ident), expected)

    def test_approximate_records_are_flagged(self):
        flagged = [entry['eaip_ident'] for entry in self.exported['danger']
                   if entry['approximate']]
        # The 6 approximate ENR-5.1 records; all fall in the exported set.
        self.assertEqual(flagged, ['EGD012', 'EGD031', 'EGD138D',
                                   'EGD401', 'EGD710', 'EGD802'])

    def test_named_records(self):
        by_ident = {entry['eaip_ident']: entry
                    for entry in self.exported['danger']}
        # EGD001: fixture upper "1000 FT ALT", lower "SFC".
        self.assertEqual(by_ident['EGD001']['name'], 'TREVOSE HEAD')
        self.assertEqual(by_ident['EGD001']['upper_limit'], '1000 FT ALT')
        self.assertEqual(by_ident['EGD001']['lower_limit'], 'SFC')
        # EGR1U001A: fixture upper "2000 FT AGL", but the ident is
        # unmanned-only, so it is skipped (see test_uas_only_records...).
        self.assertNotIn('EGR1U001A', by_ident)
        # EGD064A: fixture upper "FL 660" -> "FL660".
        self.assertEqual(by_ident['EGD064A']['upper_limit'], 'FL660')
        # EGD005A is a strict circle: 121-point closed ring.
        self.assertEqual(len(by_ident['EGD005A']['boundary']), 121)
        # UNL is exported as printed; EGR160's River Thames exclusion stays on
        # the parsed boundary but no exported record carries an exclusion.
        self.assertEqual(by_ident['EGR160']['upper_limit'], 'UNL')
        self.assertEqual(by_ident['EGR160']['lower_limit'], 'SFC')
        self.assertEqual(by_ident['EGD124']['upper_limit'], 'UNL')
        self.assertTrue(any('River Thames' in phrase
                            for phrase in self.boundaries['EGR160']['exclusions']))
        self.assertTrue(any('River Thames' in phrase
                            for phrase in by_ident['EGR160']['exclusions']))
        for entry in self.exported['danger']:
            if entry['eaip_ident'] != 'EGR160':
                self.assertEqual(entry['exclusions'], [])

    def test_markers_match_the_paper_check(self):
        by_ident = {entry['eaip_ident']: entry
                    for entry in self.exported['danger']}
        self.assertEqual(by_ident['EGD124']['markers'],
                         ['suacs', 'suaais', 'preflight', 'si'])
        self.assertEqual(by_ident['EGD136']['markers'],
                         ['suaais', 'preflight', 'si'])
        self.assertEqual(by_ident['EGD201A']['markers'],
                         ['suacs', 'suaais', 'preflight'])

    def test_marker_counts(self):
        self.assertEqual(
            {marker: sum(1 for entry in self.exported['danger']
                         if marker in entry['markers'])
             for marker in MARKERS},
            {'suacs': 79, 'suaais': 197, 'preflight': 145, 'si': 86})

    def test_markers_can_be_empty(self):
        # 29 exported areas have none of the four markers.
        self.assertEqual(
            sum(1 for entry in self.exported['danger']
                if entry['markers'] == []),
            29)

    def test_notam_activation_flag_counts(self):
        # Explicit printed phrase "activated by NOTAM" (case-insensitive)
        # occurs on 205 of the 1307 fixture areas, all exported:
        # 201 Danger Area + 4 Restricted Area.
        by_ident = {entry['eaip_ident']: entry
                    for entry in self.exported['danger']}
        self.assertEqual(
            sum(entry['activated_by_notam']
                for entry in self.exported['danger']), 205)
        self.assertEqual(
            {section: sum(entry['activated_by_notam']
                          for entry in self.exported['danger']
                          if entry['section'] == section)
             for section in ('Danger Area', 'Prohibited Area',
                             'Restricted Area')},
            {'Danger Area': 201, 'Prohibited Area': 0,
             'Restricted Area': 4})
        self.assertIs(by_ident['EGD001']['activated_by_notam'], True)
        self.assertIs(by_ident['EGD123']['activated_by_notam'], False)
        self.assertIs(by_ident['EGR157']['activated_by_notam'], False)
        self.assertTrue(all('activated_by_notam' in entry
                            for entry in self.exported['skipped']))
        self.assertFalse(any(entry['activated_by_notam']
                             for entry in self.exported['skipped']))

    def test_notam_activation_flag_never_infers(self):
        # Only the printed "activated by NOTAM" wording sets the flag.
        # Scheduled-plus-NOTAM and mixed case count; AUP/UUP, J Series NOTAM
        # wording without the phrase, H24 and "See above." do not.
        def flag(activation):
            record = _synthetic_danger(activation=activation)
            boundaries = {'EGX001': {
                'points': [{'lat': 1.0, 'lng': 2.0}],
                'exclusions': [], 'approximate': False}}
            return export_danger([record], boundaries)['danger'][0][
                'activated_by_notam']
        self.assertIs(flag(['Activated by NOTAM.']), True)
        self.assertIs(flag(['0800-1600 (0700-1500); and as activated by NOTAM.']), True)
        self.assertIs(flag(['Mon-Thu 0900-1630; and as Activated by NOTAM.']), True)
        self.assertIs(flag(['Activated by NOTAM.\nOnly available HN.']), True)
        self.assertIs(flag([]), False)
        self.assertIs(flag(['H24']), False)
        self.assertIs(flag(['As Per AUP / UUP']), False)
        self.assertIs(flag(['See above.']), False)
        self.assertIs(flag([
            'Not permanently active. Periods when restrictions in place '
            'promulgated by J Series NOTAM.']), False)


class TestExportVors(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.enr41_html = ENR41.read_text(encoding='utf-8')
        cls.records = parse_enr41(cls.enr41_html)
        cls.exported = export_vors(cls.records)

    def test_counts(self):
        # 54 rows = 21 with a VOR component (20 VOR/DME + 1 VOR-only PTH).
        # Skipped = 31 DME-only + 2 NDB = 33.
        self.assertEqual(len(self.records), 54)
        self.assertEqual(len(self.exported['vors']), 21)
        self.assertEqual(len(self.exported['skipped']), 33)
        self.assertEqual(
            {kind: sum(1 for entry in self.exported['skipped']
                       if entry['type'] == kind)
             for kind in ('DME', 'NDB')},
            {'DME': 31, 'NDB': 2})

    def test_entry_shape(self):
        for entry in self.exported['vors']:
            self.assertEqual(set(entry), VORS_KEYS)
            self.assertIsInstance(entry['id'], str)
            self.assertTrue(entry['id'])
            self.assertIsInstance(entry['frequency'], str)
            self.assertIsInstance(entry['dme'], bool)
            self.assertIsInstance(entry['rotation'], float)
            self.assertIn(entry['rotation_source'],
                          {'declination', 'magnetic_variation'})
            self.assertEqual(entry['source'], 'ENR-4.1')
            self.assertEqual(set(entry['location']), {'lat', 'lng'})
            self.assertIsInstance(entry['location']['lat'], float)
            self.assertIsInstance(entry['location']['lng'], float)
        ids = [entry['id'] for entry in self.exported['vors']]
        self.assertEqual(len(ids), len(set(ids)))

    def test_adn(self):
        entry = next(entry for entry in self.exported['vors']
                     if entry['id'] == 'ADN')
        self.assertEqual(entry['frequency'], '114.3')
        self.assertIs(entry['dme'], True)
        self.assertEqual(entry['rotation'], -0.4)
        self.assertEqual(entry['rotation_source'], 'declination')

    def test_no_exported_vor_lacks_declination(self):
        # Every one of the 21 exported VORs has a declination in the fixture,
        # so no fixture record exercises the magnetic_variation fallback.
        self.assertTrue(all(entry['rotation_source'] == 'declination'
                            for entry in self.exported['vors']))

    def test_pth_is_vor_only(self):
        entry = next(entry for entry in self.exported['vors']
                     if entry['id'] == 'PTH')
        self.assertIs(entry['dme'], False)
        self.assertEqual(entry['frequency'], '110.4')
        # PTH declination 0.5W -> rotation +0.5.
        self.assertEqual(entry['rotation'], 0.5)


class TestDangerVorsStrictness(unittest.TestCase):

    def test_navaid_without_declination_or_variation_raises(self):
        record = _synthetic_vor()
        with self.assertRaisesRegex(ValueError, 'declination'):
            export_vors([record])

    def test_magnetic_variation_fallback(self):
        record = _synthetic_vor(
            magnetic_variation={'text': '1.25°E', 'value': 1.25,
                                'year': 2027})
        result = export_vors([record])
        entry = result['vors'][0]
        self.assertEqual(entry['rotation'], -1.25)
        self.assertEqual(entry['rotation_source'], 'magnetic_variation')

    def test_marker_wording_variants(self):
        # Case and hyphen spelling are normalised; the printed wording uses
        # the same four marker phrases.
        record = _synthetic_danger(
            remarks='Service: suacs: ... SUAAIS: ...\n'
                    'Contact: Pre-Flight Information / Booking: ...\n'
                    'SI 1981/1882.')
        boundaries = {'EGX001': {'points': [{'lat': 1.0, 'lng': 2.0}],
                                 'exclusions': [], 'approximate': False}}
        entry = export_danger([record], boundaries)['danger'][0]
        self.assertEqual(entry['markers'],
                         ['suacs', 'suaais', 'preflight', 'si'])

    def test_marker_near_misses_are_ignored(self):
        # 3-digit-first SI references, legislation links and the unspecific
        # "New SI issued" wording are not "SI yyyy/nnnn" lines. "Preflight"
        # without the hyphen is likewise not the printed marker wording.
        record = _synthetic_danger(
            remarks='SI 907/2018. SI 276/2025 283/2025.\n'
                    'SI: https://www.legislation.gov.uk/\n'
                    'New SI issued on activation.\n'
                    'Preflight information.')
        boundaries = {'EGX001': {'points': [{'lat': 1.0, 'lng': 2.0}],
                                 'exclusions': [], 'approximate': False}}
        entry = export_danger([record], boundaries)['danger'][0]
        self.assertEqual(entry['markers'], [])

    def test_unknown_danger_limit_raises(self):
        record = _synthetic_danger(upper='1000 FT BANANA')
        with self.assertRaisesRegex(ValueError, 'unknown upper'):
            export_danger([record], {})

    def test_missing_lower_limit_is_empty_string(self):
        record = _synthetic_danger(lower=None)
        boundaries = {'EGX001': {'points': [{'lat': 1.0, 'lng': 2.0}],
                                 'exclusions': [], 'approximate': False}}
        entry = export_danger([record], boundaries)['danger'][0]
        self.assertEqual(entry['lower_limit'], '')

    def test_synthetic_unl_is_exported(self):
        record = _synthetic_danger(upper='UNL')
        boundaries = {'EGX001': {'points': [{'lat': 1.0, 'lng': 2.0}],
                                 'exclusions': [], 'approximate': False}}
        result = export_danger([record], boundaries)
        self.assertEqual(result['skipped'], [])
        self.assertEqual(result['danger'][0]['upper_limit'], 'UNL')

    def test_synthetic_aup_is_skipped(self):
        record = _synthetic_danger(upper='As Per AUP / UUP')
        result = export_danger([record], {})
        self.assertEqual(result['danger'], [])
        self.assertEqual(result['skipped'][0]['reason'], 'As Per AUP / UUP')
        self.assertIs(result['skipped'][0]['activated_by_notam'], False)


class TestWriteFiles(unittest.TestCase):

    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            result = write_danger_vors_files(
                ENR51.read_text(encoding='utf-8'),
                ENR41.read_text(encoding='utf-8'), directory)
            expected = {
                'danger.json': result['danger']['danger'],
                'danger_skipped.json': result['danger']['skipped'],
                'vors.json': result['vors']['vors'],
                'vors_skipped.json': result['vors']['skipped'],
            }
            self.assertEqual(len(expected['danger.json']), 268)
            self.assertEqual(len(expected['vors.json']), 21)
            for filename, value in expected.items():
                with open(pathlib.Path(directory) / filename,
                          encoding='utf-8') as handle:
                    self.assertEqual(json.load(handle), value)
            self.assertEqual(
                sorted(path.name for path in pathlib.Path(directory).iterdir()),
                sorted(expected))

import json
import pathlib
import tempfile
import unittest
from unittest import mock

from eaip.enr21 import parse_enr21, tmz_rmz_flags
from eaip.airspace.boundary import parse_boundaries
from eaip.export import (TMZ_RMZ_FAILURES_FILE, TMZ_RMZ_FILE,
                         export_ad2_airspaces, export_airspaces,
                         write_airspace_files)


FIXTURES = pathlib.Path(__file__).parent / 'fixtures'
ENR_FIXTURE = FIXTURES / 'EG-ENR-2.1.html'


def _synthetic(name, class_='D', frequency='123.450'):
    record = {
        'name': name,
        'bands': [{'upper': 'FL 195', 'lower': 'SFC',
                   'minimum': None, 'class': class_}],
        'units': [{'frequencies': [frequency]}],
    }
    boundary = {'points': [{'lat': 51.0, 'lng': -1.0},
                           {'lat': 51.0, 'lng': -1.0}],
                'exclusions': []}
    return record, {name: boundary}


def _fake_airfield(icao, rows):
    airfield = mock.Mock()
    airfield.icao = icao
    airfield.data = {'2.17': {'data': [[], []] + rows}}
    return airfield


def _zone_row(name, lateral='A circle, 2 NM radius, centred at '
              '520000N 0010000W', cls='G', upper='2500 FT ALT', lower='SFC',
              remarks='-'):
    return [
        f'{name}\n{lateral}',
        f'Upper limit: {upper}\nLower limit: {lower}',
        cls, 'TEST RADAR\nEnglish', '5000 FT', '-', remarks,
    ]


def _fmc_page(heading, paragraphs):
    body = ''.join(f'<p>{text}</p>' for text in paragraphs)
    return (
        '<html><body>'
        f'<div id="EGZZ-AD-2.22.5"><h6>{heading}</h6>{body}</div>'
        '</body></html>'
    )


def _cta_page(name, boundary, remarks):
    rows = [
        f'<tr row_id="1"><td>'
        f'<span class="SD">{name}</span>'
        '<span class="sdParams">TAIRSPACE;TXT_NAME</span><br>'
        f'{boundary}<br>'
        'Upper limit: FL 100<br>Lower limit: SFC<br>Class: D'
        '</td><td><p>TEST APP</p>'
        '<span class="sdParams">TUNIT</span></td>'
        f'<td><p>{remarks}</p></td></tr>'
    ]
    return '<html><body><table>' + ''.join(rows) + '</table></body></html>'


class TestRemarkFlags(unittest.TestCase):

    GOOD_BOUNDARY = ('520000N 0010000W - 520000N 0000000W '
                     '- 521000N 0000000W - 520000N 0010000W')

    def test_exact_tmz_phrases_flag_tmz_only(self):
        cases = [
            ('TEST CTA',
             'Part of ATS Route L602.\n\n'
             'Class E + TMZ (Transponder Mandatory Zone).\n\nUAS notes.'),
            ('HOLYHEAD CTA 15',
             'Note: Holyhead CTA 15 is a TMZ (Transponder Mandatory Zone).\n'
             'Carriage and operation of a transponder is mandatory.'),
            ('HOLYHEAD CTA 16',
             'Part of ATS Route Y911.\n\n'
             'Note 1: Holyhead CTA 16 is a TMZ '
             '(Transponder Mandatory Zone).\nCarriage is mandatory.'),
            ('SCOTTISH TMA 1',
             'Within the lateral boundaries of Scottish TMA 1 between '
             '6000 FT ALT and FL 100 is a TMZ '
             '(Transponder Mandatory Zone). Carriage is mandatory.'),
        ]
        for name, remarks in cases:
            with self.subTest(name=name):
                self.assertEqual(tmz_rmz_flags(name, remarks), (True, False))

    def test_exact_rmz_phrases_flag_rmz_only(self):
        cases = [
            ('TEST CTA', 'Class G + RMZ (Radio Mandatory Zone).'),
            ('TEST CTA 1',
             'Note 2: Test CTA 1 is an RMZ (Radio Mandatory Zone).'),
            ('TEST TMA 2',
             'Within the lateral boundaries of Test TMA 2 is an RMZ '
             '(Radio Mandatory Zone).'),
        ]
        for name, remarks in cases:
            with self.subTest(name=name):
                self.assertEqual(tmz_rmz_flags(name, remarks), (False, True))

    def test_loose_or_borderline_phrases_are_excluded(self):
        cases = [
            ('TEST CTA',
             'This CTA contains TMZ (Transponder Mandatory Zone).'),
            ('TEST CTA',
             'Adjacent to the TMZ (Transponder Mandatory Zone).'),
            ('TEST CTA',
             'Below the RMZ (Radio Mandatory Zone).'),
            ('TEST CTA',
             'The TMZ (Transponder Mandatory Zone) lies above this CTA.'),
            ('TEST CTA',
             'Test CTA is not a TMZ (Transponder Mandatory Zone).'),
            ('TEST CTA', 'Test CTA is a TMZ.'),
            ('TEST CTA', 'Class E + TMZ.'),
            ('TEST CTA 1',
             'Test CTA 10 is a TMZ (Transponder Mandatory Zone).'),
            ('TEST CTA',
             'Within the lateral boundaries of OTHER TMA is a TMZ '
             '(Transponder Mandatory Zone).'),
        ]
        for name, remarks in cases:
            with self.subTest(remarks=remarks):
                self.assertEqual(tmz_rmz_flags(name, remarks), (False, False))

    def test_missing_remarks_are_false(self):
        self.assertEqual(tmz_rmz_flags('TEST CTA', None), (False, False))
        self.assertEqual(tmz_rmz_flags('TEST CTA', ''), (False, False))


class TestEnr21TmzFlags(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.html = ENR_FIXTURE.read_text(encoding='utf-8')
        cls.records = parse_enr21(cls.html)
        cls.boundaries, cls.failed = parse_boundaries(cls.records)
        cls.exported = export_airspaces(cls.records, cls.boundaries)

    def test_fixture_flags_match_the_27_remarks(self):
        self.assertEqual(self.failed, [])
        ctas = self.exported['ctas']
        tma = self.exported['tma']
        tmz_cta = {entry['name'] for entry in ctas if entry['tmz']}
        tmz_tma = {entry['name'] for entry in tma if entry['tmz']}
        self.assertEqual(len(tmz_cta), 22)
        self.assertEqual(sum(1 for entry in ctas if entry['tmz']), 22)
        self.assertEqual(tmz_tma, {
            'SCOTTISH TMA 1', 'SCOTTISH TMA 2', 'SCOTTISH TMA 3',
            'SCOTTISH TMA 4', 'SCOTTISH TMA 5',
        })
        self.assertEqual(sum(1 for entry in tma if entry['tmz']), 10)
        self.assertIn('ARGYLL CTA 1', tmz_cta)
        self.assertIn('FARNBOROUGH CTA 9', tmz_cta)
        self.assertIn('HOLYHEAD CTA 16', tmz_cta)
        self.assertIn('MORAY CTA 16', tmz_cta)
        self.assertNotIn('MORAY CTA 14', tmz_cta)
        for entry in ctas + tma:
            self.assertFalse(entry['rmz'], entry['name'])
        for entry in self.exported['ctrs'] + self.exported['fir_uir']:
            self.assertNotIn('tmz', entry)
            self.assertNotIn('rmz', entry)

    def test_invented_remark_flags_are_exported(self):
        record, boundaries = _synthetic('TEST CTA')
        record['remarks'] = 'Test CTA is a TMZ (Transponder Mandatory Zone).'
        rmz, rmz_boundaries = _synthetic('OTHER TMA')
        rmz['remarks'] = (
            'Within the lateral boundaries of Other TMA is an RMZ '
            '(Radio Mandatory Zone).')
        plain, plain_boundaries = _synthetic('PLAIN CTA')
        plain['remarks'] = 'Contains TMZ wording is not enough.'
        merged = dict(boundaries)
        merged.update(rmz_boundaries)
        merged.update(plain_boundaries)
        result = export_airspaces([record, rmz, plain], merged)
        by_name = {entry['name']: entry
                   for entry in result['ctas'] + result['tma']}
        self.assertTrue(by_name['TEST CTA']['tmz'])
        self.assertFalse(by_name['TEST CTA']['rmz'])
        self.assertFalse(by_name['OTHER TMA']['tmz'])
        self.assertTrue(by_name['OTHER TMA']['rmz'])
        self.assertFalse(by_name['PLAIN CTA']['tmz'])
        self.assertFalse(by_name['PLAIN CTA']['rmz'])


class TestAd2TmzRmzExport(unittest.TestCase):

    def _export(self, pages, rows_by_page):
        airfields = [_fake_airfield(icao, rows)
                     for icao, rows in rows_by_page]
        with mock.patch('eaip.get_airfield_from_raw_html',
                        side_effect=airfields):
            return export_ad2_airspaces(pages)

    def test_tmz_row_is_exported_and_stays_in_skipped(self):
        page = _fmc_page(
            'Frequency Monitoring Code (FMC)',
            ['Maintaining a listening watch only on Test Radar frequency, '
             '118.580 MHz, are encouraged to select SSR code 4572.'])
        rows = [_zone_row('TEST CTR TMZ', remarks='TMZ remarks.')]
        result = self._export({'EG-AD-2.EGZZ.html': page}, [('EGZZ', rows)])
        self.assertEqual(result['ctrs'], [])
        self.assertEqual(result['atzs'], [])
        self.assertEqual(result['skipped'], [{
            'name': 'TEST CTR TMZ', 'reason': 'not a CTR or ATZ',
            'icao': 'EGZZ',
        }])
        self.assertEqual(result['failures'], [])
        self.assertEqual(result['tmz_rmz_failures'], [])
        self.assertEqual(len(result['tmz_rmz']), 1)
        entry = result['tmz_rmz'][0]
        self.assertEqual(entry['name'], 'TEST CTR TMZ')
        self.assertEqual(entry['_class'], 'G')
        self.assertEqual(entry['upper_limit'], '2500 FT ALT')
        self.assertEqual(entry['lower_limit'], 'SFC')
        self.assertEqual(entry['frequency'], '118.580')
        self.assertEqual(entry['remarks'], 'TMZ remarks.')
        self.assertEqual(entry['source'], 'EGZZ AD 2.17')
        self.assertTrue(entry['tmz'])
        self.assertFalse(entry['rmz'])
        self.assertEqual(entry['boundary'][0], entry['boundary'][-1])
        self.assertIn('A circle', entry['boundary_text'])

    def test_rmz_row_without_fmc_has_blank_frequency(self):
        rows = [_zone_row('TEST RMZ 2', upper='3000 FT ALT')]
        result = self._export({'EG-AD-2.EGZZ.html': '<html></html>'},
                              [('EGZZ', rows)])
        entry = result['tmz_rmz'][0]
        self.assertEqual(entry['name'], 'TEST RMZ 2')
        self.assertEqual(entry['frequency'], '')
        self.assertTrue(entry['rmz'])
        self.assertFalse(entry['tmz'])

    def test_unparseable_boundary_keeps_prose_and_reports_failure(self):
        prose = 'nonsense boundary prose'
        rows = [_zone_row('TEST RMZ', lateral=prose)]
        result = self._export({'EG-AD-2.EGZZ.html': '<html></html>'},
                              [('EGZZ', rows)])
        self.assertEqual(len(result['tmz_rmz']), 1)
        entry = result['tmz_rmz'][0]
        self.assertIsNone(entry['boundary'])
        self.assertEqual(entry['boundary_text'], prose)
        self.assertEqual(result['failures'], [])
        self.assertEqual(len(result['tmz_rmz_failures']), 1)
        failure = result['tmz_rmz_failures'][0]
        self.assertEqual(failure['name'], 'TEST RMZ')
        self.assertEqual(failure['icao'], 'EGZZ')
        self.assertIn('boundary failed to parse', failure['reason'])
        self.assertEqual(failure['boundary_text'], prose)

    def test_lands_end_rmz_stm_ndb_arc_centre_failure_is_pinned(self):
        boundary = (
            '501705N 0055014W - 501703N 0053706W - 500950N 0052951W - '
            '495559N 0053109W - 495602N 0055051W - 494924N 0061338W thence '
            'clockwise by the arc of a circle radius 6 NM centred on '
            '495451N 0061728W (STM NDB) to 500009N 0062148W - 500907N '
            '0055514W - 501705N 0055014W')
        rows = [_zone_row("LAND'S END RMZ", lateral=boundary)]
        result = self._export(
            {'EG-AD-2.EGHC.html': '<html></html>'}, [('EGHC', rows)])
        self.assertEqual(len(result['tmz_rmz']), 1)
        self.assertIsNone(result['tmz_rmz'][0]['boundary'])
        self.assertEqual(result['tmz_rmz'][0]['boundary_text'], boundary)
        self.assertEqual(result['failures'], [])
        self.assertEqual(result['tmz_rmz_failures'], [{
            'name': "LAND'S END RMZ",
            'icao': 'EGHC',
            'reason': (
                "boundary failed to parse: unparsed fragment: 'thence "
                'clockwise by the arc of a circle radius 6 NM centred on '
                '495451N 0061728W (STM NDB) to 500009N 0062148W - '
                "500907N '"),
            'boundary_text': boundary,
        }])

    def test_flying_zone_stays_unexported(self):
        rows = [_zone_row('TEST LOCAL FLYING ZONE')]
        result = self._export({'EG-AD-2.EGZZ.html': '<html></html>'},
                              [('EGZZ', rows)])
        self.assertEqual(result['tmz_rmz'], [])
        self.assertEqual(result['tmz_rmz_failures'], [])
        self.assertEqual([entry['name'] for entry in result['skipped']],
                         ['TEST LOCAL FLYING ZONE'])

    def test_identical_repeated_rmz_rows_are_exported_once(self):
        pages = {
            'EG-AD-2.EGJA.html': '<html></html>',
            'EG-AD-2.EGJB.html': '<html></html>',
        }
        rows = [_zone_row('TEST RMZ')]
        result = self._export(pages, [('EGJA', rows), ('EGJB', rows)])
        self.assertEqual(len(result['tmz_rmz']), 1)
        self.assertEqual(result['tmz_rmz'][0]['source'], 'EGJA AD 2.17')
        self.assertEqual(result['tmz_rmz_failures'], [])

    def test_differing_repeated_rows_raise(self):
        pages = {
            'EG-AD-2.EGJA.html': '<html></html>',
            'EG-AD-2.EGJB.html': '<html></html>',
        }
        with self.assertRaisesRegex(ValueError, 'repeated AD 2.17 rows differ'):
            self._export(pages, [
                ('EGJA', [_zone_row('TEST RMZ', upper='2500 FT ALT')]),
                ('EGJB', [_zone_row('TEST RMZ', upper='3000 FT ALT')]),
            ])

    def test_write_files_includes_tmz_rmz_and_failures(self):
        rows = [_zone_row('TEST RMZ', lateral='nonsense boundary prose')]
        with mock.patch('eaip.get_airfield_from_raw_html',
                        return_value=_fake_airfield('EGZZ', rows)):
            with tempfile.TemporaryDirectory() as directory:
                result = write_airspace_files(
                    '<html><body></body></html>', directory,
                    ad2_pages={'EG-AD-2.EGZZ.html': '<html></html>'})
                for key, filename in (
                        ('tmz_rmz', TMZ_RMZ_FILE),
                        ('tmz_rmz_failures', TMZ_RMZ_FAILURES_FILE)):
                    with open(pathlib.Path(directory) / filename,
                              encoding='utf-8') as handle:
                        self.assertEqual(json.load(handle), result[key])
                self.assertEqual(
                    result['tmz_rmz'][0]['boundary_text'],
                    'nonsense boundary prose')


if __name__ == '__main__':
    unittest.main()

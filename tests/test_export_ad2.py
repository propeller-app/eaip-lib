import math
import pathlib
import tempfile
import unittest
from unittest import mock

from eaip.airspace.boundary import parse_boundaries
from eaip.enr21 import parse_enr21
from eaip.export import (export_ad2_airspaces, export_airspaces,
                         export_airspaces_with_ad2, merge_ad2_airspaces,
                         write_airspace_files)
from eaip.export import _ad2_target, _single_class


FIXTURES = pathlib.Path(__file__).parent / 'fixtures'
ENR_FIXTURE = FIXTURES / 'EG-ENR-2.1.html'

EARTH_RADIUS_METRES = 6371000.0
NM_METRES = 1852.0


def _coord(text):
    """DMS ``lat/lng`` from the fixture text to decimal degrees."""
    lat_text, lng_text = text.split()
    lat = (int(lat_text[0:2]) + int(lat_text[2:4]) / 60
           + int(lat_text[4:6]) / 3600)
    lng = (int(lng_text[0:3]) + int(lng_text[3:5]) / 60
           + int(lng_text[5:7]) / 3600)
    if lat_text[-1] == 'S':
        lat = -lat
    if lng_text[-1] == 'W':
        lng = -lng
    return {'lat': lat, 'lng': lng}


def _distance_nm(a, b):
    lat1, lon1 = math.radians(a['lat']), math.radians(a['lng'])
    lat2, lon2 = math.radians(b['lat']), math.radians(b['lng'])
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return 2 * EARTH_RADIUS_METRES * math.asin(math.sqrt(h)) / NM_METRES


def _fake_airfield(icao, rows, frequencies=None):
    """An airfield object whose AD 2.17 table holds ``rows``.

    ``frequencies`` optionally populates an AD 2.18 table with one row per MHz
    value, so an override can be checked against a member page.
    """
    airfield = mock.Mock()
    airfield.icao = icao
    airfield.data = {'2.17': {'data': [[], []] + rows}}
    if frequencies is not None:
        airfield.data['2.18'] = {'data': [[], []] + [
            ['', '', f'{frequency:.3f} MHz', '', '', '', '']
            for frequency in frequencies
        ]}
    return airfield


def _ctr_row(name, centre='520000N 0010000W', upper='2000 FT ALT',
             cls='D'):
    return [
        f'{name}\nA circle, 2 NM radius, centred at {centre}',
        f'Upper limit: {upper}\nLower limit: SFC',
        cls, '-', '-', '-', '-',
    ]


def _atz_row(name, centre='520000N 0010000W'):
    return [
        f'{name}\nA circle, 2 NM radius, centred at {centre}',
        'Upper limit: 2000 FT ALT\nLower limit: SFC',
        'D', '-', '-', '-', '-',
    ]


def _fmc_page(heading, paragraphs, before='', after=''):
    """A small AD-2 page with an FMC section under ``heading``."""
    body = ''.join(f'<p>{text}</p>' for text in paragraphs)
    return (
        '<html><body>'
        f'<div id="EGZZ-AD-2.22.5"><h6>Other procedures</h6>{before}</div>'
        f'<div id="EGZZ-AD-2.22.6"><h6>{heading}</h6>{body}</div>'
        f'<div id="EGZZ-AD-2.22.7"><h6>More procedures</h6>{after}</div>'
        '</body></html>'
    )


class TestExportAD2(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.enr_html = ENR_FIXTURE.read_text(encoding='utf-8')
        cls.ad2_pages = {
            path.name: path.read_text(encoding='utf-8')
            for path in sorted(FIXTURES.glob('EG-AD-2.*.html'))
        }
        enr_records = parse_enr21(cls.enr_html)
        enr_boundaries, failed = parse_boundaries(enr_records)
        assert failed == []
        cls.enr_only = export_airspaces(enr_records, enr_boundaries)
        cls.exported = export_airspaces_with_ad2(cls.enr_html, cls.ad2_pages)
        cls.ctrs = {entry['name']: entry for entry in cls.exported['ctrs']}
        cls.atzs = {entry['name']: entry for entry in cls.exported['atzs']}

    def test_fixtures_are_sorted_and_complete(self):
        self.assertEqual(list(self.ad2_pages), [
            'EG-AD-2.EGKK.html', 'EG-AD-2.EGKR.html'])

    def test_counts(self):
        self.assertEqual(len(self.exported['ctrs']), 2)
        self.assertEqual(len(self.exported['atzs']), 2)
        self.assertEqual(len(self.exported['skipped']),
                         len(self.enr_only['skipped']))

    def test_london_gatwick_ctr(self):
        entry = self.ctrs['LONDON GATWICK CTR']
        brize = next(item for item in self.enr_only['ctrs']
                     if item['name'] == 'BRIZE NORTON CTR')
        self.assertEqual(set(entry), set(brize) | {'squawk_eaip'})
        self.assertEqual(entry['_class'], 'D')
        self.assertEqual(entry['upper_limit'], '2500 FT ALT')
        self.assertEqual(entry['lower_limit'], 'SFC')
        self.assertEqual(entry['frequency'], 126.825)
        self.assertEqual(entry['frequency_eaip'], 126.825)
        self.assertIs(entry['frequency_on_chart'], True)
        self.assertIs(entry['frequency_verified'], True)
        self.assertEqual(entry['squawk'], '7012')
        self.assertEqual(entry['squawk_eaip'], '7012')
        self.assertEqual(entry['source'], 'EGKK AD 2.17')
        self.assertEqual(entry['boundary'][0], entry['boundary'][-1])

    def test_london_gatwick_atz(self):
        entry = self.atzs['LONDON GATWICK ATZ']
        self.assertEqual(set(entry), {'name', 'boundary', 'source'})
        self.assertEqual(entry['source'], 'EGKK AD 2.17')
        self.assertEqual(entry['boundary'][0], entry['boundary'][-1])
        centre = _coord('510853N 0001125W')
        for point in entry['boundary']:
            self.assertAlmostEqual(_distance_nm(centre, point), 2.5,
                                   delta=0.01)

    def test_redhill_atz(self):
        entry = self.atzs['REDHILL ATZ']
        self.assertEqual(set(entry), {'name', 'boundary', 'source'})
        self.assertEqual(entry['source'], 'EGKR AD 2.17')
        points = entry['boundary']
        self.assertEqual(points[0], points[-1])
        self.assertGreater(len(points), 4)
        centre = _coord('511249N 0000819W')
        on_arc = [point for point in points
                  if abs(_distance_nm(centre, point) - 2.0) < 0.01]
        self.assertGreater(len(on_arc), 10)

    def test_brize_norton_ctr_unchanged(self):
        brize = next(entry for entry in self.enr_only['ctrs']
                     if entry['name'] == 'BRIZE NORTON CTR')
        self.assertEqual(self.ctrs['BRIZE NORTON CTR'], brize)

    def test_ctas_and_tma_are_unchanged(self):
        self.assertEqual(self.exported['ctas'], self.enr_only['ctas'])
        self.assertEqual(self.exported['tma'], self.enr_only['tma'])

    def test_ctas_and_tma_files_are_byte_identical(self):
        with tempfile.TemporaryDirectory() as before, \
                tempfile.TemporaryDirectory() as after:
            write_airspace_files(self.enr_html, before)
            write_airspace_files(self.enr_html, after,
                                 ad2_pages=self.ad2_pages)
            for filename in ('ctas.json', 'tma.json'):
                self.assertEqual(
                    (pathlib.Path(before) / filename).read_bytes(),
                    (pathlib.Path(after) / filename).read_bytes(),
                    filename)

    def test_write_files_round_trip_includes_atzs(self):
        with tempfile.TemporaryDirectory() as directory:
            result = write_airspace_files(
                self.enr_html, directory, ad2_pages=self.ad2_pages)
            self.assertEqual(result['ctrs'], self.exported['ctrs'])
            self.assertEqual(result['atzs'], self.exported['atzs'])
            self.assertTrue(
                (pathlib.Path(directory) / 'atzs.json').is_file())


class TestAD2FrequencyMonitoringCode(unittest.TestCase):

    def _export(self, page, rows):
        with mock.patch('eaip.get_airfield_from_raw_html',
                        return_value=_fake_airfield('EGZZ', rows)):
            return export_ad2_airspaces({'EG-AD-2.EGZZ.html': page})

    def test_code_from_heading_applies_to_every_ctr_on_the_page(self):
        page = _fmc_page(
            'Frequency Monitoring Code (FMC)',
            ['Pilots outside the area may select SSR code 4572.'],
            before='<p>Select code 1111 for something else.</p>',
            after='<p>Select code 2222 for something else.</p>')
        result = self._export(page, [
            _ctr_row('TEST CTR 1'),
            _ctr_row('TEST CTR 2', centre='530000N 0020000W'),
        ])
        self.assertEqual([entry['squawk'] for entry in result['ctrs']],
                         ['4572', '4572'])
        self.assertEqual([entry['squawk_eaip'] for entry in result['ctrs']],
                         ['4572', '4572'])

    def test_code_outside_the_fmc_paragraph_is_not_used(self):
        page = _fmc_page(
            'Other procedures',
            ['Select code 4572 for something else.'])
        result = self._export(page, [_ctr_row('TEST CTR')])
        self.assertEqual(result['ctrs'][0]['squawk'], '')

    def test_two_printed_codes_chart_uses_the_primary_only(self):
        page = _fmc_page(
            'Frequency Monitoring Code (FMC)',
            ['Select SSR code 7366 (7367 for student solo pilots).',
             'Whilst squawking 7366/7367, listen out.'])
        result = self._export(page, [_ctr_row('TEST CTR')])
        self.assertEqual(result['ctrs'][0]['squawk'], '7366')
        self.assertEqual(result['ctrs'][0]['squawk_eaip'], '7366/7367')

    def test_two_codes_printed_separately_keep_both_in_squawk_eaip(self):
        page = _fmc_page(
            'Frequency Monitoring Code',
            ['Pilots may select code 5060 with mode Charlie.',
             'Solo students may select code 5067 with mode Charlie.',
             'Selection of 5060/5067 does not imply a service.'])
        result = self._export(page, [_ctr_row('TEST CTR')])
        self.assertEqual(result['ctrs'][0]['squawk'], '5060')
        self.assertEqual(result['ctrs'][0]['squawk_eaip'], '5060/5067')

    def test_code_limited_to_a_cta_leaves_the_ctr_blank(self):
        page = _fmc_page(
            'Frequency Monitoring Code (FMC)',
            ['Select SSR code 4572 outside Class A to D airspace.',
             'Displaying 4572 is only for Class E airspace applicable '
             'to Farnborough CTA 8 and 9.'])
        result = self._export(page, [_ctr_row('FARNBOROUGH CTR 1')])
        self.assertEqual(result['ctrs'][0]['squawk'], '')

    def test_no_recognised_code_leaves_the_ctr_blank(self):
        page = _fmc_page(
            'Frequency Monitoring Code (FMC)',
            ['Listen on the approach frequency and remain clear.'])
        result = self._export(page, [_ctr_row('TEST CTR')])
        self.assertEqual(result['ctrs'][0]['squawk'], '')

    def test_more_than_two_codes_is_ambiguous_and_left_blank(self):
        page = _fmc_page(
            'Frequency Monitoring Code (FMC)',
            ['Select code 1234.', 'Select code 5678.', 'Select code 9012.'])
        result = self._export(page, [_ctr_row('TEST CTR')])
        self.assertEqual(result['ctrs'][0]['squawk'], '')

    def test_deleted_amendment_code_is_not_used(self):
        page = _fmc_page(
            'Frequency Monitoring Code (FMC)',
            ['Select <span class="AmdtDeletedAIRAC">code 1111</span>'
             '<span class="AmdtInsertedAIRAC">code 4572</span>.'])
        result = self._export(page, [_ctr_row('TEST CTR')])
        self.assertEqual(result['ctrs'][0]['squawk'], '4572')


class TestAD2CtrFrequency(unittest.TestCase):

    def _export(self, page, rows, frequencies=None, icao='EGZZ'):
        with mock.patch('eaip.get_airfield_from_raw_html',
                        return_value=_fake_airfield(
                            icao, rows, frequencies)):
            return export_ad2_airspaces({f'EG-AD-2.{icao}.html': page})

    def test_fmc_listening_frequency_is_the_chart_default(self):
        page = _fmc_page(
            'Frequency Monitoring Code (FMC)',
            ['Pilots outside the area and maintaining a listening watch only '
             'on Test Radar frequency, 118.580 MHz, are encouraged to select '
             'SSR code 4572.'])
        result = self._export(page, [_ctr_row('TEST CTR')],
                              frequencies=[118.58])
        entry = result['ctrs'][0]
        self.assertEqual(entry['frequency'], 118.58)
        self.assertEqual(entry['frequency_eaip'], 118.58)
        self.assertIs(entry['frequency_on_chart'], True)
        self.assertIs(entry['frequency_verified'], False)

    def test_channel_wording_without_mhz_is_read(self):
        page = _fmc_page(
            'Frequency Monitoring Code (FMC)',
            ['Maintaining a listening watch only on Test Approach channel, '
             '133.130, and select code 7045.'])
        result = self._export(page, [_ctr_row('TEST CTR')])
        self.assertEqual(result['ctrs'][0]['frequency'], 133.13)
        self.assertEqual(result['ctrs'][0]['frequency_eaip'], 133.13)

    def test_section_limited_to_a_cta_leaves_frequency_blank(self):
        page = _fmc_page(
            'Frequency Monitoring Code (FMC)',
            ['Pilots maintaining a listening watch only on Test Radar '
             'frequency, 118.580 MHz, select code 4572. Displaying 4572 is '
             'only for Class E airspace applicable to Test CTA 8 and 9.'])
        result = self._export(page, [_ctr_row('FARNBOROUGH CTR 1')])
        entry = result['ctrs'][0]
        self.assertEqual(entry['frequency'], '')
        self.assertEqual(entry['frequency_eaip'], '')
        self.assertIs(entry['frequency_on_chart'], False)

    def test_no_listening_frequency_leaves_frequency_blank(self):
        page = _fmc_page(
            'Frequency Monitoring Code (FMC)',
            ['Pilots maintaining a listening watch and select code 4572.'])
        result = self._export(page, [_ctr_row('TEST CTR')])
        entry = result['ctrs'][0]
        self.assertEqual(entry['frequency'], '')
        self.assertEqual(entry['frequency_eaip'], '')
        self.assertIs(entry['frequency_on_chart'], False)

    def test_several_listening_frequencies_are_ambiguous_and_blank(self):
        page = _fmc_page(
            'Frequency Monitoring Code (FMC)',
            ['Maintaining a listening watch on Test Radar frequency, '
             '118.580 MHz. Later maintaining a listening watch on Test '
             'Approach frequency, 119.105 MHz.'])
        result = self._export(page, [_ctr_row('TEST CTR')])
        entry = result['ctrs'][0]
        self.assertEqual(entry['frequency'], '')
        self.assertIs(entry['frequency_on_chart'], False)

    def test_london_city_override_prints_both_frequencies_and_no_squawk(self):
        page = _fmc_page(
            'Frequency Monitoring Code (FMC)',
            ['Maintaining a listening watch only on Thames Director '
             'frequency, 132.700 MHz, select SSR code 0012.'])
        result = self._export(
            page, [_ctr_row('LONDON/CITY CTR')],
            frequencies=[125.625, 133.455, 132.7], icao='EGLC')
        entry = result['ctrs'][0]
        self.assertEqual(entry['frequency'], '125.625/133.455')
        self.assertEqual(entry['frequency_eaip'], 132.7)
        self.assertIs(entry['frequency_on_chart'], True)
        self.assertIs(entry['frequency_verified'], True)
        self.assertEqual(entry['squawk'], '')
        self.assertEqual(entry['squawk_eaip'], '0012')

    def test_override_frequency_missing_from_ad218_is_left_blank(self):
        page = _fmc_page(
            'Frequency Monitoring Code (FMC)',
            ['Maintaining a listening watch only on Thames Director '
             'frequency, 132.700 MHz, select SSR code 0012.'])
        result = self._export(
            page, [_ctr_row('LONDON/CITY CTR')],
            frequencies=[132.7], icao='EGLC')
        entry = result['ctrs'][0]
        self.assertEqual(entry['frequency'], '')
        self.assertIs(entry['frequency_on_chart'], False)
        self.assertEqual(result['reports'], [{
            'name': 'LONDON/CITY CTR',
            'frequency': '125.625/133.455',
            'reason': 'override frequency not in AD 2.18',
        }])

    def test_london_ctr_override_blanks_frequency_and_squawk(self):
        page = _fmc_page(
            'Frequency Monitoring Code (FMC)',
            ['Maintaining a listening watch only on Thames Director '
             'frequency, 132.700 MHz, select SSR code 0012.'])
        result = self._export(
            page, [_ctr_row('LONDON CTR')],
            frequencies=[119.73, 125.625], icao='EGLL')
        entry = result['ctrs'][0]
        self.assertEqual(entry['frequency'], '')
        self.assertEqual(entry['frequency_eaip'], 132.7)
        self.assertIs(entry['frequency_on_chart'], False)
        self.assertIs(entry['frequency_verified'], False)
        self.assertEqual(entry['squawk'], '')
        self.assertEqual(entry['squawk_eaip'], '0012')

    def test_farnborough_overrides_blank_both_fields(self):
        page = _fmc_page(
            'Frequency Monitoring Code (FMC)',
            ['Maintaining a listening watch only on Farnborough LARS West '
             'frequency, 125.250 MHz, select SSR code 4572. Displaying 4572 '
             'is only for Class E airspace applicable to Farnborough CTA '
             '8 and 9.'])
        result = self._export(
            page, [_ctr_row('FARNBOROUGH CTR 1')],
            frequencies=[125.25], icao='EGLF')
        entry = result['ctrs'][0]
        self.assertEqual(entry['frequency'], '')
        self.assertEqual(entry['frequency_eaip'], '')
        self.assertIs(entry['frequency_on_chart'], False)
        self.assertIs(entry['frequency_verified'], True)
        self.assertEqual(entry['squawk'], '')
        self.assertEqual(entry['squawk_eaip'], '')

    def test_channel_islands_override_uses_any_member_pages_ad218(self):
        pages = {
            'EG-AD-2.EGJA.html': '<html><body>no fmc</body></html>',
            'EG-AD-2.EGJB.html': '<html><body>no fmc</body></html>',
        }
        rows = [_ctr_row('CHANNEL ISLANDS CTR NORTH')]
        with mock.patch('eaip.get_airfield_from_raw_html',
                        side_effect=[
                            _fake_airfield('EGJA', rows, [128.655]),
                            _fake_airfield('EGJB', rows, [125.205]),
                        ]):
            result = export_ad2_airspaces(pages)
        entry = result['ctrs'][0]
        self.assertEqual(entry['name'], 'CHANNEL ISLANDS CTR NORTH')
        self.assertEqual(entry['source'], 'EGJA AD 2.17')
        self.assertEqual(entry['frequency'], 125.205)
        self.assertEqual(entry['frequency_eaip'], '')
        self.assertIs(entry['frequency_on_chart'], True)
        self.assertIs(entry['frequency_verified'], False)
        self.assertEqual(entry['squawk'], '')
        self.assertEqual(entry['squawk_eaip'], '')


class TestExportAD2Strictness(unittest.TestCase):

    def test_unparseable_page_is_reported_by_name(self):
        result = export_ad2_airspaces(
            {'EG-AD-2.EGZZ.html': '<html></html>'})
        self.assertEqual(result['ctrs'], [])
        self.assertEqual(result['atzs'], [])
        self.assertEqual(len(result['skipped']), 1)
        self.assertEqual(result['skipped'][0]['name'], 'EG-AD-2.EGZZ.html')
        self.assertIn('failed to parse',
                      result['skipped'][0]['reason'].lower())
        self.assertEqual(len(result['failures']), 1)
        self.assertEqual(result['failures'][0]['icao'], 'EGZZ')
        self.assertIn('failed to parse',
                      result['failures'][0]['reason'].lower())

    def test_duplicate_name_keeps_enr_record(self):
        enr = {
            'ctrs': [{'name': 'BRIZE NORTON CTR', 'source': 'ENR-2.1'}],
            'ctas': [], 'tma': [], 'skipped': [],
        }
        ad2 = {
            'ctrs': [{'name': ' brize   norton ctr ',
                      'source': 'EGZZ AD 2.17'}],
            'atzs': [], 'skipped': [],
        }
        merged = merge_ad2_airspaces(enr, ad2)
        self.assertEqual(len(merged['ctrs']), 1)
        self.assertIs(merged['ctrs'][0], enr['ctrs'][0])
        duplicates = [entry for entry in merged['skipped']
                      if 'duplicate' in entry['reason'].lower()]
        self.assertEqual(len(duplicates), 1)
        self.assertEqual(duplicates[0]['name'], ' brize   norton ctr ')
        self.assertEqual(duplicates[0]['icao'], 'EGZZ')

    def test_more_than_one_ctr_class_stops(self):
        with self.assertRaisesRegex(ValueError, 'class'):
            _single_class('D\nG', 'TEST CTR')

    def test_only_ctr_and_atz_are_routed(self):
        self.assertEqual(_ad2_target('LONDON GATWICK CTR'), 'ctrs')
        self.assertEqual(_ad2_target('REDHILL ATZ'), 'atzs')
        self.assertIsNone(_ad2_target('BRIZE NORTON CTA'))

    def test_numbered_and_compass_ctr_are_routed(self):
        for name in ('EAST MIDLANDS CTR 1', 'FARNBOROUGH CTR 2',
                     'SOUTHEND CTR 3', 'CHANNEL ISLANDS CTR NORTH',
                     'CHANNEL ISLANDS CTR SOUTH'):
            self.assertEqual(_ad2_target(name), 'ctrs', name)

    def test_tmz_rmz_and_flying_zone_stay_skipped(self):
        for name in ('LONDON CTR TMZ', 'LONDON STANSTED TMZ 1',
                     'HAWARDEN RMZ 1', 'ST ATHAN LOCAL FLYING ZONE'):
            self.assertIsNone(_ad2_target(name), name)

    def test_other_row_is_skipped_with_icao(self):
        class FakeAirfield:
            icao = 'EGZZ'
            data = {'2.17': {'data': [
                [], [],
                ['TEST CTA', 'Upper limit: 2000 FT ALT\n'
                 'Lower limit: SFC', 'D', '-', '6000 FT', '-', '-'],
            ]}}

        with mock.patch('eaip.get_airfield_from_raw_html',
                        return_value=FakeAirfield()):
            result = export_ad2_airspaces({'fake.html': 'ignored'})
        self.assertEqual(result['ctrs'], [])
        self.assertEqual(result['atzs'], [])
        self.assertEqual(result['skipped'], [{
            'name': 'TEST CTA',
            'reason': 'not a CTR or ATZ',
            'icao': 'EGZZ',
        }])

    def test_malformed_row_is_reported_by_page_and_row(self):
        class FakeAirfield:
            icao = 'EGZZ'
            data = {'2.17': {'data': [[], [], ['too short']]}}

        with mock.patch('eaip.get_airfield_from_raw_html',
                        return_value=FakeAirfield()):
            result = export_ad2_airspaces({'fake.html': 'ignored'})
        self.assertEqual(len(result['skipped']), 1)
        self.assertEqual(result['skipped'][0]['name'], 'fake.html row 3')
        self.assertEqual(result['skipped'][0]['icao'], 'EGZZ')
        self.assertIn('expected 7 cells',
                      result['skipped'][0]['reason'])
        self.assertEqual(result['failures'], result['skipped'])

    def test_bad_rows_do_not_lose_other_rows_on_the_page(self):
        circle = 'A circle, 2 NM radius, centred at 510000N 0000000W'

        class FakeAirfield:
            icao = 'EGZZ'
            data = {'2.17': {'data': [
                [], [],
                ['GOOD ATZ\n' + circle,
                 'Upper limit: 2000 FT ALT\nLower limit: SFC',
                 'D', '-', '-', '-', '-'],
                ['BAD CTR\n' + circle,
                 'Upper limit: 3000 FT ALT\nLower limit: SFC',
                 'D\nG', '-', '-', '-', '-'],
                ['BAD ATZ\nnonsense boundary',
                 'Upper limit: 2000 FT ALT\nLower limit: SFC',
                 'D', '-', '-', '-', '-'],
            ]}}

        with mock.patch('eaip.get_airfield_from_raw_html',
                        return_value=FakeAirfield()):
            result = export_ad2_airspaces({'fake.html': 'ignored'})

        self.assertEqual([entry['name'] for entry in result['atzs']],
                         ['GOOD ATZ'])
        self.assertEqual(result['ctrs'], [])
        failed = {entry['name']: entry for entry in result['failures']}
        self.assertEqual(set(failed), {'BAD CTR', 'BAD ATZ'})
        self.assertIn('class', failed['BAD CTR']['reason'])
        self.assertIn('boundary failed to parse',
                      failed['BAD ATZ']['reason'])
        self.assertTrue(all(entry['icao'] == 'EGZZ'
                            for entry in result['failures']))

    def test_numbered_ctr_export_keeps_printed_name(self):
        with mock.patch('eaip.get_airfield_from_raw_html',
                        return_value=_fake_airfield(
                            'EGNX', [_ctr_row('EAST MIDLANDS CTR 1')])):
            result = export_ad2_airspaces({'EG-AD-2.EGNX.html': 'ignored'})

        self.assertEqual([entry['name'] for entry in result['ctrs']],
                         ['EAST MIDLANDS CTR 1'])
        entry = result['ctrs'][0]
        self.assertEqual(entry['source'], 'EGNX AD 2.17')
        self.assertEqual(entry['upper_limit'], '2000 FT ALT')
        self.assertEqual(entry['lower_limit'], 'SFC')
        self.assertEqual(entry['_class'], 'D')
        self.assertEqual(entry['frequency'], '')
        self.assertEqual(entry['squawk'], '')
        self.assertEqual(entry['boundary'][0], entry['boundary'][-1])

    def test_compass_ctr_export_keeps_printed_name(self):
        with mock.patch('eaip.get_airfield_from_raw_html',
                        return_value=_fake_airfield(
                            'EGJB',
                            [_ctr_row('CHANNEL ISLANDS CTR NORTH')])):
            result = export_ad2_airspaces({'EG-AD-2.EGJB.html': 'ignored'})

        self.assertEqual([entry['name'] for entry in result['ctrs']],
                         ['CHANNEL ISLANDS CTR NORTH'])

    def test_tmz_is_not_exported_as_ctr(self):
        with mock.patch('eaip.get_airfield_from_raw_html',
                        return_value=_fake_airfield(
                            'EGLL', [_ctr_row('LONDON CTR TMZ')])):
            result = export_ad2_airspaces({'EG-AD-2.EGLL.html': 'ignored'})

        self.assertEqual(result['ctrs'], [])
        self.assertEqual(result['skipped'], [{
            'name': 'LONDON CTR TMZ',
            'reason': 'not a CTR or ATZ',
            'icao': 'EGLL',
        }])

    def test_identical_repeated_rows_are_exported_once(self):
        pages = {'EG-AD-2.EGJA.html': 'first', 'EG-AD-2.EGJB.html': 'second'}
        rows = [_ctr_row('CHANNEL ISLANDS CTR NORTH')]
        with mock.patch('eaip.get_airfield_from_raw_html',
                        side_effect=[_fake_airfield('EGJA', rows),
                                     _fake_airfield('EGJB', rows)]):
            result = export_ad2_airspaces(pages)

        self.assertEqual([entry['name'] for entry in result['ctrs']],
                         ['CHANNEL ISLANDS CTR NORTH'])
        self.assertEqual(result['ctrs'][0]['source'], 'EGJA AD 2.17')
        self.assertEqual(result['failures'], [])

    def test_identical_repeated_atz_rows_are_exported_once(self):
        pages = {'EG-AD-2.EGJA.html': 'first', 'EG-AD-2.EGJB.html': 'second'}
        rows = [_atz_row('CHANNEL ISLANDS ATZ')]
        with mock.patch('eaip.get_airfield_from_raw_html',
                        side_effect=[_fake_airfield('EGJA', rows),
                                     _fake_airfield('EGJB', rows)]):
            result = export_ad2_airspaces(pages)

        self.assertEqual([entry['name'] for entry in result['atzs']],
                         ['CHANNEL ISLANDS ATZ'])

    def test_repeated_rows_that_differ_stop_with_the_differences(self):
        pages = {'EG-AD-2.EGJA.html': 'first', 'EG-AD-2.EGJB.html': 'second'}
        with mock.patch('eaip.get_airfield_from_raw_html',
                        side_effect=[
                            _fake_airfield('EGJA', [
                                _ctr_row('CHANNEL ISLANDS CTR NORTH',
                                         upper='2000 FT ALT')]),
                            _fake_airfield('EGJB', [
                                _ctr_row('CHANNEL ISLANDS CTR NORTH',
                                         upper='3000 FT ALT')]),
                        ]):
            with self.assertRaisesRegex(
                    ValueError,
                    "CHANNEL ISLANDS CTR NORTH.*upper_limit.*"
                    "2000 FT ALT.*3000 FT ALT") as raised:
                export_ad2_airspaces(pages)
        self.assertIn('EGJA AD 2.17', str(raised.exception))
        self.assertIn('EGJB AD 2.17', str(raised.exception))

    def test_repeated_rows_with_different_boundaries_stop(self):
        pages = {'EG-AD-2.EGJA.html': 'first', 'EG-AD-2.EGJB.html': 'second'}
        with mock.patch('eaip.get_airfield_from_raw_html',
                        side_effect=[
                            _fake_airfield('EGJA', [
                                _ctr_row('CHANNEL ISLANDS CTR SOUTH')]),
                            _fake_airfield('EGJB', [
                                _ctr_row('CHANNEL ISLANDS CTR SOUTH',
                                         centre='530000N 0020000W')]),
                        ]):
            with self.assertRaisesRegex(ValueError, 'boundary differs'):
                export_ad2_airspaces(pages)


if __name__ == '__main__':
    unittest.main()

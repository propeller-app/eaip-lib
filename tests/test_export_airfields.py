import contextlib
import io
import json
import pathlib
import tempfile
import unittest

from eaip.export import export_airfields, write_airfields_file
from scripts.export_all import main


FIXTURES = pathlib.Path(__file__).parent / 'fixtures'
SOURCE = 'UK eAIP AIRAC 2026-11-26'


def _table(rows):
    body = ''.join(
        '<tr>' + ''.join(f'<td>{cell}</td>' for cell in row) + '</tr>'
        for row in rows)
    return f'<table>{body}</table>'


def _page(name, rows_2_12=None, rows_2_18=None, extra_2_2=None,
          rows_2_24=None):
    """A minimal AD 2 page for fields the fixtures do not contain."""
    rows_2_2 = [
        ['1', 'ARP coordinates and site at AD',
         'Lat: 510000N Long: 0010000W Mid point of Runway.'],
        ['3', 'Elevation / Reference temperature / Mean Low Temperature',
         '100 FT / 20 °C / -'],
    ] + (extra_2_2 or [])
    charts = ''
    if rows_2_24 is not None:
        charts = (
            '<div id="EGZZ-AD-2.24"><h4 class="Title">'
            'EGZZ AD 2.24 CHARTS RELATED TO AN AERODROME</h4>'
            f'{_table(rows_2_24)}</div>')
    return (
        '<html><body><div id="AD-2.EGZZ">'
        '<div id="EGZZ-AD-2.1"><h4 class="Title">'
        'EGZZ AD 2.1 AERODROME LOCATION INDICATOR AND NAME</h4>'
        f'<p>EGZZ — {name}</p></div>'
        '<div id="EGZZ-AD-2.2"><h4 class="Title">'
        'EGZZ AD 2.2 AERODROME GEOGRAPHICAL AND ADMINISTRATIVE DATA'
        f'</h4>{_table([[], []] + rows_2_2)}</div>'
        '<div id="EGZZ-AD-2.12"><h4 class="Title">'
        'EGZZ AD 2.12 RUNWAY PHYSICAL CHARACTERISTICS</h4>'
        f'{_table([[], []] + (rows_2_12 or []))}</div>'
        '<div id="EGZZ-AD-2.18"><h4 class="Title">'
        'EGZZ AD 2.18 AIR TRAFFIC SERVICES COMMUNICATION FACILITIES'
        '</h4>'
        + (_table([[], []] + rows_2_18) if rows_2_18 is not None else '')
        + '</div>'
        + charts
        + '</div></body></html>'
    )


class TestExportAirfields(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.pages = {
            path.name: path.read_text(encoding='utf-8')
            for path in sorted(FIXTURES.glob('EG-AD-2.*.html'))
            if path.name in ('EG-AD-2.EGKK.html', 'EG-AD-2.EGKR.html')
        }
        cls.records = export_airfields(cls.pages)
        cls.by_id = {record['id']: record for record in cls.records}

    def test_one_record_per_page_sorted_by_id(self):
        self.assertEqual([record['id'] for record in self.records],
                         ['EGKK', 'EGKR'])
        self.assertEqual(len(self.records), len(self.pages))

    def test_gatwick_fields(self):
        record = self.by_id['EGKK']
        self.assertEqual(record['name'], 'London Gatwick')
        self.assertAlmostEqual(record['location']['lat'], 51.14805555555556)
        self.assertAlmostEqual(record['location']['lng'], -0.19027777777777777)
        self.assertEqual(record['elevation_ft'], 203)
        self.assertEqual(record['elevation'], 203)
        self.assertEqual(record['frequency'], '118.950')
        self.assertEqual(record['frequencies'][0],
                         {'service': 'APP', 'frequency': '118.950'})
        self.assertEqual(record['runways'][0], {
            'designator': '08L',
            'length_m': 2561,
            'width_m': 45,
            'surface': 'Asphalt, Grooved',
        })
        self.assertEqual(len(record['runways']), 4)
        self.assertEqual(record['source'], SOURCE)
        self.assertNotIn('aerodrome_type', record)

    def test_redhill_fields(self):
        record = self.by_id['EGKR']
        self.assertEqual(record['name'], 'Redhill')
        self.assertAlmostEqual(record['location']['lat'], 51.21361111111111)
        self.assertAlmostEqual(record['location']['lng'], -0.1386111111111111)
        self.assertEqual(record['elevation_ft'], 222)
        self.assertEqual(record['frequency'], '119.605')
        self.assertEqual(record['frequencies'][0],
                         {'service': 'TWR', 'frequency': '119.605'})
        self.assertEqual(record['runways'][0], {
            'designator': '07L',
            'length_m': 683,
            'width_m': 23,
            'surface': 'Grass',
        })
        self.assertEqual(len(record['runways']), 6)

    def test_missing_values_are_null_and_optional_type_is_kept(self):
        page = _page(
            'TEST HELIPORT',
            rows_2_12=[
                ['H1', '-', '-', 'RWY surface: -\nNIL', '-', '-', '-'],
            ],
            rows_2_18=[],
            extra_2_2=[['9', 'Aerodrome type', 'Heliport']],
        )
        record = export_airfields({'EG-AD-2.EGZZ.html': page})[0]
        self.assertEqual(record['id'], 'EGZZ')
        self.assertEqual(record['name'], 'Test Heliport')
        self.assertEqual(record['elevation_ft'], 100)
        self.assertEqual(record['aerodrome_type'], 'Heliport')
        self.assertEqual(record['frequencies'], [])
        self.assertEqual(record['frequency'], '')
        self.assertEqual(record['runways'][0], {
            'designator': 'H1',
            'length_m': None,
            'width_m': None,
            'surface': None,
        })

    def test_mixed_case_name_is_not_changed(self):
        page = _page('Test Airfield')
        record = export_airfields({'EG-AD-2.EGZZ.html': page})[0]
        self.assertEqual(record['name'], 'Test Airfield')

    def test_services_keep_rows_order_and_inherit_blank_designation(self):
        page = _page(
            'Test Airfield',
            rows_2_18=[
                ['APP', 'TEST APPROACH', '123.450\nDOC 25 NM/4000 FT.',
                 '-', '-', 'See AD 2.22 Section 3',
                 'VDF 510000.00N 0010000.00W On AD.'],
                ['', 'TEST TOWER', '123.450', '-', '-', 'As directed', '-'],
                ['OTHER', 'TEST RADIO', '-', '-', '-', 'O/R',
                 'Radio only'],
            ],
        )
        record = export_airfields({'EG-AD-2.EGZZ.html': page})[0]
        self.assertEqual(record['services'], [
            {
                'designation': 'APP',
                'callsign': 'TEST APPROACH',
                'frequency': '123.450 DOC 25 NM/4000 FT.',
                'frequency_mhz': 123.45,
                'remarks': 'VDF 510000.00N 0010000.00W On AD.',
                'hours': 'See AD 2.22 Section 3',
            },
            {
                'designation': 'APP',
                'callsign': 'TEST TOWER',
                'frequency': '123.450',
                'frequency_mhz': 123.45,
                'remarks': '-',
                'hours': 'As directed',
            },
            {
                'designation': 'OTHER',
                'callsign': 'TEST RADIO',
                'frequency': '-',
                'frequency_mhz': None,
                'remarks': 'Radio only',
                'hours': 'O/R',
            },
        ])

    def test_vdf_is_true_only_when_a_remark_states_it(self):
        with_vdf = _page(
            'Test Airfield',
            rows_2_18=[
                ['APP', 'TEST APPROACH', '123.450', '-', '-', 'H24',
                 'VDF510000N 0010000W On AD.'],
            ],
        )
        without_vdf = _page(
            'Test Airfield',
            rows_2_18=[
                ['APP', 'TEST APPROACH', '123.450', '-', '-', 'H24', '-'],
            ],
        )
        self.assertTrue(export_airfields(
            {'EG-AD-2.EGZZ.html': with_vdf})[0]['vdf'])
        self.assertFalse(export_airfields(
            {'EG-AD-2.EGZZ.html': without_vdf})[0]['vdf'])

    def test_instrument_approach_charts_are_section_8_chart_titles(self):
        page = _page(
            'Test Airfield',
            rows_2_24=[
                ['AERODROME CHART - ICAO'], ['AD 2.EGZZ-2-1'],
                ['INSTRUMENT APPROACH CHART ILS/DME RWY 09 - ICAO'],
                ['AD 2.EGZZ-8-1'],
                ['INSTRUMENT APPROACH PROCEDURE CODING TABLES - RNP RWY 09'],
                ['AD 2.EGZZ-8-2'],
                ['INSTRUMENT APPROACH CHART RNP RWY 27 - ICAO'],
                ['AD 2.EGZZ-8-3'],
            ],
        )
        record = export_airfields({'EG-AD-2.EGZZ.html': page})[0]
        self.assertEqual(record['instrument_approach_charts'], [
            'INSTRUMENT APPROACH CHART ILS/DME RWY 09 - ICAO',
            'INSTRUMENT APPROACH CHART RNP RWY 27 - ICAO',
        ])

    def test_instrument_approach_charts_empty_when_read_and_none_present(self):
        page = _page(
            'Test Airfield',
            rows_2_24=[['AERODROME CHART - ICAO'], ['AD 2.EGZZ-2-1']],
        )
        record = export_airfields({'EG-AD-2.EGZZ.html': page})[0]
        self.assertEqual(record['instrument_approach_charts'], [])

    def test_instrument_approach_charts_null_when_section_cannot_be_read(self):
        no_section = _page('Test Airfield')
        unreadable = _page(
            'Test Airfield',
            rows_2_24=[['AERODROME CHART - ICAO']],
        )
        for page in (no_section, unreadable):
            record = export_airfields({'EG-AD-2.EGZZ.html': page})[0]
            self.assertIsNone(record['instrument_approach_charts'])

    def test_name_source_keeps_the_printed_case(self):
        page = _page('LONDON GATWICK')
        record = export_airfields({'EG-AD-2.EGZZ.html': page})[0]
        self.assertEqual(record['name'], 'London Gatwick')
        self.assertEqual(record['name_source'], 'LONDON GATWICK')

    def test_write_airfields_file_sorts_and_writes_json(self):
        pages = dict(reversed(list(self.pages.items())))
        with tempfile.TemporaryDirectory() as directory:
            result = write_airfields_file(pages, directory)
            path = pathlib.Path(directory) / 'airfields.json'
            self.assertEqual(json.loads(path.read_text(encoding='utf-8')),
                             result)
            self.assertEqual([record['id'] for record in result],
                             ['EGKK', 'EGKR'])
            self.assertEqual(
                [record['id'] for record in
                 json.loads(path.read_text(encoding='utf-8'))],
                ['EGKK', 'EGKR'])

    def test_export_all_writes_airfields_json(self):
        with tempfile.TemporaryDirectory() as directory:
            with contextlib.redirect_stdout(io.StringIO()):
                result = main(out_dir=directory, fixtures_dir=FIXTURES)
            path = pathlib.Path(directory) / 'airfields.json'
            records = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(records, result['airfields'])
            self.assertEqual([record['id'] for record in records],
                             ['EGKK', 'EGKR'])


if __name__ == '__main__':
    unittest.main()

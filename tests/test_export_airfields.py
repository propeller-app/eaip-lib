import contextlib
import io
import json
import os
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
          rows_2_24=None, rows_2_15=None):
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
    lighting = ''
    if rows_2_15 is not None:
        lighting = (
            '<div id="EGZZ-AD-2.15"><h4 class="Title">'
            'EGZZ AD 2.15 OTHER LIGHTING, SECONDARY POWER SUPPLY</h4>'
            f'{_table([[], []] + rows_2_15)}</div>')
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
        + lighting +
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
            'true_bearing_deg': 77.63,
            'threshold': {
                'lat': 51.14751111111111,
                'lng': -0.2081027777777778,
            },
        })
        self.assertEqual(len(record['runways']), 4)
        self.assertEqual(
            [runway['true_bearing_deg'] for runway in record['runways']],
            [77.63, 257.65, 77.63, 257.65])
        self.assertEqual(
            [runway['designator'] for runway in record['runways']],
            ['08L', '26R', '08R', '26L'])
        self.assertEqual(record['source'], SOURCE)
        self.assertNotIn('aerodrome_type', record)

    def test_gatwick_light_beacon_is_null_when_the_cell_is_a_dash(self):
        self.assertIsNone(self.by_id['EGKK']['light_beacon'])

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
            'true_bearing_deg': 74.43,
            'threshold': {
                'lat': 51.21356388888889,
                'lng': -0.14324722222222222,
            },
        })
        self.assertEqual(len(record['runways']), 6)

    def test_redhill_light_beacon_accepts_whole_second_coordinates(self):
        self.assertEqual(self.by_id['EGKR']['light_beacon'], {
            'type': 'ABN',
            'location': {
                'lat': 51.216944444444444,
                'lng': -0.1436111111111111,
            },
            'characteristics': 'Flashing White/Green',
            'hours': 'HN',
        })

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
            'true_bearing_deg': None,
            'threshold': None,
        })
        self.assertIsNone(record['light_beacon'])

    def test_light_beacon_decimal_seconds_characteristics_and_no_hours(self):
        page = _page(
            'Test Airfield',
            rows_2_15=[[
                '1', 'ABN/IBN location, characteristics and hours of '
                'operation',
                'ABN: 521436.97N 0025251.70W\nFlashing White.',
            ]],
        )
        record = export_airfields({'EG-AD-2.EGZZ.html': page})[0]
        self.assertEqual(record['light_beacon'], {
            'type': 'ABN',
            'location': {
                'lat': 52.24360277777778,
                'lng': -2.8810277777777777,
            },
            'characteristics': 'Flashing White',
            'hours': None,
        })

    def test_light_beacon_ibn_keeps_the_quoted_ident(self):
        page = _page(
            'Test Airfield',
            rows_2_15=[[
                '1', 'ABN/IBN location, characteristics and hours of '
                'operation',
                "IBN: 523055.92N 0021548.99W\nFlashing Green 'WBA'",
            ]],
        )
        record = export_airfields({'EG-AD-2.EGZZ.html': page})[0]
        self.assertEqual(record['light_beacon'], {
            'type': 'IBN',
            'location': {
                'lat': 52.51553333333333,
                'lng': -2.2636083333333334,
            },
            'characteristics': "Flashing Green 'WBA'",
            'hours': None,
        })

    def test_light_beacon_without_a_coordinate_keeps_the_text(self):
        page = _page(
            'Test Airfield',
            rows_2_15=[[
                '1', 'ABN/IBN location, characteristics and hours of '
                'operation',
                "IBN:\nFlashing Green 'NT'",
            ]],
        )
        record = export_airfields({'EG-AD-2.EGZZ.html': page})[0]
        self.assertEqual(record['light_beacon'], {
            'type': 'IBN',
            'location': None,
            'characteristics': "Flashing Green 'NT'",
            'hours': None,
        })

    def test_light_beacon_h24_line_is_hours_not_characteristics(self):
        page = _page(
            'Test Airfield',
            rows_2_15=[[
                '1', 'ABN/IBN location, characteristics and hours of '
                'operation',
                "IBN: 534421.90N 0025250.18W\nFlashing Green 'WQ'\nH24",
            ]],
        )
        record = export_airfields({'EG-AD-2.EGZZ.html': page})[0]
        self.assertEqual(record['light_beacon']['characteristics'],
                         "Flashing Green 'WQ'")
        self.assertEqual(record['light_beacon']['hours'], 'H24')

    def test_light_beacon_is_null_when_the_section_is_absent(self):
        page = _page('Test Airfield')
        record = export_airfields({'EG-AD-2.EGZZ.html': page})[0]
        self.assertIsNone(record['light_beacon'])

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

    def test_export_all_airfields_source_uses_page_date(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            root = pathlib.Path(directory) / 'cache'
            pages = root / '2026-12-24'
            pages.mkdir(parents=True)
            for name in ('EG-ENR-2.1.html', 'EG-ENR-4.1.html',
                         'EG-ENR-5.1.html', 'EG-AD-2.EGKR.html'):
                os.symlink(FIXTURES / name, pages / name)
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                result = main(out_dir=out, fixtures_dir=FIXTURES,
                              date='2026-12-24', cache_root=root)
            self.assertEqual(result['airfields'][0]['source'],
                             'UK eAIP AIRAC 2026-12-24')
            records = json.loads(
                (pathlib.Path(out) / 'airfields.json').read_text(
                    encoding='utf-8'))
            self.assertEqual(records[0]['source'],
                             'UK eAIP AIRAC 2026-12-24')


if __name__ == '__main__':
    unittest.main()

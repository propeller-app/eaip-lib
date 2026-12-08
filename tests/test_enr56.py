import contextlib
import io
import json
import os
import pathlib
import tempfile
import unittest

from eaip.airspace.boundary import BoundaryError
from eaip.enr56 import (parse_enr56, parse_enr56_geometry)
from eaip.export import (BIRD_AREAS_FAILURES_FILE, BIRD_AREAS_FILE,
                         export_bird_areas, write_bird_areas_file)
from scripts.export_all import export_all


FIXTURES = pathlib.Path(__file__).parent / 'fixtures'
ENR_FILES = ('EG-ENR-2.1.html', 'EG-ENR-4.1.html', 'EG-ENR-5.1.html')

# Invented data only: two parsable rows and one row whose geometry cannot be
# recognised. The second table is the pigeon-release airport list and must be
# ignored by the parser.
ENR56_HTML = (
    '<html><body><div id="ENR-5.6"><table>'
    '<tr><th>Identification and Name<br/>Lateral Limits</th>'
    '<th>Upper Limit (FT)<br/>Lower Limit (FT)</th><th>Remarks</th></tr>'
    '<tr><th>1</th><th>2</th><th>3</th></tr>'
    '<tr row_id=""><td><p><strong>Test Circle</strong><br/>'
    'A circle 1.5 NM radius centred on 510000N 0010000W.</p></td>'
    '<td><p>2000 FT ALT<br/>SFC</p></td>'
    '<td><p>Pilots are requested to avoid the area throughout the year.</p>'
    '</td></tr>'
    '<tr row_id=""><td><p><strong>Test Flats</strong>'
    'Area bounded by straight lines joining successively the following points:'
    '510000N 0010000W - 511000N 0010000W - 511000N 0020000W - '
    '510000N 0010000W.</p></td>'
    '<td><p>1500 FT ALTSFC</p></td>'
    '<td><p>Printed remarks are kept.</p></td></tr>'
    '<tr row_id=""><td><p><strong>Broken Row</strong><br/>'
    'No recognisable geometry.</p></td>'
    '<td><p>500 FT ALT SFC</p></td><td><p>-</p></td></tr>'
    '</table>'
    '<table><tr><td>Aberdeen Dyce</td><td>Humberside</td>'
    '<td>Manchester</td></tr></table>'
    '</div></body></html>'
)


def link_enr(directory):
    """Put the required ENR fixtures in ``directory`` without copying them."""
    for name in ENR_FILES:
        os.symlink(FIXTURES / name, pathlib.Path(directory) / name)


class TestParseEnr56(unittest.TestCase):

    def test_records_limits_and_failures(self):
        records, failures = parse_enr56(ENR56_HTML)
        self.assertEqual([record['name'] for record in records],
                         ['Test Circle', 'Test Flats'])
        self.assertEqual([failure['name'] for failure in failures],
                         ['Broken Row'])

        circle = records[0]
        self.assertEqual(circle['boundary_text'],
                         'A circle 1.5 NM radius centred on '
                         '510000N 0010000W.')
        self.assertEqual(circle['limits']['upper']['value'], '2000')
        self.assertEqual(circle['limits']['upper']['uom'], 'FT')
        self.assertEqual(circle['limits']['upper']['code'], 'ALT')
        self.assertEqual(circle['limits']['upper']['text'], '2000 FT ALT')
        self.assertEqual(circle['limits']['lower']['text'], 'SFC')
        self.assertEqual(circle['remarks'],
                         'Pilots are requested to avoid the area '
                         'throughout the year.')

    def test_missing_spaces_are_tolerated(self):
        records, _ = parse_enr56(ENR56_HTML)
        polygon = records[1]
        self.assertTrue(polygon['boundary_text'].startswith(
            'Area bounded by straight lines'))
        self.assertIn('points:510000N', polygon['boundary_text'])
        self.assertEqual(polygon['limits']['upper']['text'], '1500 FT ALT')
        self.assertEqual(polygon['limits']['lower']['text'], 'SFC')
        self.assertEqual(polygon['remarks'], 'Printed remarks are kept.')

    def test_the_airport_table_is_not_parsed_as_areas(self):
        records, _ = parse_enr56(ENR56_HTML)
        self.assertEqual(len(records), 2)
        self.assertNotIn('Aberdeen Dyce',
                         [record['name'] for record in records])


class TestEnr56Geometry(unittest.TestCase):

    def test_circle_geometry(self):
        records, _ = parse_enr56(ENR56_HTML)
        geometry = parse_enr56_geometry(records[0])
        self.assertEqual(geometry['shape'], 'circle')
        self.assertAlmostEqual(geometry['centre']['lat'], 51.0)
        self.assertAlmostEqual(geometry['centre']['lng'], -1.0)
        self.assertEqual(geometry['radius_nm'], 1.5)
        self.assertEqual(geometry['radius_printed'], '1.5')
        self.assertEqual(geometry['radius_unit'], 'NM')
        self.assertEqual(geometry['boundary'][0], geometry['boundary'][-1])

    def test_polygon_geometry_is_closed(self):
        records, _ = parse_enr56(ENR56_HTML)
        geometry = parse_enr56_geometry(records[1])
        self.assertEqual(geometry['shape'], 'polygon')
        self.assertEqual(len(geometry['points']), 4)
        self.assertEqual(geometry['points'][0], geometry['points'][-1])
        self.assertAlmostEqual(geometry['points'][0]['lat'], 51.0)
        self.assertAlmostEqual(geometry['points'][0]['lng'], -1.0)

    def test_open_polygon_is_closed_without_moving_any_vertex(self):
        geometry = parse_enr56_geometry({
            'boundary_text': (
                'Area bounded by straight lines joining successively the '
                'following points: 510000N 0010000W - 511000N 0010000W - '
                '511000N 0020000W'),
        })
        self.assertEqual(len(geometry['points']), 4)
        self.assertEqual(geometry['points'][0], geometry['points'][-1])
        self.assertAlmostEqual(geometry['points'][-1]['lat'], 51.0)
        self.assertAlmostEqual(geometry['points'][-1]['lng'], -1.0)

    def test_unrecognised_geometry_raises(self):
        with self.assertRaises(BoundaryError):
            parse_enr56_geometry({'boundary_text': 'not a geometry'})


class TestExportBirdAreas(unittest.TestCase):

    def test_export_uses_aerial_limit_shape_and_keeps_remarks(self):
        records, _ = parse_enr56(ENR56_HTML)
        records = records + [{
            'row': 3,
            'row_id': None,
            'name': 'Broken Geometry',
            'boundary_text': 'not a geometry',
            'limits': {},
            'remarks': None,
        }]
        areas, failures = export_bird_areas(records, source='ENR-5.6 test')
        self.assertEqual(len(areas), 2)
        self.assertEqual([failure['name'] for failure in failures],
                         ['Broken Geometry'])
        area = areas[0]
        self.assertEqual(area['name'], 'Test Circle')
        self.assertEqual(area['category'], 'bird_sanctuary')
        self.assertEqual(area['upper_limit'],
                         {'value': '2000', 'uom': 'FT', 'code': 'ALT',
                          'text': '2000 FT ALT'})
        self.assertEqual(area['lower_limit'],
                         {'value': None, 'uom': None, 'code': None,
                          'text': 'SFC'})
        self.assertEqual(area['remarks'],
                         'Pilots are requested to avoid the area '
                         'throughout the year.')
        self.assertEqual(area['source'], 'ENR-5.6 test')

    def test_write_bird_areas_files(self):
        with tempfile.TemporaryDirectory() as directory:
            result = write_bird_areas_file(ENR56_HTML, directory)
            self.assertEqual(len(result['bird_areas']), 2)
            self.assertEqual(len(result['failures']), 1)
            areas = json.loads(
                (pathlib.Path(directory) / BIRD_AREAS_FILE).read_text(
                    encoding='utf-8'))
            failures = json.loads(
                (pathlib.Path(directory) / BIRD_AREAS_FAILURES_FILE).read_text(
                    encoding='utf-8'))
            self.assertEqual(areas, result['bird_areas'])
            self.assertEqual(failures, result['failures'])


class TestExportAllBirdAreas(unittest.TestCase):

    def test_missing_page_is_not_an_error_and_removes_stale_files(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            pages = pathlib.Path(directory)
            link_enr(pages)
            for filename in (BIRD_AREAS_FILE, BIRD_AREAS_FAILURES_FILE):
                (pathlib.Path(out) / filename).write_text(
                    '[]', encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                result = export_all(out_dir=out, fixtures_dir=FIXTURES,
                                    pages_dir=pages)
            self.assertIsNone(result['bird_areas'])
            self.assertIsNone(result['bird_areas_error'])
            for filename in (BIRD_AREAS_FILE, BIRD_AREAS_FAILURES_FILE):
                self.assertFalse((pathlib.Path(out) / filename).exists(),
                                 filename)

    def test_present_page_writes_areas_and_failures(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            pages = pathlib.Path(directory)
            link_enr(pages)
            (pages / 'EG-ENR-5.6.html').write_text(ENR56_HTML,
                                                   encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                result = export_all(out_dir=out, fixtures_dir=FIXTURES,
                                    pages_dir=pages)
            self.assertEqual(len(result['bird_areas']), 2)
            self.assertEqual(len(result['bird_area_failures']), 1)
            self.assertTrue(
                (pathlib.Path(out) / BIRD_AREAS_FILE).is_file())
            self.assertTrue(
                (pathlib.Path(out) / BIRD_AREAS_FAILURES_FILE).is_file())


if __name__ == '__main__':
    unittest.main()

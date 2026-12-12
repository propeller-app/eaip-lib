import contextlib
import io
import json
import os
import pathlib
import tempfile
import unittest

from eaip.enr53 import (CHARTED_CATEGORIES, parse_enr53,
                        parse_enr53_geometry)
from eaip.export import (ENR53_HAZARDS_FAILURES_FILE, ENR53_HAZARDS_FILE,
                         export_enr53_hazards, write_enr53_hazards_file)
from scripts.export_all import export_all


FIXTURES = pathlib.Path(__file__).parent / 'fixtures'
ENR_FILES = ('EG-ENR-2.1.html', 'EG-ENR-4.1.html', 'EG-ENR-5.1.html')


def _limit(label, value, uom, code, key):
    suffix = 'UPPER' if key == 'upper' else 'LOWER'
    parts = [f'{label} ',
             f'<span class="SD">{value}</span>'
             f'<span class="sdParams" style="display: none;">'
             f'TAIRSPACE_VOLUME;VAL_DIST_VER_{suffix};1</span>']
    if uom is not None:
        parts.append(
            f' <span class="SD">{uom}</span>'
            f'<span class="sdParams" style="display: none;">'
            f'TAIRSPACE_VOLUME;UOM_DIST_VER_{suffix};1</span>')
    if code is not None:
        parts.append(
            f' <span class="SD">{code}</span>'
            f'<span class="sdParams" style="display: none;">'
            f'TAIRSPACE_VOLUME;CODE_DIST_VER_{suffix};1</span>')
    return f'<p>{"".join(parts)}</p>'


def _row(name, boundary, upper=('2000', 'FT', 'ALT'),
         lower=('SFC', None, None), remarks='-', row_id=''):
    return (
        f'<tr row_id="{row_id}"><td>'
        f'<p><span class="SD">{name}</span>'
        f'<span class="sdParams" style="display: none;">'
        f'TAIRSPACE;TXT_NAME;1</span></p>'
        f'<p>{boundary}</p></td>'
        f'<td>{_limit("Upper limit:", *upper, key="upper")}'
        f'{_limit("Lower limit:", *lower, key="lower")}</td>'
        f'<td><p>-</p></td><td><p>-</p></td><td><p>{remarks}</p></td></tr>'
    )


# Invented target geometry for ``Same extent as EGD127``.
REFERENCE_GEOMETRY = {
    'shape': 'polygon',
    'points': [
        {'lat': 51.1, 'lng': -1.1},
        {'lat': 51.1, 'lng': -2.1},
        {'lat': 51.2, 'lng': -2.1},
        {'lat': 51.1, 'lng': -1.1},
    ],
}


def _reference_record(name, boundary):
    return {
        'row': 1,
        'row_id': None,
        'name': name,
        'category': 'laser_site',
        'boundary_text': boundary,
        'limits': {},
        'remarks': None,
    }


# Invented data only. Three charted categories, one laser row that can only be
# printed as "Same extent as ..." and one uncharted small-arms row that must
# not be exported.
ENR53_HTML = (
    '<html><body><div id="ENR-5.3"><table><tbody>'
    '<tr><th>Name<br/>Lateral Limits</th><th>Vertical Limits</th>'
    '<th>Advisory Measures</th><th>Authority</th>'
    '<th>Remarks<br/>Activity times</th></tr>'
    '<tr><th>1</th><th>2</th><th>3</th><th>4</th><th>5</th></tr>'
    + _row('TEST HIRTA',
           'A circle, 0.5 NM radius, centred at 520000N 0010000W')
    + _row('TEST GVS',
           'A circle, 500 M radius, centred at 520000N 0010000W',
           upper=('3000', 'FT', 'ALT'), remarks='Avoid when venting.')
    + _row('TEST GVS POLYGON',
           '513000N 0010000W - 513000N 0020000W - 512000N 0020000W - '
           '512000N 0010000W - 513000N 0010000W',
           upper=('1000', 'FT', 'ALT'))
    + _row('TEST LASER SITE',
           'A circle, 1 NM radius, centred at 520000N 0010000W',
           upper=('UNL', None, None), remarks='Hours: H24')
    + _row('TEST LASER SITE REFERENCE', 'Same extent as EGD127',
           upper=('UNL', None, None))
    + _row('TEST SMALL ARMS RANGE',
           'A circle, 250 M radius, centred at 520000N 0010000W',
           upper=('500', 'FT', 'AGL'))
    + '</tbody></table></div></body></html>'
)


def link_enr(directory):
    """Put the required ENR fixtures in ``directory`` without copying them."""
    for name in ENR_FILES:
        os.symlink(FIXTURES / name, pathlib.Path(directory) / name)


class TestParseEnr53(unittest.TestCase):

    def test_categories_are_classified(self):
        records, failures = parse_enr53(ENR53_HTML)
        self.assertEqual(failures, [])
        self.assertEqual(
            [record['category'] for record in records],
            ['hirta', 'gas_venting_station', 'gas_venting_station',
             'laser_site', 'laser_site', 'small_arms_range'])

    def test_row_numbers_start_at_one(self):
        records, _ = parse_enr53(ENR53_HTML)
        self.assertEqual([record['row'] for record in records],
                         [1, 2, 3, 4, 5, 6])

    def test_limits_and_remarks(self):
        records, _ = parse_enr53(ENR53_HTML)
        hirta = records[0]
        self.assertEqual(hirta['limits']['upper'],
                         {'value': '2000', 'uom': 'FT', 'code': 'ALT',
                          'annotation': None, 'text': '2000 FT ALT'})
        self.assertEqual(hirta['limits']['lower']['value'], 'SFC')
        self.assertEqual(hirta['limits']['lower']['text'], 'SFC')
        self.assertIsNone(hirta['remarks'])
        self.assertEqual(records[1]['remarks'], 'Avoid when venting.')
        self.assertEqual(records[3]['limits']['upper']['value'], 'UNL')
        self.assertEqual(records[3]['remarks'], 'Hours: H24')


class TestEnr53Geometry(unittest.TestCase):

    def test_nm_circle(self):
        records, _ = parse_enr53(ENR53_HTML)
        geometry = parse_enr53_geometry(records[0])
        self.assertEqual(geometry['shape'], 'circle')
        self.assertAlmostEqual(geometry['centre']['lat'], 52.0)
        self.assertAlmostEqual(geometry['centre']['lng'], -1.0)
        self.assertEqual(geometry['radius_nm'], 0.5)
        self.assertEqual(geometry['radius_printed'], '0.5')
        self.assertEqual(geometry['radius_unit'], 'NM')
        self.assertEqual(geometry['boundary'][0], geometry['boundary'][-1])

    def test_metre_circle_is_converted_to_nautical_miles(self):
        records, _ = parse_enr53(ENR53_HTML)
        geometry = parse_enr53_geometry(records[1])
        self.assertEqual(geometry['radius_printed'], '500')
        self.assertEqual(geometry['radius_unit'], 'M')
        self.assertAlmostEqual(geometry['radius_nm'], 500 / 1852.0)

    def test_polygon_points_are_closed_and_as_printed(self):
        records, _ = parse_enr53(ENR53_HTML)
        geometry = parse_enr53_geometry(records[2])
        self.assertEqual(geometry['shape'], 'polygon')
        self.assertEqual(len(geometry['points']), 5)
        self.assertEqual(geometry['points'][0], geometry['points'][-1])
        self.assertAlmostEqual(geometry['points'][0]['lat'], 51.5)
        self.assertAlmostEqual(geometry['points'][0]['lng'], -1.0)
        self.assertAlmostEqual(geometry['points'][1]['lng'], -2.0)

    def test_reference_geometry_raises(self):
        records, _ = parse_enr53(ENR53_HTML)
        with self.assertRaises(ValueError):
            parse_enr53_geometry(records[4])


class TestExportEnr53Hazards(unittest.TestCase):

    def test_only_charted_categories_are_exported(self):
        records, _ = parse_enr53(ENR53_HTML)
        hazards, failures = export_enr53_hazards(records,
                                                 source='ENR-5.3 test')
        names = [hazard['name'] for hazard in hazards]
        self.assertEqual(names, ['TEST HIRTA', 'TEST GVS',
                                 'TEST GVS POLYGON', 'TEST LASER SITE'])
        self.assertNotIn('TEST SMALL ARMS RANGE', names)
        self.assertEqual(set(hazard['category'] for hazard in hazards),
                         set(CHARTED_CATEGORIES))
        self.assertEqual([failure['name'] for failure in failures],
                         ['TEST LASER SITE REFERENCE'])

    def test_same_extent_reference_uses_given_geometry(self):
        records, _ = parse_enr53(ENR53_HTML)
        hazards, failures = export_enr53_hazards(
            records, references={'EGD127': REFERENCE_GEOMETRY})
        by_name = {hazard['name']: hazard for hazard in hazards}
        self.assertEqual(by_name['TEST LASER SITE REFERENCE']['geometry'],
                         REFERENCE_GEOMETRY)
        self.assertEqual(failures, [])

    def test_missing_same_extent_target_is_a_failure(self):
        records, _ = parse_enr53(ENR53_HTML)
        _, failures = export_enr53_hazards(records)
        self.assertEqual([failure['name'] for failure in failures],
                         ['TEST LASER SITE REFERENCE'])
        self.assertIn('no record with that name', failures[0]['reason'])

    def test_same_extent_chain_and_missing_target(self):
        records = [
            _reference_record('CHAIN A', 'Same extent as CHAIN B'),
            _reference_record('CHAIN B', 'Same extent as EGD127'),
            _reference_record('MISSING', 'Same extent as NOWHERE'),
        ]
        hazards, failures = export_enr53_hazards(
            records, references={'EGD127': REFERENCE_GEOMETRY})
        self.assertEqual([hazard['name'] for hazard in hazards],
                         ['CHAIN A', 'CHAIN B'])
        for hazard in hazards:
            self.assertEqual(hazard['geometry'], REFERENCE_GEOMETRY)
        self.assertEqual([failure['name'] for failure in failures],
                         ['MISSING'])
        self.assertIn('no record with that name', failures[0]['reason'])

    def test_export_fields(self):
        records, _ = parse_enr53(ENR53_HTML)
        hazards, _ = export_enr53_hazards(records, source='ENR-5.3 test')
        hirta = hazards[0]
        self.assertEqual(hirta['category'], 'hirta')
        self.assertEqual(hirta['upper_limit'],
                         {'value': '2000', 'uom': 'FT', 'code': 'ALT',
                          'text': '2000 FT ALT'})
        self.assertEqual(hirta['lower_limit'],
                         {'value': 'SFC', 'uom': None, 'code': None,
                          'text': 'SFC'})
        self.assertIsNone(hirta['remarks'])
        self.assertEqual(hirta['source'], 'ENR-5.3 test')

    def test_write_hazards_files(self):
        with tempfile.TemporaryDirectory() as directory:
            result = write_enr53_hazards_file(ENR53_HTML, directory)
            self.assertEqual(len(result['enr53_hazards']), 4)
            self.assertEqual(len(result['failures']), 1)
            hazards = json.loads(
                (pathlib.Path(directory) / ENR53_HAZARDS_FILE).read_text(
                    encoding='utf-8'))
            failures = json.loads(
                (pathlib.Path(directory)
                 / ENR53_HAZARDS_FAILURES_FILE).read_text(encoding='utf-8'))
            self.assertEqual(hazards, result['enr53_hazards'])
            self.assertEqual(failures, result['failures'])
            self.assertIn('geometry failed to parse',
                          result['failures'][0]['reason'])

    def test_write_hazards_resolves_references(self):
        with tempfile.TemporaryDirectory() as directory:
            result = write_enr53_hazards_file(
                ENR53_HTML, directory,
                references={'EGD127': REFERENCE_GEOMETRY})
            self.assertEqual(len(result['enr53_hazards']), 5)
            self.assertEqual(result['failures'], [])
            self.assertIn(
                'TEST LASER SITE REFERENCE',
                [hazard['name'] for hazard in result['enr53_hazards']])


class TestExportAllEnr53Hazards(unittest.TestCase):

    def test_missing_page_is_not_an_error_and_removes_stale_files(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            pages = pathlib.Path(directory)
            link_enr(pages)
            for filename in (ENR53_HAZARDS_FILE,
                             ENR53_HAZARDS_FAILURES_FILE):
                (pathlib.Path(out) / filename).write_text(
                    '[]', encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                result = export_all(out_dir=out, fixtures_dir=FIXTURES,
                                    pages_dir=pages)
            self.assertIsNone(result['enr53_hazards'])
            self.assertIsNone(result['enr53_hazards_error'])
            for filename in (ENR53_HAZARDS_FILE,
                             ENR53_HAZARDS_FAILURES_FILE):
                self.assertFalse((pathlib.Path(out) / filename).exists(),
                                 filename)

    def test_present_page_writes_hazards_and_failures(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            pages = pathlib.Path(directory)
            link_enr(pages)
            (pages / 'EG-ENR-5.3.html').write_text(ENR53_HTML,
                                                   encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                result = export_all(out_dir=out, fixtures_dir=FIXTURES,
                                    pages_dir=pages)
            self.assertEqual(len(result['enr53_hazards']), 5)
            self.assertEqual(len(result['enr53_hazard_failures']), 0)
            reference = next(
                hazard for hazard in result['enr53_hazards']
                if hazard['name'] == 'TEST LASER SITE REFERENCE')
            self.assertEqual(reference['geometry']['shape'], 'polygon')
            self.assertTrue(
                (pathlib.Path(out) / ENR53_HAZARDS_FILE).is_file())
            self.assertTrue(
                (pathlib.Path(out)
                 / ENR53_HAZARDS_FAILURES_FILE).is_file())


if __name__ == '__main__':
    unittest.main()

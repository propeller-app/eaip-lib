import contextlib
import io
import json
import os
import pathlib
import tempfile
import unittest

from eaip.enr52 import (CHARTED_CATEGORIES, parse_enr52,
                        parse_enr52_geometry)
from eaip.export import (AIAA_ATA_FAILURES_FILE, AIAA_ATA_FILE,
                         export_aiaa_ata, write_aiaa_ata_file)
from scripts.export_all import export_all


FIXTURES = pathlib.Path(__file__).parent / 'fixtures'
ENR_FILES = ('EG-ENR-2.1.html', 'EG-ENR-4.1.html', 'EG-ENR-5.1.html')


def _limit(label, value, uom, code, key):
    suffix = 'UPPER' if key == 'upper' else 'LOWER'
    parts = [f'{label} ']
    if uom == 'FL':
        parts.extend([
            f'<span class="SD">{uom}</span>'
            f'<span class="sdParams" style="display: none;">'
            f'TAIRSPACE_VOLUME;UOM_DIST_VER_{suffix};1</span>',
            f' <span class="SD">{value}</span>'
            f'<span class="sdParams" style="display: none;">'
            f'TAIRSPACE_VOLUME;VAL_DIST_VER_{suffix};1</span>',
        ])
    else:
        parts.append(
            f'<span class="SD">{value}</span>'
            f'<span class="sdParams" style="display: none;">'
            f'TAIRSPACE_VOLUME;VAL_DIST_VER_{suffix};1</span>')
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


def _row(name, boundary, upper=('6000', 'FT', 'ALT'),
         lower=('SFC', None, None), remarks='-', row_id=''):
    return (
        f'<tr row_id="{row_id}"><td>'
        f'<p><span class="SD">{name}</span>'
        f'<span class="sdParams" style="display: none;">'
        f'TAIRSPACE;TXT_NAME;1</span></p>'
        f'<p>{boundary}</p></td>'
        f'<td>{_limit("Upper limit:", *upper, key="upper")}'
        f'{_limit("Lower limit:", *lower, key="lower")}</td>'
        f'<td><p>{remarks}</p></td></tr>'
    )


POLYGON = ('510000N 0010000W - 510000N 0000000W - '
           '520000N 0000000W - 520000N 0010000W - '
           '510000N 0010000W')
COASTLINE = ('510000N 0010000W - 510000N 0000000W - '
             'then along the coastline to 520000N 0000000W - '
             '520000N 0010000W - 510000N 0010000W')
EXCLUDED = ('523130N 0030612W - 523702N 0031803W - '
            '525515N 0031726W - 523130N 0030612W '
            'but excluding Controlled Airspace.')

# Invented data only. Charted AIAA/ATA records plus one row of every other
# category seen on the page; only the charted categories may be exported.
ENR52_HTML = (
    '<html><body><div id="ENR-5.2"><table><tbody>'
    '<tr><th>Name<br/>Lateral Limits</th><th>Vertical Limits</th>'
    '<th>Remarks</th></tr>'
    '<tr><th>1</th><th>2</th><th>3</th></tr>'
    + _row('AIAA TEST AREA', POLYGON,
           remarks='Advisory Measures: Service on 134.055 MHz, '
                   'and another on 124.280.')
    + _row('AIAA COASTLINE', COASTLINE,
           remarks='Remarks: Coastal edge.')
    + _row('AIAA EXCLUDED', EXCLUDED, upper=('70', 'FL', None),
           lower=('SFC', None, None))
    + _row('ATA TEST NORTH', POLYGON, upper=('245', 'FL', None),
           lower=('60', 'FL', None),
           remarks='Advisory Measures: No frequency printed.')
    + _row('MTA TEST', POLYGON, upper=('285', 'FL', None),
           lower=('80', 'FL', None))
    + _row('TRA TEST', POLYGON)
    + _row('TRAG TEST', POLYGON)
    + _row('AARA TEST', POLYGON)
    + _row('ARA TEST', POLYGON)
    + _row('NSGA TEST', POLYGON)
    + _row('AIRBORNE SURVEILLANCE AND CONTROL (ASAC) TEST', POLYGON)
    + _row('NAVIGATIONAL FLYING TRAINING TEST', POLYGON)
    + '</tbody></table></div></body></html>'
)


def link_enr(directory):
    """Put the required ENR fixtures in ``directory`` without copying them."""
    for name in ENR_FILES:
        os.symlink(FIXTURES / name, pathlib.Path(directory) / name)


class TestParseEnr52(unittest.TestCase):

    def test_categories_and_counts(self):
        records, failures = parse_enr52(ENR52_HTML)
        self.assertEqual(failures, [])
        self.assertEqual(
            [record['category'] for record in records],
            ['aiaa', 'aiaa', 'aiaa', 'ata', 'mta', 'tra', 'trag',
             'aara', 'ara', 'nsga', 'asac',
             'navigational_flying_training'])
        self.assertEqual(CHARTED_CATEGORIES, ('aiaa', 'ata'))

    def test_limits_and_frequency(self):
        records, _ = parse_enr52(ENR52_HTML)
        area = records[0]
        self.assertIsNone(area['row_id'])
        self.assertEqual(area['name'], 'AIAA TEST AREA')
        self.assertEqual(area['limits']['upper'],
                         {'value': '6000', 'uom': 'FT', 'code': 'ALT',
                          'annotation': None, 'text': '6000 FT ALT'})
        self.assertEqual(area['limits']['lower']['value'], 'SFC')
        self.assertEqual(area['frequency'], ['134.055', '124.280'])
        self.assertEqual(area['remarks'],
                         'Advisory Measures: Service on 134.055 MHz, '
                         'and another on 124.280.')
        self.assertEqual(records[3]['frequency'], [])

    def test_geometry_polygon(self):
        records, _ = parse_enr52(ENR52_HTML)
        geometry = parse_enr52_geometry(records[0])
        self.assertEqual(geometry['shape'], 'polygon')
        self.assertEqual(len(geometry['points']), 5)
        self.assertEqual(geometry['points'][0], geometry['points'][-1])
        self.assertAlmostEqual(geometry['points'][0]['lat'], 51.0)
        self.assertAlmostEqual(geometry['points'][0]['lng'], -1.0)
        self.assertFalse(geometry['approximate'])
        self.assertEqual(geometry['exclusions'], [])

    def test_coastline_phrase_is_an_approximation(self):
        records, _ = parse_enr52(ENR52_HTML)
        geometry = parse_enr52_geometry(records[1])
        self.assertTrue(geometry['approximate'])
        self.assertEqual(geometry['approximations'],
                         ['then along the coastline to'])

    def test_but_excluding_is_kept_without_subtracting(self):
        records, _ = parse_enr52(ENR52_HTML)
        geometry = parse_enr52_geometry(records[2])
        self.assertEqual(geometry['shape'], 'polygon')
        self.assertEqual(geometry['exclusions'], ['Controlled Airspace'])

    def test_malformed_rows_are_failures(self):
        html = (
            '<html><body><table>'
            '<tr><td>ONLY TWO</td><td>-</td></tr>'
            '<tr><td><p>NO NAME</p></td><td>-</td><td>-</td></tr>'
            + _row('UNKNOWN AREA', POLYGON)
            + '</table></body></html>'
        )
        records, failures = parse_enr52(html)
        self.assertEqual(records, [])
        self.assertEqual(len(failures), 3)
        self.assertIn('expected 3 cells', failures[0]['reason'])
        self.assertIn('missing TXT_NAME', failures[1]['reason'])
        self.assertIn('unrecognised category', failures[2]['reason'])


class TestExportAiaaAta(unittest.TestCase):

    def test_only_aiaa_and_ata_are_exported_with_fields(self):
        records, _ = parse_enr52(ENR52_HTML)
        areas, failures = export_aiaa_ata(records, source='ENR-5.2 test')
        self.assertEqual([area['name'] for area in areas],
                         ['AIAA TEST AREA', 'AIAA COASTLINE',
                          'AIAA EXCLUDED', 'ATA TEST NORTH'])
        self.assertEqual(set(area['category'] for area in areas),
                         set(CHARTED_CATEGORIES))
        self.assertEqual(failures, [])
        first = areas[0]
        self.assertEqual(first['upper_limit'], '6000 FT ALT')
        self.assertEqual(first['lower_limit'], 'SFC')
        self.assertEqual(first['frequency'], ['134.055', '124.280'])
        self.assertEqual(len(first['boundary']), 5)
        self.assertEqual(first['boundary'][0], first['boundary'][-1])
        self.assertFalse(first['approximate'])
        self.assertEqual(first['exclusions'], [])
        self.assertEqual(first['source'], 'ENR-5.2 test')
        self.assertTrue(areas[1]['approximate'])
        self.assertEqual(areas[2]['exclusions'], ['Controlled Airspace'])
        self.assertEqual(areas[3]['upper_limit'], 'FL245')
        self.assertEqual(areas[3]['lower_limit'], 'FL60')
        self.assertEqual(areas[3]['frequency'], [])

    def test_bad_geometry_or_limits_are_failures_not_guessed(self):
        records, _ = parse_enr52(ENR52_HTML)
        records[0]['boundary_text'] = 'not coordinates'
        records[3]['limits']['upper']['text'] = 'very high'
        areas, failures = export_aiaa_ata(records)
        self.assertEqual([area['name'] for area in areas],
                         ['AIAA COASTLINE', 'AIAA EXCLUDED'])
        self.assertEqual([failure['name'] for failure in failures],
                         ['AIAA TEST AREA', 'ATA TEST NORTH'])
        self.assertIn('geometry failed to parse', failures[0]['reason'])
        self.assertIn('unsupported upper limit', failures[1]['reason'])

    def test_write_files(self):
        with tempfile.TemporaryDirectory() as directory:
            result = write_aiaa_ata_file(ENR52_HTML, directory)
            self.assertEqual(len(result['aiaa_ata']), 4)
            self.assertEqual(len(result['failures']), 0)
            areas = json.loads(
                (pathlib.Path(directory) / AIAA_ATA_FILE).read_text(
                    encoding='utf-8'))
            failures = json.loads(
                (pathlib.Path(directory)
                 / AIAA_ATA_FAILURES_FILE).read_text(encoding='utf-8'))
            self.assertEqual(areas, result['aiaa_ata'])
            self.assertEqual(failures, [])

    def test_write_files_reports_parse_and_export_failures(self):
        html = ENR52_HTML.replace(
            POLYGON, 'not coordinates', 1).replace(
            '</tbody></table>',
            '<tr><td>ONE CELL</td></tr></tbody></table>')
        with tempfile.TemporaryDirectory() as directory:
            result = write_aiaa_ata_file(html, directory)
            self.assertEqual(len(result['aiaa_ata']), 3)
            self.assertEqual(len(result['failures']), 2)
            failures = json.loads(
                (pathlib.Path(directory)
                 / AIAA_ATA_FAILURES_FILE).read_text(encoding='utf-8'))
            self.assertEqual(failures, result['failures'])
            reasons = [failure['reason'] for failure in failures]
            self.assertTrue(any('expected 3 cells' in reason
                                for reason in reasons))
            self.assertTrue(any('geometry failed to parse' in reason
                                for reason in reasons))


class TestExportAllEnr52(unittest.TestCase):

    def test_missing_page_is_not_an_error_and_removes_stale_files(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            pages = pathlib.Path(directory)
            link_enr(pages)
            for filename in (AIAA_ATA_FILE, AIAA_ATA_FAILURES_FILE):
                (pathlib.Path(out) / filename).write_text(
                    '[]', encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                result = export_all(out_dir=out, fixtures_dir=FIXTURES,
                                    pages_dir=pages)
            self.assertIsNone(result['aiaa_ata'])
            self.assertIsNone(result['aiaa_ata_error'])
            for filename in (AIAA_ATA_FILE, AIAA_ATA_FAILURES_FILE):
                self.assertFalse((pathlib.Path(out) / filename).exists(),
                                 filename)

    def test_present_page_writes_areas_and_failures(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            pages = pathlib.Path(directory)
            link_enr(pages)
            (pages / 'EG-ENR-5.2.html').write_text(ENR52_HTML,
                                                  encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                result = export_all(out_dir=out, fixtures_dir=FIXTURES,
                                    pages_dir=pages)
            self.assertEqual(len(result['aiaa_ata']), 4)
            self.assertEqual(result['aiaa_ata_failures'], [])
            self.assertTrue((pathlib.Path(out) / AIAA_ATA_FILE).is_file())
            self.assertTrue(
                (pathlib.Path(out) / AIAA_ATA_FAILURES_FILE).is_file())


if __name__ == '__main__':
    unittest.main()

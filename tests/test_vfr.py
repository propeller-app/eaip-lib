"""Offline tests for eaip.vfr (VFR database and VRP list discovery/download).

Every test injects a fake opener and a fake sleep, so the suite makes no
network request. Fixtures are hand-made; the CSV rows are invented.
"""

import contextlib
import csv
import datetime
import hashlib
import importlib.util
import io
import json
import os
import pathlib
import tempfile
import unittest
import unittest.mock
import urllib.error
import urllib.parse
import zipfile

import eaip.vfr as vfr
from scripts.export_all import cli as export_all_cli
from scripts.export_all import export_all as run_export_all
from scripts.export_all import main as export_all_main

FIXTURES = pathlib.Path(__file__).resolve().with_name('fixtures')
SCRIPT = pathlib.Path(__file__).resolve().parent.parent / 'scripts' / 'fetch_vfr.py'

_spec = importlib.util.spec_from_file_location('fetch_vfr_cli', SCRIPT)
fetch_vfr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fetch_vfr)

VFR_PAGE = 'https://nats-uk.ead-it.com/cms-nats/opencms/en/Charts/vfr-charts/Resources/'
VRP_PAGE = 'https://nats-uk.ead-it.com/cms-nats/opencms/en/Publications/digital-datasets/'
VFR_CSV_URL = (VFR_PAGE + 'VFR-Database-Unlicensed-Military-and-Foreign-'
               'Aerosites-29-Oct-2026.csv')
VRP_ZIP_URL = ('https://nats-uk.ead-it.com/cms-nats/export/sites/default/'
               'en/Publications/digital-datasets/VRP/'
               'EG_VRP_DS_AREA1_FULL_20260903_CSV.zip')
VRP_MEMBER = 'EG_VRP_DS_AREA1_FULL_20260903.csv'
OBSTACLES_ZIP_URL = VFR_PAGE + 'VFR_Obstacles_2026_11_26_XLS.zip'
OBSTACLES_MEMBER = 'VFR_Obstacles_2026_11_26.xls'
# Invented bytes, not a workbook: the BIFF8/OLE2 magic plus filler.
OBSTACLES_XLS = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1invented obstacle sheet'

VRP_CSV = (b'VRP name,Latitude,Longitude,Associated Aerodrome,ICAO Code,'
           b'Valid From\n'
           b'ALPHA JUNCTION,510000N,0010000W,ALPHA FARM,EGZZ,01/10/2025\n'
           b'BRAVO BRIDGE,520000N,0020000W,BRAVO STRIP,,01/10/2025\n')

OBSTACLE_CHARTS = (
    'Southern', 'Northern', 'Scotland', 'Sheet 1', 'Sheet 2', 'Sheet 3',
    'Sheet 4', 'Sheet 5', 'Sheet 6', 'Sheet 7', 'Sheet 8', 'London Heli',
    'Orkneys Inset', 'Shetland Inset')


def fixture_bytes(name):
    return (FIXTURES / name).read_bytes()


def fixture_text(name):
    return (FIXTURES / name).read_text(encoding='utf-8')


def fixture_csv_rows(name):
    return list(csv.reader(io.StringIO(fixture_text(name), newline='')))


def rows_to_csv(rows):
    buffer = io.StringIO()
    csv.writer(buffer, lineterminator='\n').writerows(rows)
    return buffer.getvalue()


# Fixed entry timestamp so fixture bytes never depend on the clock.
ZIP_DATE_TIME = (1980, 1, 1, 0, 0, 0)


def make_zip(members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, data in members:
            info = zipfile.ZipInfo(name, date_time=ZIP_DATE_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
    return buffer.getvalue()


def vrp_zip_bytes(members=None):
    if members is None:
        members = [(VRP_MEMBER, VRP_CSV),
                   ('EG_VRP_DS_AREA1_FULL_20260903.sha256', b'deadbeef\n')]
    return make_zip(members)


def obstacles_zip_bytes(members=None):
    if members is None:
        members = [(OBSTACLES_MEMBER, OBSTACLES_XLS)]
    return make_zip(members)


def page_opener(extra=None):
    responses = {
        VFR_PAGE: (200, fixture_bytes('vfr_resources.html')),
        VRP_PAGE: (200, fixture_bytes('vfr_datasets.html')),
        VFR_CSV_URL: (200, fixture_bytes('vfr_db_sample.csv')),
        VRP_ZIP_URL: (200, vrp_zip_bytes()),
        OBSTACLES_ZIP_URL: (200, obstacles_zip_bytes()),
    }
    responses.update(extra or {})
    return FakeOpener(responses)


def obstacle_row(**overrides):
    """One invented ``All`` row, as xlrd would hand it over."""
    values = [
        'UK0000A000F',
        'WIND TURBINE\nSingle',
        '510359.72N\n0033709.54W',
        '977 FT',
        '351 FT',
        'Unknown',
        45198.0,
        'INVENTED REMARK',
        'Yes', '', '', '', '', '', '', '', '', '', 'Yes', '', '', '',
    ]
    for index, value in overrides.items():
        values[int(index)] = value
    return values


class FakeResponse:
    def __init__(self, status, body=b''):
        self.status = status
        self._body = body
        self.closed = False
        self.body_read = False

    def read(self):
        self.body_read = True
        return self._body

    def close(self):
        self.closed = True


class FakeOpener:
    def __init__(self, responses):
        self.responses = dict(responses)
        self.calls = []

    def __call__(self, url, timeout=None):
        self.calls.append(url)
        try:
            response = self.responses[url]
        except KeyError:
            raise AssertionError(f'unexpected request: {url}') from None
        if isinstance(response, Exception):
            raise response
        status, body = response
        if status != 200:
            raise urllib.error.HTTPError(url, status, 'error', {}, None)
        return FakeResponse(status, body)


class FakeSleep:
    """Record requested delays without waiting."""

    def __init__(self):
        self.calls = []

    def __call__(self, seconds):
        self.calls.append(seconds)


class TemporaryCache(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name)


class TestZipFixtures(unittest.TestCase):
    def test_fixture_zips_ignore_the_clock(self):
        first = {'vrp': vrp_zip_bytes(), 'obstacles': obstacles_zip_bytes()}
        with unittest.mock.patch('zipfile.time.localtime') as localtime:
            localtime.return_value = (2001, 2, 3, 4, 5, 6, 5, 34, 0)
            second = {'vrp': vrp_zip_bytes(),
                      'obstacles': obstacles_zip_bytes()}
        self.assertEqual(first, second)


class TestDiscovery(unittest.TestCase):
    def test_vfr_page_gives_the_one_csv_url_and_its_filename_date(self):
        result = vfr.discover_vfr_database(fixture_text('vfr_resources.html'))
        self.assertEqual(result['url'], VFR_CSV_URL)
        self.assertEqual(result['date'], '2026-10-29')
        parsed = urllib.parse.urlsplit(result['url'])
        self.assertEqual(parsed.scheme, 'https')
        self.assertEqual(parsed.hostname, vfr.NATS_HOST)

    def test_vfr_discovery_ignores_the_kml_and_the_update_form(self):
        # Both are other downloads on the same page; neither ends .csv with
        # the database name.
        result = vfr.discover_vfr_database(fixture_text('vfr_resources.html'))
        self.assertNotIn('KML', result['url'])
        self.assertNotIn('Form', result['url'])

    def test_vrp_page_gives_the_one_csv_zip_and_its_filename_date(self):
        result = vfr.discover_vrp_list(fixture_text('vfr_datasets.html'))
        self.assertEqual(result['url'], VRP_ZIP_URL)
        self.assertEqual(result['date'], '2026-09-03')

    def test_vrp_discovery_ignores_the_xlsx_zip_and_other_datasets(self):
        result = vfr.discover_vrp_list(fixture_text('vfr_datasets.html'))
        self.assertTrue(result['url'].endswith('_CSV.zip'))
        self.assertNotIn('XLSX', result['url'])
        self.assertNotIn('OBS', result['url'])

    def test_obstacle_page_gives_the_one_zip_and_its_filename_date(self):
        html = ('<html><body><a href="/x/VFR_Obstacles_2026_11_26_XLS.zip">'
                'XLS</a></body></html>')
        result = vfr.discover_obstacles(html)
        self.assertEqual(
            result['url'],
            'https://nats-uk.ead-it.com/x/VFR_Obstacles_2026_11_26_XLS.zip')
        self.assertEqual(result['date'], '2026-11-26')

    def test_obstacle_discovery_ignores_the_csv_and_the_kml(self):
        html = ('<html><body>'
                '<a href="/x/VFR-Database-Test-01-Feb-2027.csv">CSV</a>'
                '<a href="/x/VFR-Database-01-Feb-2027.KML">KML</a>'
                '<a href="/x/VFR_Obstacles_2026_11_26_XLS.zip">XLS</a>'
                '</body></html>')
        result = vfr.discover_obstacles(html)
        self.assertTrue(result['url'].endswith('_XLS.zip'))
        self.assertEqual(result['date'], '2026-11-26')

    def test_an_obstacle_filename_without_a_date_raises(self):
        html = ('<html><body><a href="/x/VFR_Obstacles_XLS.zip">XLS</a>'
                '</body></html>')
        with self.assertRaises(ValueError):
            vfr.discover_obstacles(html)

    def test_relative_urls_resolve_against_the_page_url(self):
        html = ('<html><body><a href="/x/VFR-Database-Test-01-Feb-2027.csv">'
                'CSV</a></body></html>')
        result = vfr.discover_vfr_database(html)
        self.assertEqual(
            result['url'],
            'https://nats-uk.ead-it.com/x/VFR-Database-Test-01-Feb-2027.csv')
        self.assertEqual(result['date'], '2027-02-01')

    def test_absolute_https_url_on_the_nats_host_is_allowed(self):
        html = f'<html><body><a href="{VFR_CSV_URL}">CSV</a></body></html>'
        self.assertEqual(
            vfr.discover_vfr_database(html)['url'], VFR_CSV_URL)

    def test_http_url_is_rejected(self):
        html = (f'<html><body><a href="{VFR_CSV_URL.replace("https", "http")}">'
                'CSV</a></body></html>')
        with self.assertRaises(ValueError) as caught:
            vfr.discover_vfr_database(html)
        self.assertIn('https', str(caught.exception))

    def test_a_link_on_another_host_is_rejected(self):
        html = ('<html><body><a href="https://example.invalid/'
                'VFR-Database-Test-01-Feb-2027.csv">CSV</a></body></html>')
        with self.assertRaises(ValueError) as caught:
            vfr.discover_vfr_database(html)
        self.assertIn(vfr.NATS_HOST, str(caught.exception))

    def test_zero_matches_raise(self):
        html = '<html><body><a href="/x/other.csv">CSV</a></body></html>'
        for discover in (vfr.discover_vfr_database, vfr.discover_vrp_list):
            with self.subTest(discover=discover.__name__):
                with self.assertRaises(ValueError) as caught:
                    discover(html)
                self.assertIn('no ', str(caught.exception).lower())

    def test_several_matches_raise(self):
        html = ('<html><body>'
                '<a href="/x/VFR-Database-A-01-Feb-2027.csv">A</a>'
                '<a href="/x/VFR-Database-B-01-Mar-2027.csv">B</a>'
                '</body></html>')
        with self.assertRaises(ValueError) as caught:
            vfr.discover_vfr_database(html)
        self.assertIn('2', str(caught.exception))

    def test_vrp_several_csv_zips_raise(self):
        html = ('<html><body>'
                '<a href="/x/EG_VRP_DS_AREA1_FULL_20260903_CSV.zip">A</a>'
                '<a href="/x/EG_VRP_DS_AREA1_FULL_20261001_CSV.zip">B</a>'
                '</body></html>')
        with self.assertRaises(ValueError) as caught:
            vfr.discover_vrp_list(html)
        self.assertIn('2', str(caught.exception))

    def test_the_filename_date_wins_over_text_on_the_page(self):
        html = ('<html><body><p>01/01/2020</p>'
                f'<a href="{VRP_ZIP_URL}">CSV</a></body></html>')
        self.assertEqual(vfr.discover_vrp_list(html)['date'], '2026-09-03')

    def test_an_unparseable_filename_date_raises(self):
        html = '<html><body><a href="/x/VFR-Database-Test-32-Foo-2026.csv">C</a></body></html>'
        with self.assertRaises(ValueError):
            vfr.discover_vfr_database(html)


class TestValidation(unittest.TestCase):
    def test_the_vfr_header_is_seventy_columns(self):
        self.assertEqual(len(vfr.VFR_CSV_HEADER), 70)

    def test_the_fixture_csv_passes(self):
        self.assertEqual(
            vfr.validate_download('vfr', fixture_bytes('vfr_db_sample.csv')),
            {})

    def test_html_body_is_rejected_as_the_vfr_csv(self):
        body = b'<!DOCTYPE html><html><body><h1>403</h1></body></html>'
        with self.assertRaises(ValueError) as caught:
            vfr.validate_download('vfr', body)
        self.assertIn('HTML', str(caught.exception))

    def test_html_body_is_rejected_as_the_vrp_zip(self):
        body = b'<!DOCTYPE html><html><body>error</body></html>'
        with self.assertRaises(ValueError) as caught:
            vfr.validate_download('vrp', body)
        self.assertIn('HTML', str(caught.exception))

    def test_a_changed_vfr_header_is_rejected(self):
        rows = list(csv.reader(
            io.StringIO(fixture_bytes('vfr_db_sample.csv').decode())))
        rows[0][0] = 'SITE'
        buffer = io.StringIO()
        csv.writer(buffer).writerows(rows)
        with self.assertRaises(ValueError) as caught:
            vfr.validate_download('vfr', buffer.getvalue().encode())
        self.assertIn('header', str(caught.exception).lower())

    def test_a_vfr_csv_with_69_columns_is_rejected(self):
        rows = list(csv.reader(
            io.StringIO(fixture_bytes('vfr_db_sample.csv').decode())))
        rows[0] = rows[0][:-1]
        buffer = io.StringIO()
        csv.writer(buffer).writerows(rows)
        with self.assertRaises(ValueError):
            vfr.validate_download('vfr', buffer.getvalue().encode())

    def test_a_valid_vrp_zip_returns_its_single_csv_member(self):
        result = vfr.validate_download('vrp', vrp_zip_bytes())
        self.assertEqual(result, {'member': VRP_MEMBER})

    def test_a_vrp_zip_with_two_data_csvs_is_rejected(self):
        body = vrp_zip_bytes([
            (VRP_MEMBER, VRP_CSV),
            ('EG_VRP_DS_AREA1_FULL_20261001.csv', VRP_CSV),
        ])
        with self.assertRaises(ValueError):
            vfr.validate_download('vrp', body)

    def test_a_vrp_zip_without_a_csv_is_rejected(self):
        body = vrp_zip_bytes([('readme.txt', b'nothing here\n')])
        with self.assertRaises(ValueError):
            vfr.validate_download('vrp', body)

    def test_a_non_zip_body_is_rejected(self):
        with self.assertRaises(ValueError):
            vfr.validate_download('vrp', b'PK not really a zip')

    def test_a_vrp_csv_with_a_changed_header_is_rejected(self):
        bad = VRP_CSV.replace(b'ICAO Code', b'ICAO')
        with self.assertRaises(ValueError):
            vfr.validate_download('vrp', vrp_zip_bytes([(VRP_MEMBER, bad)]))

    def test_zip_members_that_would_escape_the_cache_are_rejected(self):
        for name in ('../evil.csv', 'nested/evil.csv', '/tmp/evil.csv',
                     '..\\evil.csv'):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    vfr.validate_download(
                        'vrp', vrp_zip_bytes([(name, VRP_CSV)]))

    def test_a_valid_obstacle_zip_returns_its_single_xls_member(self):
        result = vfr.validate_download('obstacles', obstacles_zip_bytes())
        self.assertEqual(result, {'member': OBSTACLES_MEMBER})

    def test_html_body_is_rejected_as_the_obstacle_zip(self):
        body = b'<!DOCTYPE html><html><body>403</body></html>'
        with self.assertRaises(ValueError) as caught:
            vfr.validate_download('obstacles', body)
        self.assertIn('HTML', str(caught.exception))

    def test_a_non_zip_body_is_rejected_as_obstacles(self):
        with self.assertRaises(ValueError):
            vfr.validate_download('obstacles', b'PK not really a zip')

    def test_an_obstacle_zip_without_an_xls_is_rejected(self):
        body = obstacles_zip_bytes([('readme.txt', b'nothing here\n')])
        with self.assertRaises(ValueError):
            vfr.validate_download('obstacles', body)

    def test_an_obstacle_zip_with_two_xls_files_is_rejected(self):
        body = obstacles_zip_bytes([
            (OBSTACLES_MEMBER, OBSTACLES_XLS),
            ('VFR_Obstacles_2026_12_10.xls', OBSTACLES_XLS),
        ])
        with self.assertRaises(ValueError):
            vfr.validate_download('obstacles', body)

    def test_an_obstacle_member_that_is_not_a_workbook_is_rejected(self):
        body = obstacles_zip_bytes([(OBSTACLES_MEMBER, b'not an xls')])
        with self.assertRaises(ValueError) as caught:
            vfr.validate_download('obstacles', body)
        self.assertIn('XLS', str(caught.exception))

    def test_obstacle_zip_members_that_escape_the_cache_are_rejected(self):
        for name in ('../evil.xls', 'nested/evil.xls', '/tmp/evil.xls',
                     '..\\evil.xls'):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    vfr.validate_download(
                        'obstacles',
                        obstacles_zip_bytes([(name, OBSTACLES_XLS)]))


class TestObstacleExport(unittest.TestCase):
    def test_the_obstacle_header_is_twenty_two_columns(self):
        self.assertEqual(len(vfr.OBSTACLE_HEADER), 22)
        self.assertEqual(vfr.OBSTACLE_HEADER[0], 'Designation/Identification')
        self.assertEqual(vfr.OBSTACLE_HEADER[-1], 'Shetland Inset')

    def test_the_header_must_match_exactly(self):
        vfr.check_obstacle_header(list(vfr.OBSTACLE_HEADER))
        changed = list(vfr.OBSTACLE_HEADER)
        changed[4] = 'Height'
        with self.assertRaises(ValueError) as caught:
            vfr.check_obstacle_header(changed)
        self.assertIn('column 5', str(caught.exception))

    def test_a_row_becomes_the_documented_record(self):
        record = vfr.parse_obstacle_row(obstacle_row(), 0)
        self.assertEqual(record['id'], 'UK0000A000F')
        self.assertEqual(record['type'], 'WIND TURBINE')
        self.assertEqual(record['structure'], 'Single')
        self.assertAlmostEqual(record['location']['lat'], 51.06658888888889)
        self.assertAlmostEqual(record['location']['lng'], -3.6193166666666667)
        self.assertEqual(record['elevation_ft'], 977)
        self.assertEqual(record['height_ft'], 351)
        self.assertEqual(record['lighting'], 'Unknown')
        self.assertEqual(record['revision_date'], '2023-09-29')
        self.assertEqual(record['remarks'], 'INVENTED REMARK')
        self.assertEqual(record['charts'], ['Southern', 'Sheet 8'])

    def test_blank_remarks_become_an_empty_string(self):
        record = vfr.parse_obstacle_row(obstacle_row(**{'7': ''}), 0)
        self.assertEqual(record['remarks'], '')

    def test_numeric_remarks_are_stringified_without_a_decimal(self):
        record = vfr.parse_obstacle_row(obstacle_row(**{'7': 13.0}), 0)
        self.assertEqual(record['remarks'], '13')

    def test_the_1904_date_mode_moves_the_date(self):
        record = vfr.parse_obstacle_row(obstacle_row(), 1)
        self.assertEqual(record['revision_date'], '2027-09-30')

    def test_negative_ground_rows_are_kept(self):
        record = vfr.parse_obstacle_row(
            obstacle_row(**{'3': '403 FT', '4': '407 FT'}), 0)
        self.assertEqual(record['elevation_ft'], 403)
        self.assertEqual(record['height_ft'], 407)

    def test_charts_keep_sheet_order_and_ignore_blanks(self):
        record = vfr.parse_obstacle_row(obstacle_row(**{
            '8': '', '9': 'Yes', '18': 'Yes', '21': 'Yes'}), 0)
        self.assertEqual(record['charts'], ['Northern', 'Sheet 8',
                                           'Shetland Inset'])

    def test_malformed_rows_are_reported_and_skipped(self):
        cases = {
            'wrong column count': obstacle_row()[:-1],
            'blank designation': obstacle_row(**{'0': ''}),
            'one-line type': obstacle_row(**{'1': 'WIND TURBINE'}),
            'bad position': obstacle_row(**{'2': '510359.72N'}),
            'bad elevation': obstacle_row(**{'3': '977'}),
            'bad height': obstacle_row(**{'4': 'Unknown FT'}),
            'bad lighting': obstacle_row(**{'5': 'Maybe'}),
            'bad date': obstacle_row(**{'6': 'yesterday'}),
            'bad chart flag': obstacle_row(**{'8': 'yes'}),
        }
        for label, values in cases.items():
            with self.subTest(label=label):
                with self.assertRaises(ValueError):
                    vfr.parse_obstacle_row(values, 0)

    def test_parse_rows_skips_blanks_and_records_failures(self):
        rows = [obstacle_row(), [''] * 22, obstacle_row(**{'3': 'oops'})]
        records, failures = vfr.parse_obstacle_rows(rows, 0)
        self.assertEqual(len(records), 1)
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0]['row'], 4)
        self.assertIn('elevation', failures[0]['reason'])

    def test_a_non_workbook_body_fails_clearly(self):
        with self.assertRaises(ValueError) as caught:
            vfr.read_obstacles_xls(b'not an xls')
        self.assertIn('obstacles', str(caught.exception))


class TestRun(TemporaryCache):
    def run_vfr(self, datasets=vfr.DATASETS, opener=None, sleep=None,
                force=False, dry_run=False, pages=None, **kwargs):
        opener = opener if opener is not None else page_opener()
        sleep = sleep if sleep is not None else FakeSleep()
        result = vfr.run(datasets, cache_root=self.root, opener=opener,
                         sleep=sleep, force=force, dry_run=dry_run,
                         pages=pages, **kwargs)
        return result, opener, sleep

    def test_downloads_every_dataset_one_request_at_a_time(self):
        result, opener, sleep = self.run_vfr()
        self.assertEqual(opener.calls,
                         [VFR_PAGE, VFR_CSV_URL, VRP_PAGE, VRP_ZIP_URL,
                          OBSTACLES_ZIP_URL])
        self.assertEqual(sleep.calls, [2.0, 2.0, 2.0, 2.0])
        self.assertFalse(result['aborted'])
        self.assertEqual(result['failed'], [])
        self.assertEqual([entry['dataset'] for entry in result['fetched']],
                         ['vfr', 'vrp', 'obstacles'])

        vfr_path = self.root / 'vfr-db' / '2026-10-29' / pathlib.Path(
            VFR_CSV_URL).name
        self.assertEqual(vfr_path.read_bytes(),
                         fixture_bytes('vfr_db_sample.csv'))

        vrp_dir = self.root / 'vrp' / '2026-09-03'
        self.assertEqual((vrp_dir / 'EG_VRP_DS_AREA1_FULL_20260903_CSV.zip')
                         .read_bytes(), vrp_zip_bytes())
        self.assertEqual((vrp_dir / VRP_MEMBER).read_bytes(), VRP_CSV)

        obstacles_dir = self.root / 'obstacles' / '2026-11-26'
        zip_path = obstacles_dir / pathlib.Path(OBSTACLES_ZIP_URL).name
        self.assertTrue(zipfile.is_zipfile(zip_path))
        with zipfile.ZipFile(zip_path) as archive:
            self.assertEqual(archive.read(OBSTACLES_MEMBER), OBSTACLES_XLS)
        self.assertEqual((obstacles_dir / OBSTACLES_MEMBER).read_bytes(),
                         OBSTACLES_XLS)

    def test_the_obstacle_manifest_records_its_own_dataset(self):
        self.run_vfr(datasets=('obstacles',))
        manifest_path = (self.root / 'obstacles' / '2026-11-26' /
                         'manifest.json')
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        body = (manifest_path.parent / pathlib.Path(OBSTACLES_ZIP_URL).name
                ).read_bytes()
        self.assertEqual(manifest['dataset'], 'obstacles')
        self.assertEqual(manifest['url'], OBSTACLES_ZIP_URL)
        self.assertEqual(manifest['sha256'], hashlib.sha256(body).hexdigest())
        self.assertEqual(manifest['extracted'],
                         str(self.root / 'obstacles' / '2026-11-26' /
                             OBSTACLES_MEMBER))

    def test_the_manifest_records_url_size_hash_and_fetch_time(self):
        result, _, _ = self.run_vfr(datasets=('vfr',))
        manifest_path = self.root / 'vfr-db' / '2026-10-29' / 'manifest.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        body = fixture_bytes('vfr_db_sample.csv')
        self.assertEqual(manifest['url'], VFR_CSV_URL)
        self.assertEqual(manifest['bytes'], len(body))
        self.assertEqual(manifest['sha256'], hashlib.sha256(body).hexdigest())
        self.assertEqual(manifest['file'], pathlib.Path(VFR_CSV_URL).name)
        self.assertEqual(manifest['dataset'], 'vfr')
        self.assertEqual(manifest['date'], '2026-10-29')
        fetched_at = datetime.datetime.fromisoformat(manifest['fetch_time'])
        self.assertIsNotNone(fetched_at.tzinfo)
        self.assertEqual(result['fetched'][0]['sha256'], manifest['sha256'])

    def test_a_second_run_uses_the_cache_and_requests_only_the_pages(self):
        self.run_vfr()
        opener = page_opener()
        sleep = FakeSleep()
        result, opener, sleep = self.run_vfr(opener=opener, sleep=sleep)
        self.assertEqual(opener.calls, [VFR_PAGE, VRP_PAGE])
        self.assertEqual(sleep.calls, [2.0])
        self.assertEqual(result['fetched'], [])
        self.assertEqual([entry['dataset'] for entry in result['cached']],
                         ['vfr', 'vrp', 'obstacles'])

    def test_a_cache_file_with_a_different_hash_is_refetched(self):
        self.run_vfr()
        cached = (self.root / 'vfr-db' / '2026-10-29' /
                  pathlib.Path(VFR_CSV_URL).name)
        cached.write_bytes(b'corrupted\n')
        opener = page_opener()
        result, opener, _ = self.run_vfr(opener=opener, sleep=FakeSleep())
        self.assertIn(VFR_CSV_URL, opener.calls)
        self.assertEqual([entry['dataset'] for entry in result['fetched']],
                         ['vfr'])
        self.assertNotIn('vfr', [entry['dataset'] for entry in result['cached']])

    def test_force_refetches_every_dataset(self):
        self.run_vfr()
        opener = page_opener()
        result, opener, _ = self.run_vfr(opener=opener, sleep=FakeSleep(),
                                         force=True)
        self.assertEqual(opener.calls,
                         [VFR_PAGE, VFR_CSV_URL, VRP_PAGE, VRP_ZIP_URL,
                          OBSTACLES_ZIP_URL])
        self.assertEqual(len(result['fetched']), 3)
        self.assertEqual(result['cached'], [])

    def test_a_403_on_a_download_aborts_and_skips_the_rest(self):
        opener = page_opener({VFR_CSV_URL: (403, b'')})
        result, opener, _ = self.run_vfr(opener=opener, sleep=FakeSleep())
        self.assertTrue(result['aborted'])
        self.assertEqual(result['abort_reason'], 'http_403')
        self.assertEqual(opener.calls, [VFR_PAGE, VFR_CSV_URL])
        self.assertEqual(result['failed'][0]['status'], 403)
        self.assertEqual(result['not_attempted'], ['vrp', 'obstacles'])
        self.assertFalse((self.root / 'vfr-db').exists())
        self.assertFalse((self.root / 'vrp').exists())
        self.assertFalse((self.root / 'obstacles').exists())

    def test_a_429_on_an_index_page_aborts_before_any_download(self):
        opener = page_opener({VRP_PAGE: (429, b'')})
        result, opener, _ = self.run_vfr(opener=opener, sleep=FakeSleep())
        self.assertTrue(result['aborted'])
        self.assertEqual(result['abort_reason'], 'http_429')
        self.assertEqual(opener.calls, [VFR_PAGE, VFR_CSV_URL, VRP_PAGE])
        self.assertEqual([entry['dataset'] for entry in result['failed']],
                         ['vrp'])
        self.assertEqual(result['not_attempted'], ['obstacles'])

    def test_a_server_error_is_not_retried_and_does_not_abort(self):
        opener = page_opener({VFR_CSV_URL: (500, b'')})
        result, opener, _ = self.run_vfr(opener=opener, sleep=FakeSleep())
        self.assertEqual(opener.calls,
                         [VFR_PAGE, VFR_CSV_URL, VRP_PAGE, VRP_ZIP_URL,
                          OBSTACLES_ZIP_URL])
        self.assertFalse(result['aborted'])
        self.assertEqual([entry['dataset'] for entry in result['failed']],
                         ['vfr'])
        self.assertEqual(result['failed'][0]['status'], 500)
        self.assertEqual([entry['dataset'] for entry in result['fetched']],
                         ['vrp', 'obstacles'])

    def test_failed_validation_keeps_the_previous_good_cache(self):
        self.run_vfr()
        vfr_path = (self.root / 'vfr-db' / '2026-10-29' /
                    pathlib.Path(VFR_CSV_URL).name)
        manifest_path = vfr_path.with_name('manifest.json')
        before = vfr_path.read_bytes()
        before_manifest = manifest_path.read_bytes()

        opener = page_opener({
            VFR_CSV_URL: (200, b'<!DOCTYPE html><html><body>oops</body></html>')})
        result, _, _ = self.run_vfr(opener=opener, sleep=FakeSleep(),
                                    force=True)
        self.assertEqual([entry['dataset'] for entry in result['failed']],
                         ['vfr'])
        self.assertEqual(vfr_path.read_bytes(), before)
        self.assertEqual(manifest_path.read_bytes(), before_manifest)

    def test_failed_validation_on_a_fresh_cache_writes_nothing(self):
        opener = page_opener({VFR_CSV_URL: (200, b'<html>not a csv</html>')})
        result, _, _ = self.run_vfr(datasets=('vfr',), opener=opener,
                                    sleep=FakeSleep())
        self.assertEqual([entry['dataset'] for entry in result['failed']],
                         ['vfr'])
        self.assertFalse((self.root / 'vfr-db').exists())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_dry_run_requests_only_the_pages_and_writes_nothing(self):
        result, opener, sleep = self.run_vfr(dry_run=True)
        self.assertEqual(opener.calls, [VFR_PAGE, VRP_PAGE])
        self.assertEqual(sleep.calls, [2.0])
        self.assertEqual(list(self.root.iterdir()), [])
        planned = {entry['dataset']: entry for entry in result['planned']}
        self.assertEqual(planned['vfr']['url'], VFR_CSV_URL)
        self.assertEqual(planned['vfr']['date'], '2026-10-29')
        self.assertEqual(planned['vrp']['date'], '2026-09-03')
        self.assertEqual(planned['obstacles']['url'], OBSTACLES_ZIP_URL)
        self.assertEqual(planned['obstacles']['date'], '2026-11-26')
        self.assertFalse(planned['vfr']['cached'])

    def test_dry_run_reports_what_is_already_cached(self):
        self.run_vfr()
        result, opener, _ = self.run_vfr(dry_run=True)
        self.assertEqual(opener.calls, [VFR_PAGE, VRP_PAGE])
        self.assertTrue(all(entry['cached'] for entry in result['planned']))
        self.assertEqual(result['planned'][0]['path'],
                         str(self.root / 'vfr-db' / '2026-10-29' /
                             pathlib.Path(VFR_CSV_URL).name))

    def test_dry_run_with_force_plans_a_refetch_of_cached_files(self):
        self.run_vfr()
        result, _, _ = self.run_vfr(dry_run=True, force=True)
        self.assertFalse(any(entry['cached'] for entry in result['planned']))

    def test_only_the_vrp_dataset_never_requests_the_vfr_page(self):
        result, opener, _ = self.run_vfr(datasets=('vrp',))
        self.assertEqual(opener.calls, [VRP_PAGE, VRP_ZIP_URL])
        self.assertTrue((self.root / 'vrp' / '2026-09-03').is_dir())
        self.assertFalse((self.root / 'vfr-db').exists())

    def test_a_connection_error_is_recorded_as_a_failure(self):
        opener = page_opener({
            VFR_CSV_URL: urllib.error.URLError('no route to host')})
        result, _, _ = self.run_vfr(datasets=('vfr',), opener=opener,
                                    sleep=FakeSleep())
        failure = result['failed'][0]
        self.assertEqual(failure['status'], None)
        self.assertIn('no route', failure['error'])


class TestVfrExport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = fixture_text('vfr_db_sample.csv')
        cls.sites, cls.failures = vfr.parse_vfr_csv(cls.text, '2026-10-29')
        cls.by_name = {site['name']: site for site in cls.sites}

    def test_every_fixture_data_row_is_exported_sorted(self):
        self.assertEqual(self.failures, [])
        self.assertEqual([site['name'] for site in self.sites],
                         ['ALPHA FARM STRIP', 'BRAVO HELIPAD', 'CHARLIE NAVAID',
                          'DELTA AIRFIELD', 'ECHO NDB'])
        self.assertTrue(all(site['source'] == 'NATS VFR database 2026-10-29'
                            for site in self.sites))

    def test_blank_optional_fields_are_null(self):
        site = self.by_name['ALPHA FARM STRIP']
        self.assertEqual(site['icao'], None)
        self.assertEqual(site['type'], 'AD')
        self.assertEqual(site['status'], 'ACTIVE')
        self.assertAlmostEqual(site['location']['lat'], 51.75333333333333)
        self.assertAlmostEqual(site['location']['lng'], -0.7225)
        self.assertEqual(site['elevation_ft'], 240)
        self.assertEqual(site['ident'], None)
        self.assertEqual(site['remarks'], 'Invented row')
        self.assertEqual(site['civ_mil'], 'CIVIL')
        self.assertEqual(site['frequency_published'], '')
        self.assertEqual(site['frequency_mhz'], None)
        self.assertEqual(site['frequency_khz'], None)
        self.assertEqual(site['charts'], ['SENG'])
        self.assertEqual(site['panels'], [1])
        self.assertEqual(site['london_heli'], False)

    def test_name_is_trimmed_only_and_status_blank_is_null(self):
        site = self.by_name['DELTA AIRFIELD']
        self.assertEqual(site['icao'], 'EGDZ')
        self.assertEqual(site['status'], None)
        self.assertEqual(site['remarks'], 'Inverted  row with  spacing')
        self.assertEqual(site['civ_mil'], 'MILITARY/CIVIL')
        self.assertEqual(site['elevation_ft'], -1)
        self.assertEqual(site['frequency_published'], '135.13')
        self.assertEqual(site['frequency_mhz'], '135.130')
        self.assertEqual(site['frequency_khz'], None)
        self.assertEqual(site['charts'], ['NENG', 'SCOT'])
        self.assertEqual(site['panels'], [2, 8])
        self.assertEqual(site['london_heli'], True)

    def test_nav_frequencies_are_mhz_or_khz_by_unit(self):
        charlie = self.by_name['CHARLIE NAVAID']
        self.assertEqual(charlie['frequency_mhz'], '112.500')
        self.assertEqual(charlie['frequency_khz'], None)
        echo = self.by_name['ECHO NDB']
        self.assertEqual(echo['frequency_published'], '386')
        self.assertEqual(echo['frequency_mhz'], None)
        self.assertEqual(echo['frequency_khz'], 386)

    def test_nav_frequency_range_accepts_only_mhz_and_integer_khz(self):
        rows = fixture_csv_rows('vfr_db_sample.csv')
        cases = [
            ('112.500', '112.500', None, False),
            ('386', None, 386, False),
            ('121', None, None, True),
            ('110', '110.000', None, False),
            ('111', '111.000', None, False),
            ('1800', None, None, True),
            ('100', None, None, True),
            ('', None, None, False),
        ]
        for printed, mhz, khz, reported in cases:
            with self.subTest(printed=printed):
                row = list(rows[1])
                row[0] = 'INVENTED NAV'
                row[6] = 'NAV'
                row[53] = printed
                sites, failures = vfr.parse_vfr_csv(
                    rows_to_csv([rows[0], row]), '2026-10-29')
                self.assertEqual(len(sites), 1)
                site = sites[0]
                self.assertEqual(site['frequency_published'], printed)
                self.assertEqual(site['frequency_mhz'], mhz)
                self.assertEqual(site['frequency_khz'], khz)
                self.assertEqual(len(failures), 1 if reported else 0)
                if reported:
                    self.assertIn('frequency', failures[0]['reason'].lower())

    def test_a_non_nav_frequency_keeps_the_vhf_rule(self):
        rows = fixture_csv_rows('vfr_db_sample.csv')
        row = list(rows[1])
        row[0] = 'INVENTED AD'
        row[6] = 'AD'
        row[53] = '121.500'
        sites, failures = vfr.parse_vfr_csv(
            rows_to_csv([rows[0], row]), '2026-10-29')
        self.assertEqual(len(sites), 1)
        self.assertEqual(sites[0]['frequency_published'], '121.500')
        self.assertEqual(sites[0]['frequency_mhz'], '121.500')
        self.assertEqual(sites[0]['frequency_khz'], None)
        self.assertEqual(failures, [])

    def invented_site(self, site_type, printed):
        """One invented data row built from the fixture header and row 1."""
        rows = fixture_csv_rows('vfr_db_sample.csv')
        row = list(rows[1])
        row[0] = f'INVENTED {site_type}'
        row[6] = site_type
        row[53] = printed
        sites, failures = vfr.parse_vfr_csv(
            rows_to_csv([rows[0], row]), '2026-10-29')
        self.assertEqual(len(sites), 1)
        return sites[0], failures

    def test_nav_frequency_type_is_nav_or_radio(self):
        cases = [
            ('112.500', '112.500', None, 'nav'),
            ('124.28', '124.280', None, 'radio'),
            ('120.905', '120.905', None, 'radio'),
        ]
        for printed, mhz, khz, frequency_type in cases:
            with self.subTest(printed=printed):
                site, failures = self.invented_site('NAV', printed)
                self.assertEqual(site['frequency_published'], printed)
                self.assertEqual(site['frequency_mhz'], mhz)
                self.assertEqual(site['frequency_khz'], khz)
                self.assertEqual(site['frequency_type'], frequency_type)
                self.assertEqual(failures, [])

    def test_nav_integer_frequencies_are_khz_or_the_bare_110_111_mhz(self):
        cases = [
            ('386', None, 386),
            ('110', '110.000', None),
            ('111', '111.000', None),
        ]
        for printed, mhz, khz in cases:
            with self.subTest(printed=printed):
                site, failures = self.invented_site('NAV', printed)
                self.assertEqual(site['frequency_published'], printed)
                self.assertEqual(site['frequency_mhz'], mhz)
                self.assertEqual(site['frequency_khz'], khz)
                self.assertEqual(site['frequency_type'], 'nav')
                self.assertEqual(failures, [])

    def test_unclassifiable_nav_frequencies_are_null_and_reported(self):
        for printed in ('121', '1800', '100', 'abc', '112.5 / 386'):
            with self.subTest(printed=printed):
                site, failures = self.invented_site('NAV', printed)
                self.assertEqual(site['frequency_published'], printed)
                self.assertEqual(site['frequency_mhz'], None)
                self.assertEqual(site['frequency_khz'], None)
                self.assertEqual(site['frequency_type'], None)
                self.assertEqual(len(failures), 1)
                self.assertIn('frequenc', failures[0]['reason'].lower())

    def test_blank_nav_frequency_is_null_without_a_report(self):
        site, failures = self.invented_site('NAV', '')
        self.assertEqual(site['frequency_published'], '')
        self.assertEqual(site['frequency_mhz'], None)
        self.assertEqual(site['frequency_khz'], None)
        self.assertEqual(site['frequency_type'], None)
        self.assertEqual(failures, [])

    def test_woodvale_row_546_nav_frequency_121_reason_is_pinned(self):
        rows = fixture_csv_rows('vfr_db_sample.csv')
        woodvale = list(rows[1])
        woodvale[0] = 'Woodvale'
        woodvale[6] = 'NAV'
        woodvale[53] = '121'
        sites, failures = vfr.parse_vfr_csv(
            rows_to_csv([rows[0], woodvale]), '2026-10-29')
        self.assertEqual(len(sites), 1)
        self.assertEqual(sites[0]['frequency_published'], '121')
        self.assertIsNone(sites[0]['frequency_mhz'])
        self.assertIsNone(sites[0]['frequency_khz'])
        self.assertIsNone(sites[0]['frequency_type'])
        self.assertEqual(failures, [{
            'row': 2,
            'name': 'Woodvale',
            'reason': (
                "frequency '121' is not an unambiguous MHz or NAV kHz "
                'value'),
        }])

    def test_non_nav_frequency_type_follows_the_band(self):
        cases = [
            ('135.130', '135.130', 'radio'),
            ('112.500', '112.500', 'nav'),
        ]
        for printed, mhz, frequency_type in cases:
            with self.subTest(printed=printed):
                site, failures = self.invented_site('AD', printed)
                self.assertEqual(site['frequency_published'], printed)
                self.assertEqual(site['frequency_mhz'], mhz)
                self.assertEqual(site['frequency_khz'], None)
                self.assertEqual(site['frequency_type'], frequency_type)
                self.assertEqual(failures, [])

    def test_non_nav_frequency_outside_the_vhf_band_stays_null(self):
        site, failures = self.invented_site('AD', '140.000')
        self.assertEqual(site['frequency_published'], '140.000')
        self.assertEqual(site['frequency_mhz'], None)
        self.assertEqual(site['frequency_khz'], None)
        self.assertEqual(site['frequency_type'], None)
        self.assertEqual(len(failures), 1)
        self.assertIn('frequency', failures[0]['reason'].lower())

    def test_every_record_has_a_frequency_type_after_frequency_khz(self):
        for site in self.sites:
            keys = list(site)
            self.assertIn('frequency_type', site)
            self.assertEqual(keys.index('frequency_type'),
                             keys.index('frequency_khz') + 1)
            self.assertIn(site['frequency_type'], ('nav', 'radio', None))

    def test_an_ambiguous_frequency_is_null_and_reported(self):
        rows = fixture_csv_rows('vfr_db_sample.csv')
        bad = list(rows[1])
        bad[0] = 'BAD FREQUENCY'
        bad[53] = '386'  # AD frequencies are VHF MHz; 386 is not a VHF value.
        sites, failures = vfr.parse_vfr_csv(
            rows_to_csv([rows[0], bad]), '2026-10-29')
        self.assertEqual(len(sites), 1)
        self.assertEqual(sites[0]['frequency_published'], '386')
        self.assertEqual(sites[0]['frequency_mhz'], None)
        self.assertEqual(sites[0]['frequency_khz'], None)
        self.assertEqual(len(failures), 1)
        self.assertIn('frequency', failures[0]['reason'].lower())

    def test_multiple_frequencies_in_one_cell_are_null_and_reported(self):
        rows = fixture_csv_rows('vfr_db_sample.csv')
        bad = list(rows[1])
        bad[0] = 'TWO FREQUENCIES'
        bad[6] = 'AD'
        bad[53] = '123.450/129.900'
        sites, failures = vfr.parse_vfr_csv(
            rows_to_csv([rows[0], bad]), '2026-10-29')
        self.assertEqual(sites[0]['frequency_published'], '123.450/129.900')
        self.assertEqual(sites[0]['frequency_mhz'], None)
        self.assertEqual(sites[0]['frequency_khz'], None)
        self.assertEqual(len(failures), 1)
        self.assertIn('multiple', failures[0]['reason'].lower())

    def test_duplicate_names_are_not_merged_and_sort_by_lat_lon(self):
        rows = fixture_csv_rows('vfr_db_sample.csv')
        first = list(rows[1])
        first[0] = 'DUPLICATE SITE'
        second = list(first)
        second[10] = '514513.00N'
        second[11] = '0004322.00W'
        sites, _ = vfr.parse_vfr_csv(
            rows_to_csv([rows[0], second, first]), '2026-10-29')
        self.assertEqual([site['name'] for site in sites],
                         ['DUPLICATE SITE', 'DUPLICATE SITE'])
        self.assertLess(sites[0]['location']['lat'],
                        sites[1]['location']['lat'])


VRP_MULTI = (
    'VRP name,Latitude,Longitude,Associated Aerodrome,ICAO Code,Valid From\n'
    'ALPHA JUNCTION,510000N,0010000W,ALPHA FARM,EGZZ,01/10/2025\n'
    'ALPHA JUNCTION,510000N,0010000W,BRAVO STRIP,EGYY,02/10/2025\n'
    'ALPHA JUNCTION,510001N,0010000W,CHARLIE STRIP,EGXX,03/10/2025\n'
    'BRAVO BRIDGE,520000N,0020000W,BRAVO STRIP,,01/10/2025\n'
    'GUERNSEY POINT,493000.7091N,0023000.4361W,"GUERNSEY, JERSEY",'
    '"EGJB, EGJJ",04/09/2025\n')


class TestVrpExport(unittest.TestCase):
    def test_vrps_are_sorted_and_only_identical_name_and_coordinates_merge(self):
        vrps, failures = vfr.parse_vrp_csv(VRP_MULTI, '2026-09-03')
        self.assertEqual(failures, [])
        self.assertEqual([vrp['name'] for vrp in vrps],
                         ['ALPHA JUNCTION', 'ALPHA JUNCTION', 'BRAVO BRIDGE',
                          'GUERNSEY POINT'])
        merged, separate = vrps[0], vrps[1]
        self.assertNotEqual(merged['location'], separate['location'])
        self.assertEqual([aerodrome['name']
                          for aerodrome in merged['aerodromes']],
                         ['ALPHA FARM', 'BRAVO STRIP'])
        self.assertEqual([aerodrome['valid_from']
                          for aerodrome in merged['aerodromes']],
                         ['01/10/2025', '02/10/2025'])
        self.assertEqual(separate['location']['lat'], 51.000277777777775)
        self.assertTrue(all(vrp['source'] == 'NATS VRP dataset 2026-09-03'
                            for vrp in vrps))

    def test_split_aerodromes_and_icaos_stay_aligned(self):
        vrps, _ = vfr.parse_vrp_csv(VRP_MULTI, '2026-09-03')
        guernsey = [vrp for vrp in vrps
                    if vrp['name'] == 'GUERNSEY POINT'][0]
        self.assertEqual(guernsey['aerodromes'], [
            {'name': 'GUERNSEY', 'icao': 'EGJB', 'valid_from': '04/09/2025'},
            {'name': 'JERSEY', 'icao': 'EGJJ', 'valid_from': '04/09/2025'},
        ])
        bravo = [vrp for vrp in vrps if vrp['name'] == 'BRAVO BRIDGE'][0]
        self.assertEqual(bravo['aerodromes'],
                         [{'name': 'BRAVO STRIP', 'icao': None,
                           'valid_from': '01/10/2025'}])


class TestCachedDatasets(TemporaryCache):
    def write_vfr_cache(self, date='2026-10-29', body=None):
        directory = self.root / 'vfr-db' / date
        directory.mkdir(parents=True)
        body = fixture_bytes('vfr_db_sample.csv') if body is None else body
        name = f'VFR-Database-Test-{date}.csv'
        (directory / name).write_bytes(body)
        (directory / 'manifest.json').write_text(json.dumps({
            'dataset': 'vfr',
            'date': date,
            'url': 'https://nats-uk.ead-it.com/' + name,
            'file': name,
            'sha256': hashlib.sha256(body).hexdigest(),
        }), encoding='utf-8')
        return directory

    def write_vrp_cache(self, date='2026-09-03', body=None):
        directory = self.root / 'vrp' / date
        directory.mkdir(parents=True)
        body = vrp_zip_bytes() if body is None else body
        name = 'EG_VRP_DS_AREA1_FULL_20260903_CSV.zip'
        (directory / name).write_bytes(body)
        (directory / 'manifest.json').write_text(json.dumps({
            'dataset': 'vrp',
            'date': date,
            'url': 'https://nats-uk.ead-it.com/' + name,
            'file': name,
            'sha256': hashlib.sha256(body).hexdigest(),
        }), encoding='utf-8')
        return directory

    def write_obstacles_cache(self, date='2026-11-26'):
        directory = self.root / 'obstacles' / date
        directory.mkdir(parents=True)
        body = obstacles_zip_bytes()
        name = f'VFR_Obstacles_{date.replace("-", "_")}_XLS.zip'
        (directory / name).write_bytes(body)
        (directory / 'manifest.json').write_text(json.dumps({
            'dataset': 'obstacles',
            'date': date,
            'url': VFR_PAGE + name,
            'file': name,
            'sha256': hashlib.sha256(body).hexdigest(),
        }), encoding='utf-8')
        return directory

    def test_loads_the_cached_csv_and_extracts_the_vrp_member(self):
        self.write_vfr_cache()
        self.write_vrp_cache()
        self.write_obstacles_cache()
        vfr_data = vfr.load_cached_dataset('vfr', self.root)
        self.assertEqual(vfr_data['date'], '2026-10-29')
        self.assertEqual(vfr_data['text'], fixture_text('vfr_db_sample.csv'))
        vrp_data = vfr.load_cached_dataset('vrp', self.root)
        self.assertEqual(vrp_data['date'], '2026-09-03')
        self.assertEqual(vrp_data['text'], VRP_CSV.decode())
        obstacles_data = vfr.load_cached_dataset('obstacles', self.root)
        self.assertEqual(obstacles_data['date'], '2026-11-26')
        self.assertIsNone(obstacles_data['text'])
        self.assertEqual(obstacles_data['content'], OBSTACLES_XLS)

    def test_the_newest_cache_with_a_matching_hash_wins(self):
        self.write_vfr_cache('2026-10-29')
        newer = self.write_vfr_cache('2026-11-01')
        cached = newer / 'VFR-Database-Test-2026-11-01.csv'
        cached.write_bytes(b'tampered\n')
        data = vfr.load_cached_dataset('vfr', self.root)
        self.assertEqual(data['date'], '2026-10-29')

    def test_a_missing_cache_raises(self):
        with self.assertRaises(FileNotFoundError):
            vfr.load_cached_dataset('vfr', self.root)


class TestExportAllWithVfr(TemporaryCache):
    def make_pages(self, date='2026-11-26'):
        pages = self.root / date
        pages.mkdir(parents=True)
        for name in ('EG-ENR-2.1.html', 'EG-ENR-4.1.html',
                     'EG-ENR-5.1.html'):
            os.symlink(FIXTURES / name, pages / name)
        return pages

    def add_caches(self):
        TestCachedDatasets.write_vfr_cache(self)
        TestCachedDatasets.write_vrp_cache(self)
        TestCachedDatasets.write_obstacles_cache(self)

    def test_date_export_adds_every_vfr_file_and_prints_the_dates_used(self):
        self.make_pages()
        self.add_caches()
        out = self.root / 'out'
        record = vfr.parse_obstacle_row(obstacle_row(), 0)
        output = io.StringIO()
        with unittest.mock.patch.object(
                vfr, 'read_obstacles_xls', return_value=([record], [])):
            with contextlib.redirect_stdout(output):
                result = run_export_all(out_dir=out, date='2026-11-26',
                                        cache_root=self.root)
                export_all_main(out_dir=out, date='2026-11-26',
                                cache_root=self.root)
        self.assertEqual(result['vfr_date'], '2026-10-29')
        self.assertEqual(result['vrp_date'], '2026-09-03')
        self.assertEqual(result['obstacles_date'], '2026-11-26')
        self.assertEqual(len(result['vfr_sites']), 5)
        self.assertEqual(len(result['vrps']), 2)
        self.assertEqual(len(result['obstacles']), 1)
        self.assertEqual(result['vfr_failures'], [])
        self.assertEqual(result['vrp_failures'], [])
        self.assertEqual(result['obstacle_failures'], [])
        for filename in ('vfr_sites.json', 'vrps.json', 'obstacles.json',
                         'obstacles-meta.json'):
            self.assertTrue((out / filename).is_file(), filename)
        self.assertEqual(
            json.loads((out / 'obstacles.json').read_text(encoding='utf-8')),
            [record])
        meta = json.loads(
            (out / 'obstacles-meta.json').read_text(encoding='utf-8'))
        self.assertEqual(meta['effective_date'], '2026-11-26')
        self.assertEqual(meta['row_count'], 1)
        self.assertEqual(meta['source_url'],
                         VFR_PAGE + 'VFR_Obstacles_2026_11_26_XLS.zip')
        cached_zip = (self.root / 'obstacles' / '2026-11-26' /
                      pathlib.Path(OBSTACLES_ZIP_URL).name)
        self.assertEqual(meta['sha256'],
                         hashlib.sha256(cached_zip.read_bytes()).hexdigest())
        self.assertIsNotNone(
            datetime.datetime.fromisoformat(meta['generated_at']).tzinfo)
        text = output.getvalue()
        self.assertIn('2026-10-29', text)
        self.assertIn('2026-09-03', text)
        self.assertIn('2026-11-26', text)

    def test_hospital_aerial_site_and_vfr_heli_get_shared_dedupe_key(self):
        pages = self.make_pages()
        self.add_caches()
        osp = (
            '<html><body><div id="ENR-5.5"><table><thead>'
            '<tr><th>Designation<br/>Lateral limits</th>'
            '<th>Vertical Limits</th><th>Operator/User<br/>Tel No</th>'
            '<th>Remarks<br/>Activity times</th></tr>'
            '<tr><th>1</th><th>2</th><th>3</th><th>4</th></tr></thead><tbody>'
            '<tr row_id="1"><td><p>'
            '<span class="SD">BRAVO HOSPITAL HELICOPTER LANDING SITE</span>'
            '<span class="sdParams" style="display: none;">'
            'TAIRSPACE;TXT_NAME;1</span></p><p>'
            '<span class="SD">554321N</span>'
            '<span class="sdParams" style="display: none;">'
            'TAIRSPACE_VERTEX;GEO_LAT;1</span> '
            '<span class="SD">0021234W</span>'
            '<span class="sdParams" style="display: none;">'
            'TAIRSPACE_VERTEX;GEO_LONG;1</span></p></td><td><p>Upper limit: '
            '<span class="SD">-</span><span class="sdParams" '
            'style="display: none;">TAIRSPACE_VOLUME;VAL_DIST_VER_UPPER;1'
            '</span></p><p>Lower limit: <span class="SD">-</span>'
            '<span class="sdParams" style="display: none;">'
            'TAIRSPACE_VOLUME;VAL_DIST_VER_LOWER;1</span></p></td>'
            '<td><p>-</p></td><td><p/></td></tr>'
            '</tbody></table></div></body></html>'
        )
        (pages / 'EG-ENR-5.5.html').write_text(osp, encoding='utf-8')
        out = self.root / 'out'
        record = vfr.parse_obstacle_row(obstacle_row(), 0)
        with unittest.mock.patch.object(
                vfr, 'read_obstacles_xls', return_value=([record], [])):
            with contextlib.redirect_stdout(io.StringIO()):
                result = run_export_all(out_dir=out, date='2026-11-26',
                                        cache_root=self.root)
        aerial = json.loads(
            (out / 'aerial_sites.json').read_text(encoding='utf-8'))
        sites = json.loads(
            (out / 'vfr_sites.json').read_text(encoding='utf-8'))
        key = aerial[0]['dedupe_key']
        bravo = next(site for site in sites if site['name'] == 'BRAVO HELIPAD')
        self.assertEqual(bravo['dedupe_key'], key)
        self.assertEqual(result['aerial_sites'][0]['dedupe_key'], key)
        self.assertEqual(
            next(site for site in result['vfr_sites']
                 if site['name'] == 'BRAVO HELIPAD')['dedupe_key'], key)
        self.assertEqual(len(aerial), 1)
        self.assertEqual(len(sites), 5)

    def test_missing_cache_is_reported_but_other_exports_still_run(self):
        self.make_pages()
        out = self.root / 'out'
        result = run_export_all(out_dir=out, date='2026-11-26',
                                cache_root=self.root)
        self.assertIsNotNone(result['vfr_error'])
        self.assertIsNotNone(result['vrp_error'])
        self.assertIsNotNone(result['obstacles_error'])
        self.assertIsNone(result['vfr_date'])
        self.assertIsNone(result['obstacles_date'])
        self.assertFalse((out / 'vfr_sites.json').exists())
        self.assertFalse((out / 'vrps.json').exists())
        self.assertFalse((out / 'obstacles.json').exists())
        self.assertFalse((out / 'obstacles-meta.json').exists())
        self.assertTrue((out / 'ctas.json').is_file())

    def test_a_missing_cache_makes_the_cli_exit_one(self):
        self.make_pages()
        out = self.root / 'out'
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            code = export_all_cli([
                '--date', '2026-11-26', '--cache-root', str(self.root),
                '--out-dir', str(out)])
        self.assertEqual(code, 1)

    def test_each_dataset_failure_is_counted_and_printed(self):
        self.make_pages()
        TestCachedDatasets.write_vfr_cache(
            self, body=fixture_bytes('vfr_db_sample.csv') + b'BROKEN SITE\n')
        TestCachedDatasets.write_vrp_cache(self, body=vrp_zip_bytes([
            (VRP_MEMBER, VRP_CSV + b'BROKEN VRP\n')]))
        TestCachedDatasets.write_obstacles_cache(self)
        obstacle_failure = {
            'row': 2,
            'name': 'INVENTED MAST',
            'reason': 'height is not a number',
        }
        output = io.StringIO()
        error = io.StringIO()
        with unittest.mock.patch.object(
                vfr, 'read_obstacles_xls',
                return_value=([], [obstacle_failure])):
            with contextlib.redirect_stdout(output), \
                    contextlib.redirect_stderr(error):
                export_all_main(out_dir=self.root / 'out', date='2026-11-26',
                                cache_root=self.root)
        text = output.getvalue()
        details = error.getvalue()
        self.assertIn('vfr failures: 1', text)
        self.assertIn('vrp failures: 1', text)
        self.assertIn('obstacle failures: 1', text)
        self.assertIn(
            'skipped BROKEN SITE (row 7): expected 70 columns, found 1',
            details)
        self.assertIn(
            'skipped BROKEN VRP (row 4): expected 6 columns, found 1',
            details)
        self.assertIn(
            'skipped INVENTED MAST (row 2): height is not a number',
            details)

    def test_no_dataset_failures_prints_zero_for_each(self):
        self.make_pages()
        self.add_caches()
        output = io.StringIO()
        error = io.StringIO()
        with unittest.mock.patch.object(
                vfr, 'read_obstacles_xls', return_value=([], [])):
            with contextlib.redirect_stdout(output), \
                    contextlib.redirect_stderr(error):
                export_all_main(out_dir=self.root / 'out',
                                date='2026-11-26', cache_root=self.root)
        text = output.getvalue()
        self.assertIn('vfr failures: 0', text)
        self.assertIn('vrp failures: 0', text)
        self.assertIn('obstacle failures: 0', text)
        for name in ('BROKEN', 'INVENTED'):
            self.assertNotIn(name, error.getvalue())

    def test_a_missing_cache_prints_no_failure_count(self):
        self.make_pages()
        output = io.StringIO()
        error = io.StringIO()
        with contextlib.redirect_stdout(output), \
                contextlib.redirect_stderr(error):
            export_all_main(out_dir=self.root / 'out', date='2026-11-26',
                            cache_root=self.root)
        text = output.getvalue()
        self.assertNotIn('vfr failures', text)
        self.assertNotIn('vrp failures', text)
        self.assertNotIn('obstacle failures', text)
        self.assertIn('warning: vfr:', error.getvalue())


class TestCli(TemporaryCache):
    def setUp(self):
        super().setUp()
        self.cli = fetch_vfr

    def run_cli(self, argv, opener=None):
        opener = opener if opener is not None else page_opener()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = self.cli.main(
                argv + ['--cache-root', str(self.root)],
                opener=opener, sleep=FakeSleep())
        return status, out.getvalue(), opener

    def test_dry_run_prints_urls_and_dates_without_writing(self):
        status, output, opener = self.run_cli(['--dry-run'])
        self.assertEqual(status, 0)
        self.assertEqual(opener.calls, [VFR_PAGE, VRP_PAGE])
        self.assertIn(VFR_CSV_URL, output)
        self.assertIn('2026-10-29', output)
        self.assertIn(VRP_ZIP_URL, output)
        self.assertIn('2026-09-03', output)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_only_vfr_requests_only_the_vfr_page(self):
        status, output, opener = self.run_cli(['--only', 'vfr'])
        self.assertEqual(status, 0)
        self.assertEqual(opener.calls, [VFR_PAGE, VFR_CSV_URL])
        self.assertIn('vfr: fetched', output)
        self.assertNotIn('vrp:', output)

    def test_only_obstacles_requests_only_the_obstacle_zip(self):
        status, output, opener = self.run_cli(['--only', 'obstacles'])
        self.assertEqual(status, 0)
        self.assertEqual(opener.calls, [VFR_PAGE, OBSTACLES_ZIP_URL])
        self.assertIn('obstacles: fetched', output)
        self.assertNotIn('vfr:', output)

    def test_a_403_gives_exit_two(self):
        opener = page_opener({VFR_CSV_URL: (403, b'')})
        status, output, _ = self.run_cli([], opener=opener)
        self.assertEqual(status, 2)
        self.assertIn('abort', output.lower())

    def test_a_dry_run_page_failure_gives_exit_one(self):
        opener = page_opener({VRP_PAGE: (500, b'')})
        status, output, _ = self.run_cli(['--dry-run'], opener=opener)
        self.assertEqual(status, 1)
        self.assertIn('failed: 1', output)

    def test_a_failed_validation_gives_exit_one(self):
        opener = page_opener({VFR_CSV_URL: (200, b'<html>oops</html>')})
        status, output, _ = self.run_cli([], opener=opener)
        self.assertEqual(status, 1)
        self.assertIn('failed: 1', output)

    def test_delay_below_one_second_is_a_bad_argument(self):
        with contextlib.redirect_stderr(io.StringIO()):
            status, output, opener = self.run_cli(['--delay', '0.5'])
        self.assertEqual(status, 2)
        self.assertEqual(opener.calls, [])

    def test_an_unknown_only_value_is_a_bad_argument(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                self.cli.main(['--only', 'kml'])
        self.assertEqual(caught.exception.code, 2)


if __name__ == '__main__':
    unittest.main()

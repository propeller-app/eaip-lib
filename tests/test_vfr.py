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
import pathlib
import tempfile
import unittest
import urllib.error
import urllib.parse
import zipfile

import eaip.vfr as vfr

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

VRP_CSV = (b'VRP name,Latitude,Longitude,Associated Aerodrome,ICAO Code,'
           b'Valid From\n'
           b'ALPHA JUNCTION,510000N,0010000W,ALPHA FARM,EGZZ,01/10/2025\n'
           b'BRAVO BRIDGE,520000N,0020000W,BRAVO STRIP,,01/10/2025\n')


def fixture_bytes(name):
    return (FIXTURES / name).read_bytes()


def fixture_text(name):
    return (FIXTURES / name).read_text(encoding='utf-8')


def make_zip(members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, data in members:
            archive.writestr(name, data)
    return buffer.getvalue()


def vrp_zip_bytes(members=None):
    if members is None:
        members = [(VRP_MEMBER, VRP_CSV),
                   ('EG_VRP_DS_AREA1_FULL_20260903.sha256', b'deadbeef\n')]
    return make_zip(members)


def page_opener(extra=None):
    responses = {
        VFR_PAGE: (200, fixture_bytes('vfr_resources.html')),
        VRP_PAGE: (200, fixture_bytes('vfr_datasets.html')),
        VFR_CSV_URL: (200, fixture_bytes('vfr_db_sample.csv')),
        VRP_ZIP_URL: (200, vrp_zip_bytes()),
    }
    responses.update(extra or {})
    return FakeOpener(responses)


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


class TestRun(TemporaryCache):
    def run_vfr(self, datasets=vfr.DATASETS, opener=None, sleep=None,
                force=False, dry_run=False, pages=None, **kwargs):
        opener = opener if opener is not None else page_opener()
        sleep = sleep if sleep is not None else FakeSleep()
        result = vfr.run(datasets, cache_root=self.root, opener=opener,
                         sleep=sleep, force=force, dry_run=dry_run,
                         pages=pages, **kwargs)
        return result, opener, sleep

    def test_downloads_both_datasets_one_request_at_a_time(self):
        result, opener, sleep = self.run_vfr()
        self.assertEqual(opener.calls,
                         [VFR_PAGE, VFR_CSV_URL, VRP_PAGE, VRP_ZIP_URL])
        self.assertEqual(sleep.calls, [2.0, 2.0, 2.0])
        self.assertFalse(result['aborted'])
        self.assertEqual(result['failed'], [])
        self.assertEqual([entry['dataset'] for entry in result['fetched']],
                         ['vfr', 'vrp'])

        vfr_path = self.root / 'vfr-db' / '2026-10-29' / pathlib.Path(
            VFR_CSV_URL).name
        self.assertEqual(vfr_path.read_bytes(),
                         fixture_bytes('vfr_db_sample.csv'))

        vrp_dir = self.root / 'vrp' / '2026-09-03'
        self.assertEqual((vrp_dir / 'EG_VRP_DS_AREA1_FULL_20260903_CSV.zip')
                         .read_bytes(), vrp_zip_bytes())
        self.assertEqual((vrp_dir / VRP_MEMBER).read_bytes(), VRP_CSV)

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
                         ['vfr', 'vrp'])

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

    def test_force_refetches_both_datasets(self):
        self.run_vfr()
        opener = page_opener()
        result, opener, _ = self.run_vfr(opener=opener, sleep=FakeSleep(),
                                         force=True)
        self.assertEqual(opener.calls,
                         [VFR_PAGE, VFR_CSV_URL, VRP_PAGE, VRP_ZIP_URL])
        self.assertEqual(len(result['fetched']), 2)
        self.assertEqual(result['cached'], [])

    def test_a_403_on_a_download_aborts_and_skips_the_rest(self):
        opener = page_opener({VFR_CSV_URL: (403, b'')})
        result, opener, _ = self.run_vfr(opener=opener, sleep=FakeSleep())
        self.assertTrue(result['aborted'])
        self.assertEqual(result['abort_reason'], 'http_403')
        self.assertEqual(opener.calls, [VFR_PAGE, VFR_CSV_URL])
        self.assertEqual(result['failed'][0]['status'], 403)
        self.assertEqual(result['not_attempted'], ['vrp'])
        self.assertFalse((self.root / 'vfr-db').exists())
        self.assertFalse((self.root / 'vrp').exists())

    def test_a_429_on_an_index_page_aborts_before_any_download(self):
        opener = page_opener({VRP_PAGE: (429, b'')})
        result, opener, _ = self.run_vfr(opener=opener, sleep=FakeSleep())
        self.assertTrue(result['aborted'])
        self.assertEqual(result['abort_reason'], 'http_429')
        self.assertEqual(opener.calls, [VFR_PAGE, VFR_CSV_URL, VRP_PAGE])
        self.assertEqual([entry['dataset'] for entry in result['failed']],
                         ['vrp'])
        self.assertEqual(result['not_attempted'], [])

    def test_a_server_error_is_not_retried_and_does_not_abort(self):
        opener = page_opener({VFR_CSV_URL: (500, b'')})
        result, opener, _ = self.run_vfr(opener=opener, sleep=FakeSleep())
        self.assertEqual(opener.calls,
                         [VFR_PAGE, VFR_CSV_URL, VRP_PAGE, VRP_ZIP_URL])
        self.assertFalse(result['aborted'])
        self.assertEqual([entry['dataset'] for entry in result['failed']],
                         ['vfr'])
        self.assertEqual(result['failed'][0]['status'], 500)
        self.assertEqual([entry['dataset'] for entry in result['fetched']],
                         ['vrp'])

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
                self.cli.main(['--only', 'obstacles'])
        self.assertEqual(caught.exception.code, 2)


if __name__ == '__main__':
    unittest.main()

"""Offline tests for scripts/fetch_eaip.py.

Every test injects a fake opener and a fake sleep, so no request and no real
wait happens. Dry-run tests also assert that nothing is written.
"""

import contextlib
import datetime
import importlib.util
import io
import json
import pathlib
import unittest

import eaip.fetch as fetch


ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / 'scripts' / 'fetch_eaip.py'
AIRAC_DATE = datetime.date(2026, 11, 26)
DATE_TEXT = '2026-11-26'

_spec = importlib.util.spec_from_file_location('fetch_eaip_cli', SCRIPT)
fetch_eaip = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fetch_eaip)


class FakeResponse:
    def __init__(self, status, body=b''):
        self.status = status
        self._body = body
        self.closed = False

    def read(self):
        return self._body

    def close(self):
        self.closed = True


class FakeOpener:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, timeout=None):
        self.calls.append((url, timeout))
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        status, body = item
        return FakeResponse(status, body)


class FakeSleep:
    def __init__(self):
        self.calls = []

    def __call__(self, seconds):
        self.calls.append(seconds)


class TemporaryCache:
    def __enter__(self):
        import tempfile
        self._context = tempfile.TemporaryDirectory()
        return pathlib.Path(self._context.name)

    def __exit__(self, *exc):
        self._context.cleanup()
        return False


def menu_html(codes=('EGKK', 'EGKR')):
    entries = ''.join(
        f'<div class="Hx">'
        f'<a id="AD-2.{code}" '
        f'href="../eAIP/EG-AD-2.{code}-en-GB.html#AD-2.{code}">{code}</a>'
        f'</div><div id="AD-2.{code}details"></div>'
        for code in codes)
    return (f'<html><body><div id="AD-2details">{entries}</div>'
            f'</body></html>').encode('utf-8')


def page_html(page):
    if page == 'ENR-6':
        return (b'<html><div id="ENR-6">'
                b'<a href="../../graphics/42.pdf">ENR 6-18</a>'
                b'</div></html>')
    if page == 'ENR-6-18':
        return b'%PDF-1.7\nchart'
    return f'<html><div id="{page}">{page}</div></html>'.encode('utf-8')


ENR_ALL = fetch.ENR_PAGES + fetch.CHART_PAGES
CHART_URL = 'https://www.aurora.nats.co.uk/htmlAIP/Publications/2026-11-26-AIRAC/graphics/42.pdf'


def enr_url(page):
    return CHART_URL if page == 'ENR-6-18' else fetch.page_url(page, AIRAC_DATE)


def write_cache(root, page, body):
    path = fetch.cache_path(root, AIRAC_DATE, page)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    return path


def run_cli(argv, responses=(), cache_root=None):
    opener = FakeOpener(responses)
    sleeper = FakeSleep()
    stdout = io.StringIO()
    stderr = io.StringIO()
    args = list(argv)
    if cache_root is not None:
        args = ['--cache-root', str(cache_root)] + args
    with contextlib.redirect_stdout(stdout), \
            contextlib.redirect_stderr(stderr):
        code = fetch_eaip.main(args, opener=opener, sleep=sleeper)
    return code, opener, sleeper, stdout.getvalue(), stderr.getvalue()


class TestFetchCli(unittest.TestCase):

    def test_icao_never_requests_the_menu_and_sorts_ad2_pages(self):
        responses = [
            (200, page_html('AD-2.EGKA')),
            (200, page_html('AD-2.EGKK')),
            (200, page_html('AD-2.EGKR')),
        ]
        with TemporaryCache() as root:
            code, opener, sleeper, out, _ = run_cli(
                ['--date', DATE_TEXT, '--pages', 'ad2',
                 '--icao', 'EGKR,EGKK', '--icao', 'EGKA',
                 '--delay', '1.0'],
                responses, root)
        urls = [url for url, _ in opener.calls]
        self.assertEqual(urls, [
            fetch.page_url('AD-2.' + code, AIRAC_DATE)
            for code in ('EGKA', 'EGKK', 'EGKR')])
        self.assertNotIn(fetch.page_url('menu', AIRAC_DATE), urls)
        self.assertEqual(sleeper.calls, [1.0, 1.0])
        self.assertEqual(code, 0)
        self.assertIn('fetched: 3', out)
        self.assertIn('cached: 0', out)
        self.assertIn('failed: 0', out)
        self.assertIn('not attempted: 0', out)

    def test_pages_enr_never_requests_the_menu(self):
        responses = [(200, page_html(page)) for page in ENR_ALL]
        with TemporaryCache() as root:
            code, opener, sleeper, out, _ = run_cli(
                ['--date', DATE_TEXT, '--pages', 'enr'], responses, root)
        self.assertEqual([url for url, _ in opener.calls],
                         [enr_url(page)
                          for page in ENR_ALL])
        self.assertNotIn(fetch.page_url('menu', AIRAC_DATE),
                         [url for url, _ in opener.calls])
        self.assertEqual(sleeper.calls, [2.0] * (len(ENR_ALL) - 1))
        self.assertEqual(code, 0)
        self.assertIn('ENR-1.6: fetched', out)
        self.assertIn('ENR-2.1: fetched', out)
        self.assertIn('ENR-2.2: fetched', out)
        for page in ('ENR-3.1', 'ENR-3.2', 'ENR-4.4',
                     'ENR-5.2', 'ENR-5.3', 'ENR-5.5', 'ENR-5.6'):
            self.assertIn(f'{page}: fetched', out)

    def test_menu_is_fetched_first_then_enr_then_sorted_ad2(self):
        pages = list(ENR_ALL) + ['AD-2.EGKK', 'AD-2.EGKR']
        responses = ([(200, menu_html())]
                     + [(200, page_html(page)) for page in pages])
        with TemporaryCache() as root:
            code, opener, sleeper, out, _ = run_cli(
                ['--date', DATE_TEXT], responses, root)
        expected = ['menu'] + pages
        self.assertEqual([url for url, _ in opener.calls],
                         [enr_url(page)
                          for page in expected])
        # One wait after the menu, then one between the later requests.
        self.assertEqual(sleeper.calls, [2.0] * (len(ENR_ALL) + 2))
        self.assertEqual(code, 0)
        self.assertIn('menu: fetched', out)
        self.assertIn(f'fetched: {len(ENR_ALL) + 3}', out)

    def test_cached_menu_is_parsed_and_not_requested(self):
        pages = list(ENR_ALL) + ['AD-2.EGKK', 'AD-2.EGKR']
        responses = [(200, page_html(page)) for page in pages]
        with TemporaryCache() as root:
            write_cache(root, 'menu', menu_html())
            code, opener, sleeper, out, _ = run_cli(
                ['--date', DATE_TEXT], responses, root)
        urls = [url for url, _ in opener.calls]
        self.assertNotIn(fetch.page_url('menu', AIRAC_DATE), urls)
        self.assertEqual(urls, [enr_url(page)
                                for page in pages])
        self.assertEqual(sleeper.calls, [2.0] * (len(ENR_ALL) + 1))
        self.assertEqual(code, 0)
        self.assertIn('menu: cached', out)
        self.assertIn('cached: 1', out)

    def test_menu_failure_requests_nothing_else(self):
        with TemporaryCache() as root:
            code, opener, sleeper, out, _ = run_cli(
                ['--date', DATE_TEXT], [(500, b'error')], root)
            failures = json.loads(
                (fetch.cache_directory(root, AIRAC_DATE)
                 / 'fetch_failures.json').read_text(encoding='utf-8'))
        self.assertEqual(len(opener.calls), 1)
        self.assertEqual(opener.calls[0][0],
                         fetch.page_url('menu', AIRAC_DATE))
        self.assertEqual(sleeper.calls, [])
        self.assertEqual(code, 2)
        self.assertIn('menu: failed', out)
        self.assertEqual([entry['page'] for entry in failures['failures']],
                         ['menu'])

    def test_limit_counts_the_menu_request(self):
        responses = [(200, menu_html()), (200, page_html('ENR-1.6'))]
        with TemporaryCache() as root:
            code, opener, sleeper, out, _ = run_cli(
                ['--date', DATE_TEXT, '--limit', '2'], responses, root)
        self.assertEqual([url for url, _ in opener.calls], [
            fetch.page_url('menu', AIRAC_DATE),
            fetch.page_url('ENR-1.6', AIRAC_DATE),
        ])
        self.assertEqual(sleeper.calls, [2.0])
        self.assertEqual(code, 1)
        self.assertIn(f'not attempted: {len(ENR_ALL) + 1}', out)

    def test_zero_limit_with_no_cached_menu_aborts(self):
        with TemporaryCache() as root:
            code, opener, sleeper, out, _ = run_cli(
                ['--date', DATE_TEXT, '--limit', '0'], [], root)
        self.assertEqual(opener.calls, [])
        self.assertEqual(sleeper.calls, [])
        self.assertEqual(code, 2)
        self.assertIn('menu: not attempted', out)

    def test_dry_run_without_a_menu_cache_makes_no_request_or_files(self):
        with TemporaryCache() as root:
            code, opener, sleeper, out, _ = run_cli(
                ['--date', DATE_TEXT, '--dry-run'], [], root)
            date_directory = fetch.cache_directory(root, AIRAC_DATE)
            self.assertFalse(date_directory.exists())
        self.assertEqual(opener.calls, [])
        self.assertEqual(sleeper.calls, [])
        self.assertEqual(code, 0)
        self.assertIn(f'date: {DATE_TEXT}', out)
        self.assertIn(f'cache: {date_directory}', out)
        self.assertIn('menu: needed but not cached', out)
        self.assertIn('AD 2 pages: unknown until the menu is fetched', out)
        self.assertIn('cached: 0', out)
        self.assertIn(f'would fetch: {len(ENR_ALL) + 1}', out)
        self.assertIn(fetch.page_url('menu', AIRAC_DATE), out)
        self.assertIn(fetch.page_url('ENR-2.1', AIRAC_DATE), out)

    def test_dry_run_with_a_cached_menu_lists_cached_and_would_fetch(self):
        with TemporaryCache() as root:
            write_cache(root, 'menu', menu_html())
            write_cache(root, 'ENR-2.1', page_html('ENR-2.1'))
            before = sorted(p.name for p in fetch.cache_directory(
                root, AIRAC_DATE).iterdir())
            code, opener, sleeper, out, _ = run_cli(
                ['--date', DATE_TEXT, '--dry-run'], [], root)
            after = sorted(p.name for p in fetch.cache_directory(
                root, AIRAC_DATE).iterdir())
        self.assertEqual(opener.calls, [])
        self.assertEqual(sleeper.calls, [])
        self.assertEqual(code, 0)
        self.assertEqual(before, after)
        self.assertIn('menu: cached', out)
        self.assertIn('cached: 2', out)
        pages = (['menu'] + list(ENR_ALL)
                 + ['AD-2.EGKK', 'AD-2.EGKR'])
        would_fetch = [page for page in pages
                       if page not in ('menu', 'ENR-2.1')]
        self.assertIn(f'would fetch: {len(would_fetch)}', out)
        self.assertIn(fetch.page_url('menu', AIRAC_DATE), out)
        for page in would_fetch[:10]:
            self.assertIn(enr_url(page), out)
        self.assertIn(f'... and {len(would_fetch) - 10} more', out)

    def test_dry_run_with_icao_never_lists_the_menu(self):
        with TemporaryCache() as root:
            write_cache(root, 'ENR-2.1', page_html('ENR-2.1'))
            code, opener, sleeper, out, _ = run_cli(
                ['--date', DATE_TEXT, '--dry-run',
                 '--icao', 'EGKA,EGKK'], [], root)
        self.assertEqual(opener.calls, [])
        self.assertEqual(sleeper.calls, [])
        self.assertEqual(code, 0)
        self.assertIn('cached: 1', out)
        pages = list(ENR_ALL) + ['AD-2.EGKA', 'AD-2.EGKK']
        would_fetch = [page for page in pages if page != 'ENR-2.1']
        self.assertIn(f'would fetch: {len(would_fetch)}', out)
        self.assertNotIn(fetch.page_url('menu', AIRAC_DATE), out)
        for page in would_fetch[:10]:
            self.assertIn(enr_url(page), out)
        self.assertIn(f'... and {len(would_fetch) - 10} more', out)

    def test_failure_file_lists_every_failure_from_the_run(self):
        with TemporaryCache() as root:
            write_cache(root, 'menu', menu_html())
            responses = [  # The first four ENR pages fail; the rest succeed.
                (404, b''), (500, b''), (404, b''), (404, b''),
            ]
            responses += [(200, page_html(page))
                          for page in ENR_ALL[4:]]
            responses += [(200, page_html('AD-2.EGKK')),
                          (200, page_html('AD-2.EGKR'))]
            code, _, _, _, _ = run_cli(
                ['--date', DATE_TEXT, '--pages', 'all'], responses, root)
            failures = json.loads(
                (fetch.cache_directory(root, AIRAC_DATE)
                 / 'fetch_failures.json').read_text(encoding='utf-8'))
        self.assertEqual(code, 1)
        self.assertEqual([entry['page'] for entry in failures['failures']],
                         ['ENR-1.6', 'ENR-2.1', 'ENR-2.2', 'ENR-3.1'])

    def test_delay_below_one_second_is_a_bad_argument(self):
        with TemporaryCache() as root:
            code, opener, sleeper, _, err = run_cli(
                ['--date', DATE_TEXT, '--delay', '0.5', '--dry-run'], [], root)
        self.assertEqual(code, 2)
        self.assertEqual(opener.calls, [])
        self.assertEqual(sleeper.calls, [])
        self.assertIn('--delay', err)

    def test_non_airac_date_is_a_bad_argument(self):
        with TemporaryCache() as root:
            code, opener, sleeper, _, err = run_cli(
                ['--date', '2026-11-27', '--dry-run'], [], root)
        self.assertEqual(code, 2)
        self.assertEqual(opener.calls, [])
        self.assertEqual(sleeper.calls, [])
        self.assertIn('AIRAC', err)


if __name__ == '__main__':
    unittest.main()

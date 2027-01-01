"""Offline tests for published eAIP date listing (fetch_eaip.py --list-dates).

All network access is through injected fake openers, and cache checks use a
temporary cache root.  Fixtures are either invented or trimmed copies of
pages fetched during discovery.
"""

import contextlib
import datetime
import importlib.util
import io
import json
import pathlib
import tempfile
import unittest
import urllib.error

import eaip.fetch as fetch


ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = pathlib.Path(__file__).resolve().with_name('fixtures')
SCRIPT = ROOT / 'scripts' / 'fetch_eaip.py'

_spec = importlib.util.spec_from_file_location('fetch_eaip_cli', SCRIPT)
fetch_eaip = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fetch_eaip)

TODAY = datetime.date(2026, 12, 30)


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


class TemporaryCache:
    def __enter__(self):
        self._context = tempfile.TemporaryDirectory()
        return pathlib.Path(self._context.name)

    def __exit__(self, *exc):
        self._context.cleanup()
        return False


def fixture(name):
    return (FIXTURES / name).read_bytes()


def run_cli(argv, responses=(), cache_root=None):
    opener = FakeOpener(responses)
    stdout = io.StringIO()
    stderr = io.StringIO()
    args = list(argv)
    if cache_root is not None:
        args = ['--cache-root', str(cache_root)] + args
    with contextlib.redirect_stdout(stdout), \
            contextlib.redirect_stderr(stderr):
        code = fetch_eaip.main(args, opener=opener)
    return code, opener, stdout.getvalue(), stderr.getvalue()


class TestPublicationListingParser(unittest.TestCase):

    def test_parses_listed_dates_only_and_ignores_invalid_and_duplicates(self):
        entries = fetch.parse_published_dates(
            fixture('eaip-publication-dates-invented.html'),
            source_url=fetch.PUBLICATIONS_URL)
        self.assertEqual(
            [entry['date'] for entry in entries],
            ['2027-01-21', '2026-12-24', '2026-12-02',
             '2026-11-26', '2026-10-29'])
        # An arbitrary calculated cycle date not in the listing is never added.
        self.assertNotIn('2026-12-31', [entry['date'] for entry in entries])

    def test_trimmed_fetched_pages_have_no_publication_listing(self):
        for name in ('eaip-portal-trimmed.html',
                     'eaip-aip-products-trimmed.html',
                     'eaip-index-frameset.html'):
            with self.subTest(name=name):
                self.assertEqual(
                    fetch.parse_published_dates(fixture(name),
                                                source_url=fetch.PUBLICATIONS_URL),
                    [])

    def test_parses_published_dates_from_nats_listing_links_only(self):
        self.assertEqual(
            fetch.PUBLICATIONS_URL,
            'https://nats-uk.ead-it.com/cms-nats/opencms/en/'
            'Publications/AIP/')
        entries = fetch.parse_published_dates(
            fixture('eaip-publications-listing-trimmed.html'))
        self.assertEqual(
            [entry['date'] for entry in entries],
            ['2027-02-18', '2027-01-21', '2026-12-24'])
        for entry in entries:
            self.assertEqual(entry['source_url'], fetch.PUBLICATIONS_URL)
            self.assertIn(
                f'/{entry["date"]}-AIRAC/html/index-en-GB.html',
                entry['listed_url'])
        # The schedule link is not an eAIP publication and adds no dates.
        self.assertNotIn('2027-03-18', [entry['date'] for entry in entries])

    def test_scheduled_text_dates_are_not_added_when_publication_links_exist(self):
        html = (
            b'<html><body>'
            b'<a href="/cms-nats/opencms/en/Publications/publication-schedule/">'
            b'Publication Schedule</a>'
            b'<table><tr><td>18 MARCH 2027</td><td>scheduled, not published</td></tr>'
            b'<tr><td>2027-04-15</td><td>scheduled, not published</td></tr></table>'
            b'<a href="https://www.aurora.nats.co.uk/htmlAIP/Publications/'
            b'2026-12-24-AIRAC/html/index-en-GB.html">Online Version</a>'
            b'</body></html>')
        entries = fetch.parse_published_dates(html)
        self.assertEqual([entry['date'] for entry in entries], ['2026-12-24'])

    def test_status_marks_latest_listed_date_on_or_before_today_current(self):
        entries = fetch.parse_published_dates(
            fixture('eaip-publication-dates-invented.html'),
            source_url=fetch.PUBLICATIONS_URL)
        statuses = fetch.classify_published_dates(entries, today=TODAY)
        by_date = {entry['date']: entry['status'] for entry in statuses}
        self.assertEqual(by_date, {
            '2027-01-21': 'future',
            '2026-12-24': 'current',
            '2026-12-02': 'past',
            '2026-11-26': 'past',
            '2026-10-29': 'past',
        })

    def test_listing_with_only_future_dates_marks_all_future(self):
        html = (b'<ul><li><a href="https://www.aurora.nats.co.uk/htmlAIP/'
                b'Publications/2027-01-21-AIRAC/html/eAIP/EG-menu-en-GB.html">'
                b'2027-01-21</a></li></ul>')
        entries = fetch.parse_published_dates(html, source_url=fetch.PUBLICATIONS_URL)
        result = fetch.classify_published_dates(entries, today=TODAY)
        self.assertEqual(result[0]['status'], 'future')


class TestListPublishedDates(unittest.TestCase):

    def test_cached_flag_checks_the_date_cache_directory(self):
        with TemporaryCache() as root:
            path = fetch.cache_path(root, datetime.date(2026, 11, 26), 'menu')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'<html>menu</html>')
            opener = FakeOpener([
                (200, fixture('eaip-publication-dates-invented.html'))])
            entries = fetch.list_published_dates(
                cache_root=root, today=TODAY, opener=opener)
        self.assertEqual([(url, timeout) for url, timeout in opener.calls],
                         [(fetch.PUBLICATIONS_URL, fetch.HTTP_TIMEOUT)])
        cached = {entry['date']: entry['cached'] for entry in entries}
        self.assertTrue(cached['2026-11-26'])
        self.assertFalse(cached['2026-12-24'])
        self.assertFalse(cached['2026-10-29'])

    def test_lists_only_published_links_from_single_nats_listing_request(self):
        with TemporaryCache() as root:
            opener = FakeOpener([
                (200, fixture('eaip-publications-listing-trimmed.html'))])
            entries = fetch.list_published_dates(
                cache_root=root, today=datetime.date(2027, 1, 1),
                opener=opener)
        self.assertEqual(
            opener.calls,
            [(fetch.PUBLICATIONS_URL, fetch.HTTP_TIMEOUT)])
        self.assertEqual(
            [(entry['date'], entry['status']) for entry in entries],
            [('2027-02-18', 'future'),
             ('2027-01-21', 'future'),
             ('2026-12-24', 'current')])
        for entry in entries:
            self.assertEqual(entry['source_url'], fetch.PUBLICATIONS_URL)
            self.assertTrue(entry['url_pattern_ok'])
            self.assertFalse(entry['cached'])

    def test_url_pattern_check_reports_non_airac_listed_date(self):
        with TemporaryCache() as root:
            entries = fetch.list_published_dates(
                cache_root=root, today=TODAY,
                opener=FakeOpener([
                    (200, fixture('eaip-publication-dates-invented.html'))]))
        by_date = {entry['date']: entry for entry in entries}
        self.assertTrue(by_date['2026-12-24']['url_pattern_ok'])
        self.assertEqual(
            by_date['2026-12-24']['publication_url'],
            fetch.page_url('menu', '2026-12-24'))
        self.assertFalse(by_date['2026-12-02']['url_pattern_ok'])
        self.assertIn('AIRAC', by_date['2026-12-02']['url_pattern_error'])
        self.assertEqual(by_date['2026-12-24']['source_url'],
                         fetch.PUBLICATIONS_URL)

    def test_url_pattern_check_reports_nonstandard_listing_link(self):
        html = (
            b'<table><tr><td>'
            b'<a href="https://www.aurora.nats.co.uk/htmlAIP/Publications/'
            b'2027-01-21-OTHER/html/eAIP/EG-menu-en-GB.html">2027-01-21</a>'
            b'</td></tr></table>')
        entries = fetch.list_published_dates(
            cache_root='/tmp/never-used', today=TODAY,
            opener=FakeOpener([(200, html)]))
        self.assertFalse(entries[0]['url_pattern_ok'])
        self.assertIn('URL pattern', entries[0]['url_pattern_error'])

    def test_empty_listing_raises_a_clear_error(self):
        with self.assertRaises(fetch.PublicationListingError) as context:
            fetch.list_published_dates(
                cache_root='/tmp/never-used', today=TODAY,
                opener=FakeOpener([
                    (200, fixture('eaip-aip-products-trimmed.html'))]))
        message = str(context.exception)
        self.assertIn('no usable publication dates', message)
        self.assertIn(fetch.PUBLICATIONS_URL, message)

    def test_http_failure_raises_a_clear_error_without_caching(self):
        with self.assertRaises(fetch.PublicationListingError) as context:
            fetch.list_published_dates(
                cache_root='/tmp/never-used', today=TODAY,
                opener=FakeOpener([(404, b'not found')]))
        message = str(context.exception)
        self.assertIn('HTTP 404', message)
        self.assertIn(fetch.PUBLICATIONS_URL, message)

    def test_network_error_raises_a_clear_error(self):
        with self.assertRaises(fetch.PublicationListingError) as context:
            fetch.list_published_dates(
                cache_root='/tmp/never-used', today=TODAY,
                opener=FakeOpener([urllib.error.URLError('offline')]))
        message = str(context.exception)
        self.assertIn('offline', message)
        self.assertIn(fetch.PUBLICATIONS_URL, message)


class TestListDatesCli(unittest.TestCase):

    def test_cli_prints_only_json_and_exits_zero(self):
        with TemporaryCache() as root:
            code, opener, out, err = run_cli(
                ['--list-dates'],
                [(200, fixture('eaip-publication-dates-invented.html'))],
                root)
        self.assertEqual(code, 0)
        self.assertEqual(err, '')
        payload = json.loads(out)
        self.assertEqual(len(payload), 5)
        for entry in payload:
            self.assertEqual(
                set(entry),
                {'date', 'status', 'cached', 'source_url',
                 'publication_url', 'url_pattern_ok'}
                | ({'url_pattern_error'} if not entry['url_pattern_ok']
                   else set()))
        self.assertEqual(opener.calls,
                         [(fetch.PUBLICATIONS_URL, fetch.HTTP_TIMEOUT)])

    def test_cli_no_usable_listing_exits_nonzero_without_json(self):
        with TemporaryCache() as root:
            code, opener, out, err = run_cli(
                ['--list-dates'],
                [(200, fixture('eaip-aip-products-trimmed.html'))],
                root)
        self.assertNotEqual(code, 0)
        self.assertEqual(out, '')
        self.assertIn('no usable publication dates', err)
        self.assertEqual(len(opener.calls), 1)

    def test_cli_fetch_failure_exits_nonzero_without_json(self):
        with TemporaryCache() as root:
            code, opener, out, err = run_cli(
                ['--list-dates'], [(500, b'error')], root)
        self.assertNotEqual(code, 0)
        self.assertEqual(out, '')
        self.assertIn('HTTP 500', err)
        self.assertEqual(len(opener.calls), 1)


if __name__ == '__main__':
    unittest.main()

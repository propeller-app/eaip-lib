"""Offline tests for eaip.fetch.

Every test injects a fake opener and a fake sleep. A dedicated test makes
calling the real urllib opener fail, so the suite is safe with no network.
"""

import datetime
import hashlib
import http.client
import json
import pathlib
import unittest
import urllib.error
from unittest import mock

import eaip
import eaip.fetch as fetch


FIXTURES = pathlib.Path(__file__).resolve().with_name('fixtures')
AIRAC_DATE = datetime.date(2026, 11, 26)
DATE_TEXT = '2026-11-26'

VALID_BODY = {
    'menu': (b'<html><body><div id="AD-2details">'
             b'<div id="AD-2.EGKRdetails"></div></div></body></html>'),
    'ENR-1.6': b'<html><div id="ENR-1.6">RADAR</div></html>',
    'ENR-2.1': b'<html><div id="ENR-2.1">CTR</div></html>',
    'ENR-2.2': b'<html><div id="ENR-2.2">MATZ</div></html>',
    'ENR-3.1': b'<html><div id="ENR-3.1">ROUTES</div></html>',
    'ENR-3.2': b'<html><div id="ENR-3.2">RNAV</div></html>',
    'ENR-4.1': b'<html><div id="ENR-4.1">VOR</div></html>',
    'ENR-4.4': b'<html><div id="ENR-4.4">POINTS</div></html>',
    'ENR-5.1': b'<html><div id="ENR-5.1">DANGER</div></html>',
    'ENR-5.2': b'<html><div id="ENR-5.2">MILITARY</div></html>',
    'ENR-5.3': b'<html><div id="ENR-5.3">DANGER</div></html>',
    'ENR-5.5': b'<html><div id="ENR-5.5">SPORT</div></html>',
    'ENR-5.6': b'<html><div id="ENR-5.6">OTHER</div></html>',
    'AD-2.EGKR': b'<html><div id="AD-2.EGKR">Redhill</div></html>',
    'AD-2.EGKK': b'<html><div id="AD-2.EGKK">Gatwick</div></html>',
}

_fixture_cache = {}


def fixture(name):
    if name not in _fixture_cache:
        _fixture_cache[name] = (FIXTURES / name).read_bytes()
    return _fixture_cache[name]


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


class ReadErrorResponse(FakeResponse):
    """A 200 response whose body read raises (timeout, reset, short read)."""

    def __init__(self, error):
        super().__init__(200)
        self._error = error

    def read(self):
        self.body_read = True
        raise self._error


class FakeOpener:
    """Returns (status, body) pairs, response objects or raises exceptions."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, timeout=None):
        self.calls.append((url, timeout))
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, FakeResponse):
            return item
        status, body = item
        return FakeResponse(status, body)


class FakeSleep:
    def __init__(self):
        self.calls = []

    def __call__(self, seconds):
        self.calls.append(seconds)


def write_cache(cache_root, page, body):
    path = fetch.cache_path(cache_root, AIRAC_DATE, page)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    return path


def run(pages, responses=(), cache_root=None, **kwargs):
    opener = kwargs.pop('opener', FakeOpener(responses))
    sleeper = kwargs.pop('sleep', FakeSleep())
    result = fetch.fetch_pages(
        pages, eaip_date=kwargs.pop('eaip_date', AIRAC_DATE),
        cache_root=cache_root, opener=opener, sleep=sleeper, **kwargs)
    return result, opener, sleeper


class TestUrlsAndDates(unittest.TestCase):

    def test_page_urls_for_airac_date(self):
        urls = fetch.page_urls(AIRAC_DATE)
        self.assertEqual(urls['menu'], eaip.EAIP_MENU_URL.format(DATE_TEXT))
        self.assertEqual(
            urls['ENR-1.6'],
            'https://www.aurora.nats.co.uk/htmlAIP/Publications/'
            '2026-11-26-AIRAC/html/eAIP/EG-ENR-1.6-en-GB.html')
        self.assertEqual(urls['ENR-2.1'], eaip.EAIP_AIRSPACES_URL.format(DATE_TEXT))
        self.assertEqual(
            urls['ENR-2.2'],
            'https://www.aurora.nats.co.uk/htmlAIP/Publications/'
            '2026-11-26-AIRAC/html/eAIP/EG-ENR-2.2-en-GB.html')
        for page in ('ENR-3.1', 'ENR-3.2', 'ENR-4.1', 'ENR-4.4'):
            with self.subTest(page=page):
                self.assertEqual(
                    urls[page],
                    'https://www.aurora.nats.co.uk/htmlAIP/Publications/'
                    f'2026-11-26-AIRAC/html/eAIP/EG-{page}-en-GB.html')
        self.assertEqual(
            urls['ENR-5.1'],
            'https://www.aurora.nats.co.uk/htmlAIP/Publications/'
            '2026-11-26-AIRAC/html/eAIP/EG-ENR-5.1-en-GB.html')
        for page in ('ENR-5.2', 'ENR-5.3', 'ENR-5.5', 'ENR-5.6'):
            with self.subTest(page=page):
                self.assertEqual(
                    urls[page],
                    'https://www.aurora.nats.co.uk/htmlAIP/Publications/'
                    f'2026-11-26-AIRAC/html/eAIP/EG-{page}-en-GB.html')

    def test_enr_pages_include_the_new_1_6_and_2_2_pages(self):
        self.assertIn('ENR-1.6', fetch.ENR_PAGES)
        self.assertIn('ENR-2.2', fetch.ENR_PAGES)
        self.assertEqual(fetch.page_filename('ENR-2.2'), 'EG-ENR-2.2.html')

    def test_enr_pages_include_enr_5_2_5_3_5_5_and_5_6(self):
        for page in ('ENR-5.2', 'ENR-5.3', 'ENR-5.5', 'ENR-5.6'):
            with self.subTest(page=page):
                self.assertIn(page, fetch.ENR_PAGES)
                self.assertEqual(fetch.page_filename(page), f'EG-{page}.html')

    def test_enr_pages_include_the_reporting_point_pages(self):
        # ENR 4.4 is the name-code list; ENR 3.1/3.2 carry the route points
        # and their coordinates.
        for page in ('ENR-3.1', 'ENR-3.2', 'ENR-4.4'):
            with self.subTest(page=page):
                self.assertIn(page, fetch.ENR_PAGES)
                self.assertEqual(fetch.page_filename(page), f'EG-{page}.html')

    def test_ad2_url_uses_airfield_constant(self):
        self.assertEqual(fetch.page_url('AD-2.EGKR', AIRAC_DATE),
                         eaip.EAIP_AIRFIELD_URL.format(DATE_TEXT, 'EGKR'))
        urls = fetch.page_urls(AIRAC_DATE, icaos=('EGKR', 'EGKK'))
        self.assertEqual(urls['AD-2.EGKR'],
                         eaip.EAIP_AIRFIELD_URL.format(DATE_TEXT, 'EGKR'))
        self.assertEqual(urls['AD-2.EGKK'],
                         eaip.EAIP_AIRFIELD_URL.format(DATE_TEXT, 'EGKK'))

    def test_default_date_is_latest_airac_effective_date(self):
        expected = eaip.airac_effective_date().strftime('%Y-%m-%d')
        self.assertEqual(fetch.page_url('ENR-2.1'),
                         eaip.EAIP_AIRSPACES_URL.format(expected))

    def test_date_accepts_date_datetime_and_string(self):
        for value in (AIRAC_DATE,
                      datetime.datetime(2026, 11, 26, 14, 30),
                      DATE_TEXT):
            with self.subTest(value=value):
                self.assertEqual(fetch.page_url('ENR-2.1', value),
                                 eaip.EAIP_AIRSPACES_URL.format(DATE_TEXT))

    def test_non_airac_date_is_refused(self):
        for value in (datetime.date(2026, 11, 27),
                      datetime.datetime(2026, 11, 27, 9, 0),
                      '2026-11-27'):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    fetch.fetch_pages(['ENR-2.1'], eaip_date=value,
                                      cache_root='/tmp/never-used',
                                      opener=FakeOpener([]), sleep=FakeSleep())

    def test_malformed_date_is_refused(self):
        with self.assertRaises(ValueError):
            fetch.page_url('ENR-2.1', '26/11/2026')

    def test_cache_filenames_match_fixtures(self):
        self.assertEqual(fetch.page_filename('menu'), 'EG-menu-en-GB.html')
        for page in ('ENR-1.6', 'ENR-2.1', 'ENR-2.2', 'ENR-3.1', 'ENR-3.2',
                     'ENR-4.1', 'ENR-4.4', 'ENR-5.1', 'ENR-5.2', 'ENR-5.3',
                     'ENR-5.5', 'ENR-5.6'):
            with self.subTest(page=page):
                self.assertEqual(fetch.page_filename(page), f'EG-{page}.html')
        self.assertEqual(fetch.page_filename('AD-2.EGKR'),
                         'EG-AD-2.EGKR.html')

    def test_default_cache_root_is_repo_local(self):
        expected = (pathlib.Path(fetch.__file__).resolve().parent.parent
                    / '.cache' / 'eaip-lib')
        self.assertEqual(pathlib.Path(fetch.default_cache_root()), expected)

    def test_user_agent_names_the_repository_url(self):
        self.assertIn('https://github.com/propeller-app/eaip-lib',
                      fetch.USER_AGENT)


class TestFixtureValidityGate(unittest.TestCase):
    """The checks are derived from the saved fixtures: each passes its own
    page check and fails a different page's check."""

    def test_ad2_fixtures_pass_own_check_and_fail_the_other(self):
        egkr = fixture('EG-AD-2.EGKR.html')
        egkk = fixture('EG-AD-2.EGKK.html')
        self.assertTrue(fetch.looks_like_page('AD-2.EGKR', egkr))
        self.assertFalse(fetch.looks_like_page('AD-2.EGKK', egkr))
        self.assertTrue(fetch.looks_like_page('AD-2.EGKK', egkk))
        self.assertFalse(fetch.looks_like_page('AD-2.EGKR', egkk))

    def test_enr_fixtures_pass_own_check_and_fail_others(self):
        pages = {'ENR-2.1': 'EG-ENR-2.1.html',
                 'ENR-4.1': 'EG-ENR-4.1.html',
                 'ENR-5.1': 'EG-ENR-5.1.html'}
        for own, name in pages.items():
            body = fixture(name)
            with self.subTest(page=own):
                self.assertTrue(fetch.looks_like_page(own, body))
            for other in pages:
                if other == own:
                    continue
                with self.subTest(page=own, other=other):
                    self.assertFalse(fetch.looks_like_page(other, body))

    def test_new_enr_pages_pass_their_own_check_and_fail_others(self):
        pages = ('ENR-3.1', 'ENR-3.2', 'ENR-4.4',
                 'ENR-5.2', 'ENR-5.3', 'ENR-5.5', 'ENR-5.6')
        for own in pages:
            body = VALID_BODY[own]
            with self.subTest(page=own):
                self.assertTrue(fetch.looks_like_page(own, body))
            for other in pages:
                if other == own:
                    continue
                with self.subTest(page=own, other=other):
                    self.assertFalse(fetch.looks_like_page(other, body))

    def test_empty_and_unrelated_content_is_invalid(self):
        self.assertFalse(fetch.looks_like_page('ENR-2.1', b''))
        self.assertFalse(fetch.looks_like_page('ENR-2.1',
                                               b'<html>Not found</html>'))
        self.assertFalse(fetch.looks_like_page('AD-2.EGKR', b'<html></html>'))


class TestMenuParser(unittest.TestCase):

    def test_fixture_menu_returns_sorted_unique_icaos(self):
        codes = fetch.parse_menu_icaos(fixture('EG-menu-en-GB.html'))
        self.assertEqual(len(codes), 116)
        self.assertEqual(codes, sorted(set(codes)))
        self.assertEqual(codes[:5], ['EGAA', 'EGAB', 'EGAC', 'EGAD', 'EGAE'])
        self.assertEqual(codes[-5:],
                         ['EGTH', 'EGTK', 'EGTO', 'EGTR', 'EGTU'])
        for code in ('EGKK', 'EGKR', 'EGLL', 'EGKA'):
            with self.subTest(code=code):
                self.assertIn(code, codes)

    def test_parser_handles_whitespace_duplicates_and_bytes(self):
        html = """
        <html><body><div id="AD-2details">
          <div class="Hx">
            <a id="EGKRplus" href="#">+</a>
            <a id="AD-2.EGKR"
               href="../eAIP/EG-AD-2.EGKR-en-GB.html#AD-2.EGKR">EGKR</a>
          </div>
          <div id="AD-2.EGKRdetails"></div>
          <div class="Hx">
            <a id="AD-2.EGKK"
               href="../eAIP/EG-AD-2.EGKK-en-GB.html#AD-2.EGKK">EGKK</a>
          </div>
          <div id="AD-2.EGKKdetails"></div>
          <div class="Hx">
            <a id="AD-2.EGKR"
               href="../eAIP/EG-AD-2.EGKR-en-GB.html#AD-2.EGKR">EGKR</a>
          </div>
        </div></body></html>
        """
        self.assertEqual(fetch.parse_menu_icaos(html), ['EGKK', 'EGKR'])
        self.assertEqual(fetch.parse_menu_icaos(html.encode('utf-8')),
                         ['EGKK', 'EGKR'])

    def test_menu_validity_requires_at_least_one_icao(self):
        self.assertTrue(fetch.looks_like_page(
            'menu', fixture('EG-menu-en-GB.html')))
        self.assertFalse(fetch.looks_like_page(
            'menu', b'<html><body>eAIP menu</body></html>'))
        self.assertFalse(fetch.looks_like_page('menu', b''))


class TestCache(unittest.TestCase):

    def test_cache_hit_makes_no_request_and_no_wait(self):
        with TemporaryCache() as root:
            path = write_cache(root, 'ENR-2.1', VALID_BODY['ENR-2.1'])
            result, opener, sleeper = run(['ENR-2.1'], cache_root=root)
            self.assertEqual(opener.calls, [])
            self.assertEqual(sleeper.calls, [])
            self.assertEqual([p['page'] for p in result['cached']],
                             ['ENR-2.1'])
            self.assertEqual(result['fetched'], [])
            self.assertFalse(result['aborted'])
            self.assertEqual(path.read_bytes(), VALID_BODY['ENR-2.1'])

    def test_existing_enr_cache_hits_survive_adding_optional_pages(self):
        missing = ('ENR-1.6', 'ENR-2.2', 'ENR-3.1', 'ENR-3.2', 'ENR-4.4',
                   'ENR-5.2', 'ENR-5.3', 'ENR-5.5', 'ENR-5.6')
        with TemporaryCache() as root:
            for page in ('ENR-2.1', 'ENR-4.1', 'ENR-5.1'):
                write_cache(root, page, VALID_BODY[page])
            result, opener, _ = run(
                fetch.ENR_PAGES,
                [(200, VALID_BODY[page]) for page in missing],
                cache_root=root)
            self.assertEqual([url for url, _ in opener.calls],
                             [fetch.page_url(page, AIRAC_DATE)
                              for page in missing])
            self.assertEqual(sorted(p['page'] for p in result['cached']),
                             ['ENR-2.1', 'ENR-4.1', 'ENR-5.1'])
            self.assertEqual([p['page'] for p in result['fetched']],
                             list(missing))

    def test_enr_1_6_is_recorded_in_the_manifest(self):
        with TemporaryCache() as root:
            body = VALID_BODY['ENR-1.6']
            run(['ENR-1.6'], [(200, body)], cache_root=root)
            manifest = json.loads(
                (fetch.cache_directory(root, AIRAC_DATE)
                 / 'manifest.json').read_text(encoding='utf-8'))
            entry = manifest['pages']['ENR-1.6']
            self.assertEqual(entry['url'],
                             fetch.page_url('ENR-1.6', AIRAC_DATE))
            self.assertEqual(entry['bytes'], len(body))
            self.assertEqual(entry['sha256'],
                             hashlib.sha256(body).hexdigest())

    def test_cache_miss_fetches_once_and_writes_page(self):
        with TemporaryCache() as root:
            result, opener, _ = run(
                ['ENR-2.1'], [(200, VALID_BODY['ENR-2.1'])],
                cache_root=root)
            self.assertEqual(len(opener.calls), 1)
            self.assertEqual([p['page'] for p in result['fetched']],
                             ['ENR-2.1'])
            path = fetch.cache_path(root, AIRAC_DATE, 'ENR-2.1')
            self.assertEqual(path.read_bytes(), VALID_BODY['ENR-2.1'])
            self.assertFalse(path.with_name(path.name + '.part').exists())

    def test_invalid_cached_file_is_a_miss_and_is_replaced(self):
        with TemporaryCache() as root:
            write_cache(root, 'ENR-2.1', b'<html>error page</html>')
            result, opener, _ = run(
                ['ENR-2.1'], [(200, VALID_BODY['ENR-2.1'])],
                cache_root=root)
            self.assertEqual(len(opener.calls), 1)
            self.assertEqual(result['cached'], [])
            path = fetch.cache_path(root, AIRAC_DATE, 'ENR-2.1')
            self.assertEqual(path.read_bytes(), VALID_BODY['ENR-2.1'])

    def test_force_refetches_a_valid_cache_hit(self):
        with TemporaryCache() as root:
            write_cache(root, 'ENR-2.1', VALID_BODY['ENR-2.1'])
            result, opener, _ = run(
                ['ENR-2.1'], [(200, VALID_BODY['ENR-2.1'])],
                cache_root=root, force=True)
            self.assertEqual(len(opener.calls), 1)
            self.assertEqual(result['cached'], [])
            self.assertEqual(len(result['fetched']), 1)

    def test_part_file_removed_when_replace_fails(self):
        with TemporaryCache() as root:
            with mock.patch('eaip.fetch.os.replace', side_effect=OSError('disk')):
                result, opener, _ = run(
                    ['ENR-2.1'], [(200, VALID_BODY['ENR-2.1'])],
                    cache_root=root)
            path = fetch.cache_path(root, AIRAC_DATE, 'ENR-2.1')
            self.assertFalse(path.exists())
            self.assertFalse(path.with_name(path.name + '.part').exists())
            self.assertEqual(len(opener.calls), 1)
            self.assertEqual(result['fetched'], [])
            self.assertEqual(len(result['failed']), 1)

    def test_invalid_content_is_never_cached(self):
        with TemporaryCache() as root:
            result, _, _ = run(
                ['ENR-2.1'], [(200, b'<html><div id="ENR-4.1"></div></html>')],
                cache_root=root)
            path = fetch.cache_path(root, AIRAC_DATE, 'ENR-2.1')
            self.assertFalse(path.exists())
            self.assertEqual(result['fetched'], [])
            self.assertEqual(len(result['failed']), 1)

    def test_manifest_merges_with_existing_manifest(self):
        with TemporaryCache() as root:
            date_dir = fetch.cache_directory(root, AIRAC_DATE)
            date_dir.mkdir(parents=True)
            (date_dir / 'manifest.json').write_text(json.dumps({
                'eaip_date': DATE_TEXT,
                'pages': {'ENR-2.1': {'url': 'old', 'bytes': 1,
                                      'sha256': 'x', 'fetch_time': 'y'}},
            }), encoding='utf-8')
            run(['ENR-4.1'], [(200, VALID_BODY['ENR-4.1'])],
                cache_root=root)
            manifest = json.loads(
                (date_dir / 'manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(set(manifest['pages']),
                             {'ENR-2.1', 'ENR-4.1'})
            self.assertEqual(manifest['pages']['ENR-2.1']['url'], 'old')

    def test_manifest_records_url_size_hash_and_time(self):
        with TemporaryCache() as root:
            body = VALID_BODY['ENR-2.1']
            run(['ENR-2.1'], [(200, body)], cache_root=root)
            manifest = json.loads(
                (fetch.cache_directory(root, AIRAC_DATE)
                 / 'manifest.json').read_text(encoding='utf-8'))
            entry = manifest['pages']['ENR-2.1']
            self.assertEqual(entry['url'], fetch.page_url('ENR-2.1', AIRAC_DATE))
            self.assertEqual(entry['bytes'], len(body))
            self.assertEqual(entry['sha256'], hashlib.sha256(body).hexdigest())
            self.assertIn('fetch_time', entry)


class TestSequencing(unittest.TestCase):

    def test_requests_are_sequential_and_delayed_between_live_requests(self):
        pages = ['ENR-2.1', 'ENR-4.1', 'ENR-5.1']
        responses = [(200, VALID_BODY[p]) for p in pages]
        with TemporaryCache() as root:
            result, opener, sleeper = run(pages, responses, cache_root=root)
            self.assertEqual([url for url, _ in opener.calls],
                             [fetch.page_url(p, AIRAC_DATE) for p in pages])
            self.assertEqual(sleeper.calls, [2.0, 2.0])
            self.assertEqual(len(result['fetched']), 3)

    def test_custom_delay_and_delay_after_failure(self):
        with TemporaryCache() as root:
            result, opener, sleeper = run(
                ['ENR-2.1', 'ENR-4.1'],
                [(500, b'error'), (200, VALID_BODY['ENR-4.1'])],
                cache_root=root, delay=0.5)
            self.assertEqual(len(opener.calls), 2)
            self.assertEqual(sleeper.calls, [0.5])
            self.assertEqual(len(result['failed']), 1)
            self.assertEqual(len(result['fetched']), 1)

    def test_cache_hit_between_live_requests_adds_no_wait(self):
        with TemporaryCache() as root:
            write_cache(root, 'ENR-4.1', VALID_BODY['ENR-4.1'])
            pages = ['ENR-2.1', 'ENR-4.1', 'ENR-5.1']
            responses = [(200, VALID_BODY['ENR-2.1']),
                         (200, VALID_BODY['ENR-5.1'])]
            result, opener, sleeper = run(pages, responses, cache_root=root)
            self.assertEqual(len(opener.calls), 2)
            self.assertEqual(sleeper.calls, [2.0])
            self.assertEqual([p['page'] for p in result['cached']],
                             ['ENR-4.1'])

    def test_limit_counts_live_requests(self):
        pages = ['ENR-2.1', 'ENR-4.1', 'ENR-5.1']
        responses = [(200, VALID_BODY['ENR-2.1']),
                     (200, VALID_BODY['ENR-4.1'])]
        with TemporaryCache() as root:
            result, opener, _ = run(pages, responses, cache_root=root,
                                    limit=2)
            self.assertEqual(len(opener.calls), 2)
            self.assertEqual(result['not_attempted'], ['ENR-5.1'])

    def test_limit_counts_failed_requests(self):
        pages = ['ENR-2.1', 'ENR-4.1']
        with TemporaryCache() as root:
            result, opener, _ = run(pages, [(404, b'')], cache_root=root,
                                    limit=1)
            self.assertEqual(len(opener.calls), 1)
            self.assertEqual(len(result['failed']), 1)
            self.assertEqual(result['not_attempted'], ['ENR-4.1'])

    def test_cache_hits_do_not_consume_limit(self):
        with TemporaryCache() as root:
            write_cache(root, 'ENR-2.1', VALID_BODY['ENR-2.1'])
            pages = ['ENR-2.1', 'ENR-4.1', 'ENR-5.1']
            result, opener, _ = run(
                pages, [(200, VALID_BODY['ENR-4.1'])], cache_root=root,
                limit=1)
            self.assertEqual([url for url, _ in opener.calls],
                             [fetch.page_url('ENR-4.1', AIRAC_DATE)])
            self.assertEqual([p['page'] for p in result['cached']],
                             ['ENR-2.1'])
            self.assertEqual(result['not_attempted'], ['ENR-5.1'])


class TestFailures(unittest.TestCase):

    def test_404_is_recorded_and_the_run_continues(self):
        with TemporaryCache() as root:
            result, opener, _ = run(
                ['ENR-2.1', 'ENR-4.1'],
                [(404, b'not found'), (200, VALID_BODY['ENR-4.1'])],
                cache_root=root)
            self.assertEqual(len(opener.calls), 2)
            self.assertFalse(result['aborted'])
            self.assertEqual(result['failed'][0]['page'], 'ENR-2.1')
            self.assertEqual(result['failed'][0]['status'], 404)
            self.assertEqual([p['page'] for p in result['fetched']],
                             ['ENR-4.1'])

    def test_403_and_429_abort_immediately(self):
        for status in (403, 429):
            with self.subTest(status=status), TemporaryCache() as root:
                pages = ['ENR-2.1', 'ENR-4.1', 'ENR-5.1']
                result, opener, _ = run(
                    pages, [(status, b'blocked'),
                            (200, VALID_BODY['ENR-4.1'])],
                    cache_root=root)
                self.assertEqual(len(opener.calls), 1)
                self.assertTrue(result['aborted'])
                self.assertEqual(result['failed'][0]['status'], status)
                self.assertEqual(result['not_attempted'],
                                 ['ENR-4.1', 'ENR-5.1'])

    def test_abort_skips_the_remaining_enr_pages(self):
        with TemporaryCache() as root:
            result, opener, _ = run(
                fetch.ENR_PAGES, [(429, b'blocked')], cache_root=root)
            self.assertEqual(len(opener.calls), 1)
            self.assertTrue(result['aborted'])
            self.assertEqual(result['not_attempted'],
                             list(fetch.ENR_PAGES[1:]))

    def test_five_consecutive_failures_abort(self):
        pages = ['ENR-2.1', 'ENR-4.1', 'ENR-5.1',
                 'AD-2.EGKR', 'AD-2.EGKK', 'menu']
        responses = [(500, b'error')] * 5 + [(200, VALID_BODY['menu'])]
        with TemporaryCache() as root:
            result, opener, _ = run(pages, responses, cache_root=root)
            self.assertEqual(len(opener.calls), 5)
            self.assertTrue(result['aborted'])
            self.assertEqual(result['not_attempted'], ['menu'])
            self.assertEqual(len(result['failed']), 5)

    def test_success_resets_consecutive_failure_count(self):
        pages = ['ENR-2.1', 'ENR-4.1', 'ENR-5.1', 'AD-2.EGKR',
                 'AD-2.EGKK', 'menu', 'ENR-2.1', 'ENR-4.1',
                 'ENR-5.1', 'AD-2.EGKR']
        responses = ([(500, b'error')] * 4
                     + [(200, VALID_BODY['AD-2.EGKK'])]
                     + [(500, b'error')] * 4
                     + [(200, VALID_BODY['AD-2.EGKR'])])
        with TemporaryCache() as root:
            result, opener, _ = run(pages, responses, cache_root=root)
            self.assertEqual(len(opener.calls), 10)
            self.assertFalse(result['aborted'])
            self.assertEqual(len(result['failed']), 8)
            self.assertEqual(len(result['fetched']), 2)
            self.assertEqual(result['not_attempted'], [])

    def test_timeouts_and_connection_errors_count_as_failures(self):
        errors = [TimeoutError('timed out'),
                  urllib.error.URLError('connection refused')]
        with TemporaryCache() as root:
            result, opener, _ = run(
                ['ENR-2.1', 'ENR-4.1'], errors, cache_root=root)
            self.assertEqual(len(opener.calls), 2)
            self.assertEqual(len(result['failed']), 2)
            self.assertIsNone(result['failed'][0]['status'])
            self.assertIn('timed out', result['failed'][0]['error'])
            self.assertIn('connection refused', result['failed'][1]['error'])
            self.assertFalse(result['aborted'])

    def test_five_consecutive_timeouts_abort(self):
        pages = ['ENR-2.1', 'ENR-4.1', 'ENR-5.1',
                 'AD-2.EGKR', 'AD-2.EGKK', 'menu']
        responses = [TimeoutError('timed out')] * 5
        with TemporaryCache() as root:
            result, opener, _ = run(pages, responses, cache_root=root)
            self.assertEqual(len(opener.calls), 5)
            self.assertTrue(result['aborted'])
            self.assertEqual(result['not_attempted'], ['menu'])

    def test_read_error_is_a_failure_and_the_run_continues(self):
        responses = [ReadErrorResponse(http.client.IncompleteRead(b'part')),
                     (200, VALID_BODY['ENR-4.1'])]
        with TemporaryCache() as root:
            result, opener, _ = run(
                ['ENR-2.1', 'ENR-4.1'], responses, cache_root=root)
            self.assertEqual(len(opener.calls), 2)
            self.assertFalse(result['aborted'])
            self.assertEqual(len(result['failed']), 1)
            self.assertEqual(result['failed'][0]['page'], 'ENR-2.1')
            self.assertEqual(result['failed'][0]['status'], 200)
            self.assertIn('IncompleteRead', result['failed'][0]['error'])
            self.assertFalse(fetch.cache_path(
                root, AIRAC_DATE, 'ENR-2.1').exists())
            self.assertEqual([p['page'] for p in result['fetched']],
                             ['ENR-4.1'])
            self.assertTrue(responses[0].closed)

    def test_read_errors_count_towards_the_consecutive_failure_limit(self):
        pages = ['ENR-2.1', 'ENR-4.1', 'ENR-5.1',
                 'AD-2.EGKR', 'AD-2.EGKK', 'menu']
        responses = [ReadErrorResponse(TimeoutError('read timed out'))
                     for _ in pages[:5]]
        with TemporaryCache() as root:
            result, opener, _ = run(pages, responses, cache_root=root)
            self.assertEqual(len(opener.calls), 5)
            self.assertTrue(result['aborted'])
            self.assertEqual(result['not_attempted'], ['menu'])
            self.assertEqual(len(result['failed']), 5)
            self.assertTrue(all(entry['status'] == 200
                                for entry in result['failed']))
            self.assertTrue(all(response.closed for response in responses))

    def test_error_body_is_never_written(self):
        secret = b'TOP SECRET ERROR BODY'
        with TemporaryCache() as root:
            result, _, _ = run(
                ['ENR-2.1'], [(500, secret)], cache_root=root)
            path = fetch.cache_path(root, AIRAC_DATE, 'ENR-2.1')
            self.assertFalse(path.exists())
            self.assertFalse(path.with_name(path.name + '.part').exists())
            failures_text = (
                fetch.cache_directory(root, AIRAC_DATE) / 'fetch_failures.json'
            ).read_text(encoding='utf-8')
            self.assertNotIn('TOP SECRET', failures_text)
            self.assertEqual(len(result['failed']), 1)

    def test_failure_file_records_page_url_status_and_time(self):
        with TemporaryCache() as root:
            run(['ENR-2.1'], [(404, b'')], cache_root=root)
            failures = json.loads(
                (fetch.cache_directory(root, AIRAC_DATE)
                 / 'fetch_failures.json').read_text(encoding='utf-8'))
            entry = failures['failures'][0]
            self.assertEqual(entry['page'], 'ENR-2.1')
            self.assertEqual(entry['url'], fetch.page_url('ENR-2.1', AIRAC_DATE))
            self.assertEqual(entry['status'], 404)
            self.assertIsNone(entry['error'])
            self.assertIn('timestamp', entry)


class TestRealOpenerIsNotUsed(unittest.TestCase):

    def test_fake_opener_means_urlopen_is_never_called(self):
        pages = ['ENR-2.1', 'ENR-4.1']
        with TemporaryCache() as root, mock.patch(
                'eaip.fetch.urllib.request.urlopen',
                side_effect=AssertionError('the real urllib opener was used')):
            result, opener, _ = run(
                pages,
                [(200, VALID_BODY['ENR-2.1']),
                 (200, VALID_BODY['ENR-4.1'])],
                cache_root=root)
            self.assertEqual(len(opener.calls), 2)
            self.assertEqual(len(result['fetched']), 2)

    def test_default_opener_uses_identifying_ua_and_60s_timeout(self):
        with TemporaryCache() as root, mock.patch(
                'eaip.fetch.urllib.request.urlopen') as urlopen:
            urlopen.return_value = FakeResponse(200, VALID_BODY['ENR-2.1'])
            fetch.fetch_pages(['ENR-2.1'], eaip_date=AIRAC_DATE,
                              cache_root=root, sleep=FakeSleep())
            request, = urlopen.call_args.args
            self.assertEqual(urlopen.call_args.kwargs['timeout'], 60.0)
            self.assertTrue(request.get_header('User-agent'))
            self.assertIn('eaip-lib', request.get_header('User-agent'))
            self.assertEqual(len(urlopen.call_args_list), 1)


class TemporaryCache:
    def __enter__(self):
        import tempfile
        self._context = tempfile.TemporaryDirectory()
        return pathlib.Path(self._context.name)

    def __exit__(self, *exc):
        self._context.cleanup()
        return False


if __name__ == '__main__':
    unittest.main()

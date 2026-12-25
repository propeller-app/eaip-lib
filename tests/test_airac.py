import datetime
import unittest
from unittest import mock

import eaip


# Known 2026 AIRAC effective dates (Thursdays, 28-day cycles).
AIRAC_SEQUENCE_2026 = [
    datetime.date(2026, 1, 22),
    datetime.date(2026, 2, 19),
    datetime.date(2026, 3, 19),
    datetime.date(2026, 4, 16),
    datetime.date(2026, 5, 14),
    datetime.date(2026, 6, 11),
    datetime.date(2026, 7, 9),
    datetime.date(2026, 8, 6),
    datetime.date(2026, 9, 3),
    datetime.date(2026, 10, 1),
    datetime.date(2026, 10, 29),
    datetime.date(2026, 11, 26),
    datetime.date(2026, 12, 24),
]

EPOCH = datetime.date(2026, 10, 29)


def at_midnight(*args) -> datetime.datetime:
    return datetime.datetime(*args)


class TestAiracEffectiveDate(unittest.TestCase):

    def test_epoch_is_effective(self):
        self.assertEqual(eaip.airac_effective_date(EPOCH), at_midnight(2026, 10, 29))

    def test_epoch_next(self):
        self.assertEqual(eaip.next_airac_date(EPOCH), at_midnight(2026, 11, 26))

    def test_day_before_cycle_start(self):
        self.assertEqual(eaip.airac_effective_date(datetime.date(2026, 10, 28)),
                         at_midnight(2026, 10, 1))

    def test_day_after_cycle_start(self):
        self.assertEqual(eaip.airac_effective_date(datetime.date(2026, 10, 30)),
                         at_midnight(2026, 10, 29))

    def test_2026_sequence_effective(self):
        for day in AIRAC_SEQUENCE_2026:
            with self.subTest(day=day):
                self.assertEqual(eaip.airac_effective_date(day),
                                 at_midnight(day.year, day.month, day.day))

    def test_2026_sequence_next(self):
        for day, following in zip(AIRAC_SEQUENCE_2026, AIRAC_SEQUENCE_2026[1:]):
            with self.subTest(day=day):
                self.assertEqual(eaip.next_airac_date(day),
                                 at_midnight(following.year, following.month, following.day))

    def test_across_year_boundary(self):
        self.assertEqual(eaip.next_airac_date(datetime.date(2026, 12, 24)),
                         at_midnight(2027, 1, 21))
        self.assertEqual(eaip.airac_effective_date(datetime.date(2027, 1, 20)),
                         at_midnight(2026, 12, 24))

    def test_before_epoch(self):
        # 2026-01-22 is itself an AIRAC date, ten cycles before the epoch.
        self.assertEqual(eaip.airac_effective_date(datetime.date(2026, 1, 22)),
                         at_midnight(2026, 1, 22))
        self.assertEqual(eaip.next_airac_date(datetime.date(2026, 1, 22)),
                         at_midnight(2026, 2, 19))
        # Day before that: the previous cycle, still before the epoch.
        self.assertEqual(eaip.airac_effective_date(datetime.date(2026, 1, 21)),
                         at_midnight(2025, 12, 25))
        self.assertEqual(eaip.next_airac_date(datetime.date(2026, 1, 21)),
                         at_midnight(2026, 1, 22))

    def test_date_and_datetime_inputs_agree(self):
        for day in AIRAC_SEQUENCE_2026:
            as_datetime = at_midnight(day.year, day.month, day.day)
            with self.subTest(day=day):
                self.assertEqual(eaip.airac_effective_date(day),
                                 eaip.airac_effective_date(as_datetime))
                self.assertEqual(eaip.next_airac_date(day),
                                 eaip.next_airac_date(as_datetime))

    def test_returns_naive_midnight_datetime(self):
        for func in (eaip.airac_effective_date, eaip.next_airac_date):
            with self.subTest(func=func.__name__):
                result = func(datetime.date(2026, 10, 30))
                self.assertIsInstance(result, datetime.datetime)
                self.assertIsNone(result.tzinfo)
                self.assertEqual(result.time(), datetime.time(0, 0))


MENU_HTML = """<html><body>
<div id="AD-2details">
  <div class="Hx"><a id="EGKRplus">EGKR</a></div>
  <div class="Hx"><a id="EGLLplus">EGLL</a></div>
</div>
</body></html>"""


class _FakeResponse:
    """Minimal stand-in for an ``aiohttp`` response context manager."""

    def __init__(self, body=MENU_HTML):
        self._body = body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False

    async def text(self):
        return self._body


class _FakeSession:
    """Records requested URLs and returns the fake menu page."""

    def __init__(self, requested_urls):
        self.requested_urls = requested_urls

    def get(self, url):
        self.requested_urls.append(url)
        return _FakeResponse()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False


class TestLatestReleaseDiscovery(unittest.IsolatedAsyncioTestCase):
    """
    ``__get_current_version`` uses AIRAC arithmetic only: it returns the
    current effective date and makes no HTTP request.
    """

    async def _discover(self, today):
        lookup = getattr(eaip, '__get_current_version')
        no_http = mock.Mock(side_effect=AssertionError(
            'latest-release discovery must not make an HTTP request'))
        with mock.patch.object(eaip, '_today', return_value=today):
            with mock.patch.object(eaip.aiohttp, 'ClientSession', no_http):
                result = await lookup()
        self.assertEqual(no_http.call_count, 0)
        return result

    async def test_day_before_boundary(self):
        result = await self._discover(datetime.date(2026, 11, 25))
        self.assertEqual(result, at_midnight(2026, 10, 29))

    async def test_day_of_boundary(self):
        result = await self._discover(datetime.date(2026, 11, 26))
        self.assertEqual(result, at_midnight(2026, 11, 26))

    async def test_day_after_boundary(self):
        result = await self._discover(datetime.date(2026, 11, 27))
        self.assertEqual(result, at_midnight(2026, 11, 26))

    async def test_year_end(self):
        cases = (
            (datetime.date(2026, 12, 24), datetime.datetime(2026, 12, 24)),
            (datetime.date(2026, 12, 25), datetime.datetime(2026, 12, 24)),
            (datetime.date(2027, 1, 20), datetime.datetime(2026, 12, 24)),
            (datetime.date(2027, 1, 21), datetime.datetime(2027, 1, 21)),
            (datetime.date(2027, 1, 22), datetime.datetime(2027, 1, 21)),
        )
        for today, expected in cases:
            with self.subTest(today=today):
                self.assertEqual(await self._discover(today), expected)

    async def test_eaip_date_override_skips_discovery(self):
        requested_urls = []
        lookup = mock.AsyncMock(side_effect=AssertionError(
            'explicit eaip_date must not discover the latest release'))
        with mock.patch.object(eaip, '__get_current_version', lookup):
            with mock.patch.object(
                    eaip.aiohttp, 'ClientSession',
                    side_effect=lambda: _FakeSession(requested_urls)):
                icaos = await eaip.get_airfields_icao(
                    eaip_date=datetime.datetime(2026, 1, 22))
        self.assertEqual(icaos, ['EGKR', 'EGLL'])
        self.assertEqual(lookup.await_count, 0)
        self.assertEqual(requested_urls,
                         [eaip.EAIP_MENU_URL.format('2026-01-22')])


if __name__ == '__main__':
    unittest.main()

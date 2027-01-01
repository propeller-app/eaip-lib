"""Fetch eAIP pages into an AIRAC-keyed cache, one request at a time.

This module is the only part of the library intended for the fetch command.
It is deliberately synchronous and offline-testable: :func:`fetch_pages` takes
an injectable ``opener`` and ``sleep`` so tests never touch the network.

Pages are named by strings: ``menu``, ``ENR-1.6``, ``ENR-2.1``,
``ENR-2.2``, ``ENR-3.1``, ``ENR-3.2``, ``ENR-4.1``, ``ENR-4.4``,
``ENR-5.1``, ``ENR-5.2``, ``ENR-5.3``, ``ENR-5.5``, ``ENR-5.6``,
``ENR-6`` (the chart index), ``ENR-6-18`` (the chart PDF linked from it)
and ``AD-2.<ICAO>``. Cache filenames match the saved fixtures, for example
``EG-AD-2.EGKR.html``, ``EG-ENR-2.1.html`` and ``EG-ENR-6-18.pdf``.
"""

import datetime
import hashlib
import json
import os
import pathlib
import re
import time
import typing
import urllib.error
import urllib.request
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from eaip.amendments import remove_noncurrent_amendments

from eaip import (EAIP_AIRFIELD_URL, EAIP_AIRSPACES_URL, EAIP_MENU_URL,
                  airac_effective_date, get_formatted_date)

ENR16_URL = 'https://www.aurora.nats.co.uk/htmlAIP/Publications/{0}-AIRAC/html/eAIP/EG-ENR-1.6-en-GB.html'
"""URL format for the ENR-1.6 radar services and procedures page; ``{0}`` is the date."""

ENR22_URL = 'https://www.aurora.nats.co.uk/htmlAIP/Publications/{0}-AIRAC/html/eAIP/EG-ENR-2.2-en-GB.html'
"""URL format for the ENR-2.2 military aerodrome traffic zones page; ``{0}`` is the date."""

ENR31_URL = 'https://www.aurora.nats.co.uk/htmlAIP/Publications/{0}-AIRAC/html/eAIP/EG-ENR-3.1-en-GB.html'
"""URL format for the ENR-3.1 conventional navigation routes page; ``{0}`` is the date."""

ENR32_URL = 'https://www.aurora.nats.co.uk/htmlAIP/Publications/{0}-AIRAC/html/eAIP/EG-ENR-3.2-en-GB.html'
"""URL format for the ENR-3.2 area navigation routes page; ``{0}`` is the date."""

ENR41_URL = 'https://www.aurora.nats.co.uk/htmlAIP/Publications/{0}-AIRAC/html/eAIP/EG-ENR-4.1-en-GB.html'
"""URL format for the ENR-4.1 radio navigation aids page; ``{0}`` is the date."""

ENR44_URL = 'https://www.aurora.nats.co.uk/htmlAIP/Publications/{0}-AIRAC/html/eAIP/EG-ENR-4.4-en-GB.html'
"""URL format for the ENR-4.4 significant point name-code designators page; ``{0}`` is the date."""

ENR51_URL = 'https://www.aurora.nats.co.uk/htmlAIP/Publications/{0}-AIRAC/html/eAIP/EG-ENR-5.1-en-GB.html'
"""URL format for the ENR-5.1 prohibited/restricted/danger areas page; ``{0}`` is the date."""

ENR52_URL = 'https://www.aurora.nats.co.uk/htmlAIP/Publications/{0}-AIRAC/html/eAIP/EG-ENR-5.2-en-GB.html'
"""URL format for the ENR-5.2 military exercise and training areas page; ``{0}`` is the date."""

ENR53_URL = 'https://www.aurora.nats.co.uk/htmlAIP/Publications/{0}-AIRAC/html/eAIP/EG-ENR-5.3-en-GB.html'
"""URL format for the ENR-5.3 other areas of activity page; ``{0}`` is the date."""

ENR55_URL = 'https://www.aurora.nats.co.uk/htmlAIP/Publications/{0}-AIRAC/html/eAIP/EG-ENR-5.5-en-GB.html'
"""URL format for the ENR-5.5 aerial sporting and recreational activities page; ``{0}`` is the date."""

ENR56_URL = 'https://www.aurora.nats.co.uk/htmlAIP/Publications/{0}-AIRAC/html/eAIP/EG-ENR-5.6-en-GB.html'
"""URL format for the ENR-5.6 other activities page; ``{0}`` is the date."""

ENR6_URL = 'https://www.aurora.nats.co.uk/htmlAIP/Publications/{0}-AIRAC/html/eAIP/EG-ENR-6-en-GB.html'
"""URL format for the ENR 6 chart index; ``{0}`` is the date."""

ENR618_PAGE = 'ENR-6-18'
"""ENR 6-18 chart PDF page name."""

USER_AGENT = 'eaip-lib/0.0.1 (+https://github.com/propeller-app/eaip-lib)'
"""Identifying User-Agent sent with live requests."""

HTTP_TIMEOUT = 60.0
"""Default per-request timeout, in seconds."""

PUBLICATIONS_URL = 'https://nats-uk.ead-it.com/cms-nats/opencms/en/Publications/AIP/'
"""UK eAIP publication listing page linking to published HTML eAIPs."""

MAX_CONSECUTIVE_FAILURES = 5
"""Abort after this many consecutive failed live requests."""

ENR_PAGES = ('ENR-1.6', 'ENR-2.1', 'ENR-2.2', 'ENR-3.1', 'ENR-3.2',
             'ENR-4.1', 'ENR-4.4', 'ENR-5.1', 'ENR-5.2', 'ENR-5.3',
             'ENR-5.5', 'ENR-5.6')
"""ENR HTML pages fetched by name; filenames are ``EG-<page>.html``."""

CHART_PAGES = ('ENR-6', ENR618_PAGE)
"""ENR 6 index and the dynamically linked ENR 6-18 chart PDF."""

_REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


def default_cache_root() -> pathlib.Path:
    """Return the repo-local cache directory, ``<repo>/.cache/eaip-lib``."""
    return _REPO_ROOT / '.cache' / 'eaip-lib'


def resolve_date(
        eaip_date: typing.Union[str, datetime.date, datetime.datetime, None] = None
) -> datetime.datetime:
    """
    Resolve and validate an eAIP date.

    ``None`` means the latest AIRAC effective date
    (:func:`eaip.airac_effective_date`). Strings must be ``YYYY-MM-DD``.
    An explicit date that is not an AIRAC effective date raises
    :class:`ValueError`; no confirmation request is made.

    :param eaip_date: Date override, or ``None`` for the latest AIRAC date.
    :return: Naive midnight ``datetime.datetime``.
    """
    if eaip_date is None:
        return airac_effective_date()

    if isinstance(eaip_date, str):
        try:
            day = datetime.datetime.strptime(eaip_date, '%Y-%m-%d').date()
        except ValueError:
            raise ValueError(
                f'Invalid eAIP date {eaip_date!r}; expected YYYY-MM-DD') from None
    elif isinstance(eaip_date, datetime.datetime):
        day = eaip_date.date()
    elif isinstance(eaip_date, datetime.date):
        day = eaip_date
    else:
        raise TypeError(
            'eaip_date must be a date, datetime, YYYY-MM-DD string or None, '
            f'not {type(eaip_date).__name__}')

    if airac_effective_date(day).date() != day:
        raise ValueError(
            f'{day.isoformat()} is not an AIRAC effective date')
    return datetime.datetime(day.year, day.month, day.day)


def _icao_from_page(page: str) -> str:
    if not page.startswith('AD-2.') or len(page) == len('AD-2.'):
        raise ValueError(f'Invalid AD 2 page name {page!r}')
    return page[len('AD-2.'):]


def page_filename(page: str) -> str:
    """
    Return the cache filename for a page name.

    :param page: ``menu``, an ENR page or ``AD-2.<ICAO>``.
    :return: Filename matching the saved fixtures.
    """
    if page == 'menu':
        return 'EG-menu-en-GB.html'
    if page == 'ENR-6':
        return 'EG-ENR-6.html'
    if page == ENR618_PAGE:
        return 'EG-ENR-6-18.pdf'
    if page in ENR_PAGES:
        return f'EG-{page}.html'
    if page.startswith('AD-2.'):
        return f'EG-AD-2.{_icao_from_page(page)}.html'
    raise ValueError(f'Unknown page name {page!r}')


def page_url(
        page: str,
        eaip_date: typing.Union[str, datetime.date, datetime.datetime, None] = None
) -> str:
    """
    Return the live URL for a page.

    :param page: ``menu``, an ENR page or ``AD-2.<ICAO>``.
    :param eaip_date: Date override, or ``None`` for the latest AIRAC date.
    :return: Absolute URL.
    """
    date_text = get_formatted_date(resolve_date(eaip_date))
    if page == 'menu':
        return EAIP_MENU_URL.format(date_text)
    if page == 'ENR-1.6':
        return ENR16_URL.format(date_text)
    if page == 'ENR-2.1':
        return EAIP_AIRSPACES_URL.format(date_text)
    if page == 'ENR-2.2':
        return ENR22_URL.format(date_text)
    if page == 'ENR-3.1':
        return ENR31_URL.format(date_text)
    if page == 'ENR-3.2':
        return ENR32_URL.format(date_text)
    if page == 'ENR-4.1':
        return ENR41_URL.format(date_text)
    if page == 'ENR-4.4':
        return ENR44_URL.format(date_text)
    if page == 'ENR-5.1':
        return ENR51_URL.format(date_text)
    if page == 'ENR-5.2':
        return ENR52_URL.format(date_text)
    if page == 'ENR-5.3':
        return ENR53_URL.format(date_text)
    if page == 'ENR-5.5':
        return ENR55_URL.format(date_text)
    if page == 'ENR-5.6':
        return ENR56_URL.format(date_text)
    if page == 'ENR-6':
        return ENR6_URL.format(date_text)
    if page == ENR618_PAGE:
        return ENR6_URL.format(date_text)
    if page.startswith('AD-2.'):
        return EAIP_AIRFIELD_URL.format(date_text, _icao_from_page(page))
    raise ValueError(f'Unknown page name {page!r}')


def page_urls(
        eaip_date: typing.Union[str, datetime.date, datetime.datetime, None] = None,
        icaos: typing.Iterable[str] = ()) -> typing.Dict[str, str]:
    """
    Return a mapping of page name to URL.

    Includes ``menu`` and the ENR pages, plus one ``AD-2.<ICAO>`` entry
    per ICAO passed in ``icaos``.

    :param eaip_date: Date override, or ``None`` for the latest AIRAC date.
    :param icaos: ICAO codes whose AD 2 pages should be included.
    :return: ``{page_name: url}``.
    """
    date = resolve_date(eaip_date)
    urls = {page: page_url(page, date) for page in ('menu',) + ENR_PAGES}
    for icao in icaos:
        page = f'AD-2.{icao}'
        urls[page] = page_url(page, date)
    return urls


_MENU_AD2_ID = re.compile(r'^AD-2\.([A-Z]{2}[A-Z0-9]{2})$')
_MENU_AD2_DETAILS = re.compile(r'^AD-2\.([A-Z]{2}[A-Z0-9]{2})details$')
_MENU_AD2_HREF = re.compile(
    r'EG-AD-2\.([A-Z]{2}[A-Z0-9]{2})-en-GB\.html')


def parse_menu_icaos(
        html: typing.Union[str, bytes]) -> typing.List[str]:
    """
    Return the AD 2 ICAO codes in a menu page, sorted and de-duplicated.

    The menu fixture puts each aerodrome's link and detail container in
    ``AD-2.<ICAO>`` and ``AD-2.<ICAO>details`` ids under ``AD-2details``.
    Ids and ``EG-AD-2.<ICAO>-en-GB.html`` links are both read, so whitespace
    between elements does not matter. If the container id changes, the whole
    document is searched instead.

    :param html: Raw menu HTML as text or bytes.
    :return: Sorted unique ICAO codes, for example ``['EGKA', 'EGKK']``.
    """
    if not html:
        return []
    soup = remove_noncurrent_amendments(
        BeautifulSoup(html, 'html.parser'))
    container = soup.find(id='AD-2details') or soup
    codes = set()
    for element in container.find_all(id=True):
        element_id = element.get('id') or ''
        match = (_MENU_AD2_ID.match(element_id)
                 or _MENU_AD2_DETAILS.match(element_id))
        if match:
            codes.add(match.group(1).upper())
    for link in container.find_all('a', href=True):
        match = _MENU_AD2_HREF.search(link.get('href') or '')
        if match:
            codes.add(match.group(1).upper())
    return sorted(codes)


def looks_like_page(page: str, content: bytes) -> bool:
    """
    Return whether downloaded or cached bytes look like the requested page.

    The checks are derived from the saved fixtures: an AD 2 page carries the
    heading id of its own ICAO (``AD-2.EGKR``), and an ENR page carries the
    section id (``ENR-2.1``). The menu must contain at least one AD 2 ICAO
    code, as found by :func:`parse_menu_icaos`. They are deliberately cheap
    and strict enough that one fixture fails another page's check.

    :param page: ``menu``, an ENR page or ``AD-2.<ICAO>``.
    :param content: Raw response or cache bytes.
    :return: ``True`` if the content looks like ``page``.
    """
    if not content:
        return False
    content = bytes(content)
    if page == 'menu':
        return bool(parse_menu_icaos(content))
    if page == ENR618_PAGE:
        return content.startswith(b'%PDF-')
    if page == 'ENR-6':
        return b'id="ENR-6"' in content
    if page in ENR_PAGES:
        return f'id="{page}"'.encode('ascii') in content
    if page.startswith('AD-2.'):
        icao = _icao_from_page(page)
        return f'id="AD-2.{icao}"'.encode('ascii') in content
    return False


def cache_directory(
        cache_root: typing.Union[str, pathlib.Path],
        eaip_date: typing.Union[str, datetime.date, datetime.datetime, None] = None
) -> pathlib.Path:
    """Return ``<cache_root>/<YYYY-MM-DD>`` for a validated eAIP date."""
    return pathlib.Path(cache_root) / get_formatted_date(resolve_date(eaip_date))


def cache_path(
        cache_root: typing.Union[str, pathlib.Path],
        eaip_date: typing.Union[str, datetime.date, datetime.datetime, None],
        page: str) -> pathlib.Path:
    """Return the cache path of a page, without checking whether it exists."""
    return cache_directory(cache_root, eaip_date) / page_filename(page)


def read_cached_page(
        cache_root: typing.Union[str, pathlib.Path],
        eaip_date: typing.Union[str, datetime.date, datetime.datetime, None],
        page: str) -> typing.Optional[bytes]:
    """
    Return cached bytes for a page, or ``None``.

    A file counts as a cache hit only if it exists and passes
    :func:`looks_like_page`; an invalid cached file is treated as a miss.
    """
    try:
        content = cache_path(cache_root, eaip_date, page).read_bytes()
    except OSError:
        return None
    return content if looks_like_page(page, content) else None


class PublicationListingError(RuntimeError):
    """Raised when the eAIP publication listing cannot be fetched or parsed."""


_MONTHS = {
    'jan': 1, 'january': 1, 'feb': 2, 'february': 2,
    'mar': 3, 'march': 3, 'apr': 4, 'april': 4,
    'may': 5, 'jun': 6, 'june': 6, 'jul': 7, 'july': 7,
    'aug': 8, 'august': 8, 'sep': 9, 'sept': 9, 'september': 9,
    'oct': 10, 'october': 10, 'nov': 11, 'november': 11,
    'dec': 12, 'december': 12,
}
_ISO_DATE = re.compile(r'(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)')
_PRINTED_DATE = re.compile(
    r'(?<!\d)(\d{1,2})\s+([A-Za-z]{3,9})\.?(?:\s+|\s*,\s*)(\d{4})(?!\d)')
_PUBLICATION_LINK = re.compile(
    r'htmlAIP/Publications/(\d{4})-(\d{2})-(\d{2})-AIRAC/',
    re.IGNORECASE)


def _valid_date(year: str, month: str, day: str) -> typing.Optional[str]:
    try:
        day_value = datetime.date(int(year), int(month), int(day))
    except ValueError:
        return None
    return day_value.isoformat()


def _dates_in_text(text: str) -> typing.List[str]:
    dates = []
    for match in _ISO_DATE.finditer(text or ''):
        value = _valid_date(match.group(1), match.group(2), match.group(3))
        if value:
            dates.append(value)
    for match in _PRINTED_DATE.finditer(text or ''):
        month = _MONTHS.get(match.group(2).lower())
        if month is None:
            continue
        value = _valid_date(match.group(3), str(month), match.group(1))
        if value:
            dates.append(value)
    return dates


def parse_published_dates(
        html: typing.Union[str, bytes],
        source_url: str = PUBLICATIONS_URL) -> typing.List[dict]:
    """
    Parse effective dates listed in an eAIP publication page.

    Only dates present in the listing are returned; no AIRAC arithmetic is
    used. Publication links such as
    ``htmlAIP/Publications/2026-12-24-AIRAC/html/index-en-GB.html`` are the
    primary source, so links to a publication schedule or explanatory example
    URLs are not treated as published issues. Pages without publication links
    fall back to dates in list/table/option rows and link text.

    :param html: Listing page HTML as text or bytes.
    :param source_url: Listing page URL stored on each entry.
    :return: Entries sorted newest first, each with ``date`` (ISO
        ``YYYY-MM-DD``), ``source_url`` and ``listed_url`` (link or ``None``).
    """
    if not html:
        return []
    soup = BeautifulSoup(html, 'html.parser')

    def add(target: dict, date_str: str,
            link_url: typing.Optional[str]) -> None:
        entry = target.get(date_str)
        if entry is None:
            target[date_str] = {
                'date': date_str,
                'source_url': source_url,
                'listed_url': link_url,
            }
        elif entry['listed_url'] is None and link_url:
            entry['listed_url'] = link_url

    linked = {}
    for link in soup.find_all('a', href=True):
        href = link.get('href') or ''
        match = _PUBLICATION_LINK.search(href)
        if not match:
            continue
        link_text = link.get_text(' ', strip=True).lower()
        if 'example' in link_text:
            continue
        date_str = _valid_date(
            match.group(1), match.group(2), match.group(3))
        if date_str:
            add(linked, date_str, href)
    if linked:
        return sorted(
            linked.values(), key=lambda entry: entry['date'], reverse=True)

    found = {}
    containers = list(soup.find_all(['tr', 'li', 'option', 'dt', 'dd']))
    for tag in soup.find_all(True):
        ident = ' '.join([
            str(tag.get('id') or ''),
            ' '.join(tag.get('class') or []),
        ]).lower()
        if any(word in ident for word in (
                'publication', 'issue', 'archive', 'effective', 'date',
                'listing', 'release')):
            if tag not in containers:
                containers.append(tag)
    for tag in containers:
        text = tag.get_text(' ', strip=True)
        dates = _dates_in_text(text)
        if not dates:
            continue
        links = tag.find_all('a', href=True)
        for date_str in dates:
            link_url = None
            for link in links:
                href = link.get('href') or ''
                if date_str in href or date_str in link.get_text(' ', strip=True):
                    link_url = href
                    break
            add(found, date_str, link_url)

    for link in soup.find_all('a', href=True):
        text = link.get_text(' ', strip=True)
        if not _dates_in_text(text):
            continue
        href = link.get('href') or ''
        for date_str in _dates_in_text(text):
            add(found, date_str, href)

    return sorted(found.values(), key=lambda entry: entry['date'], reverse=True)


def classify_published_dates(
        entries: typing.Iterable[dict],
        today: typing.Union[datetime.date, datetime.datetime, None] = None
) -> typing.List[dict]:
    """
    Add a ``status`` (``current``/``future``/``past``) to listed entries.

    ``current`` is the latest listed date on or before ``today``; earlier
    dates are ``past`` and later dates are ``future``. If every listed date
    is in the future, all are ``future``. No unlisted date is synthesised.
    """
    if today is None:
        today = datetime.date.today()
    if isinstance(today, datetime.datetime):
        today = today.date()
    items = [dict(entry) for entry in entries]
    dated = []
    for item in items:
        try:
            day = datetime.date.fromisoformat(item['date'])
        except (KeyError, TypeError, ValueError):
            continue
        dated.append((item, day))
    eligible = [day for _, day in dated if day <= today]
    current_day = max(eligible) if eligible else None
    for item, day in dated:
        if current_day is not None and day == current_day:
            item['status'] = 'current'
        elif day > today:
            item['status'] = 'future'
        else:
            item['status'] = 'past'
    return [item for item in items if 'status' in item]


def _count_cached_pages(cache_root, date_text: str) -> int:
    directory = pathlib.Path(cache_root) / date_text
    try:
        children = list(directory.iterdir())
    except OSError:
        return 0
    return sum(1 for child in children
               if child.is_file() and child.name.startswith('EG-')
               and not child.name.endswith('.part'))


def _publication_url_check(
        date_text: str,
        listed_url: typing.Optional[str],
        source_url: str) -> typing.Tuple[typing.Optional[str], bool, typing.Optional[str]]:
    try:
        menu_url = page_url('menu', date_text)
        for page in ('ENR-1.6', 'ENR-2.1', 'ENR-5.6'):
            page_url(page, date_text)
        page_url('AD-2.EGKK', date_text)
    except (TypeError, ValueError) as exc:
        return None, False, f'--date {date_text} would not work: {exc}'
    expected = (
        f'https://www.aurora.nats.co.uk/htmlAIP/Publications/'
        f'{date_text}-AIRAC/')
    if not menu_url.startswith(expected):
        return (menu_url, False,
                f'--date URL {menu_url!r} does not match {expected!r}')
    if listed_url:
        resolved = urljoin(source_url, listed_url)
        if not resolved.startswith(expected):
            return (menu_url, False,
                    f'listed URL {resolved!r} does not match the --date '
                    f'publication URL pattern {expected!r}')
    return menu_url, True, None


def list_published_dates(
        cache_root: typing.Union[str, pathlib.Path, None] = None,
        today: typing.Union[datetime.date, datetime.datetime, None] = None,
        listing_url: str = PUBLICATIONS_URL,
        opener: typing.Callable[..., typing.Any] = None,
        timeout: float = HTTP_TIMEOUT) -> typing.List[dict]:
    """
    Fetch and parse the eAIP publication listing, then annotate each date.

    Each returned entry has ``date``, ``status``, ``cached``, ``source_url``,
    ``publication_url``, ``url_pattern_ok`` and, when the check fails,
    ``url_pattern_error``. Raises :class:`PublicationListingError` on fetch or
    parse failure.
    """
    opener = opener if opener is not None else _default_opener
    try:
        response = opener(listing_url, timeout=timeout)
    except urllib.error.HTTPError as exc:
        status = exc.code
        _close(exc)
        raise PublicationListingError(
            f'could not fetch eAIP publication listing {listing_url}: '
            f'HTTP {status}') from None
    except Exception as exc:
        raise PublicationListingError(
            f'could not fetch eAIP publication listing {listing_url}: '
            f'{str(exc) or type(exc).__name__}') from None
    try:
        status = _status_of(response)
        if status != 200:
            raise PublicationListingError(
                f'could not fetch eAIP publication listing {listing_url}: '
                f'HTTP {status}')
        try:
            body = response.read()
        except Exception as exc:
            raise PublicationListingError(
                f'could not read eAIP publication listing {listing_url}: '
                f'{str(exc) or type(exc).__name__}') from None
    finally:
        _close(response)

    entries = parse_published_dates(body, source_url=listing_url)
    if not entries:
        raise PublicationListingError(
            f'no usable publication dates found in eAIP publication listing '
            f'{listing_url}')
    entries = classify_published_dates(entries, today=today)
    root = pathlib.Path(cache_root) if cache_root is not None else default_cache_root()

    result = []
    for entry in entries:
        menu_url, ok, error = _publication_url_check(
            entry['date'], entry.get('listed_url'), listing_url)
        item = {
            'date': entry['date'],
            'status': entry['status'],
            'cached': _count_cached_pages(root, entry['date']) > 0,
            'source_url': listing_url,
            'publication_url': menu_url,
            'url_pattern_ok': ok,
        }
        if error:
            item['url_pattern_error'] = error
        result.append(item)
    return result


def _default_opener(url: str, timeout: float = HTTP_TIMEOUT):
    request = urllib.request.Request(
        url, headers={'User-Agent': USER_AGENT})
    return urllib.request.urlopen(request, timeout=timeout)


def _close(response) -> None:
    close = getattr(response, 'close', None)
    if close is not None:
        try:
            close()
        except Exception:
            pass


def _status_of(response) -> typing.Optional[int]:
    status = getattr(response, 'status', None)
    if status is None:
        getcode = getattr(response, 'getcode', None)
        if getcode is not None:
            status = getcode()
    return status


def _write_atomic(path: pathlib.Path, content: bytes) -> None:
    """Write to ``<name>.part``, then ``os.replace``; remove the part on error."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + '.part')
    try:
        with open(part, 'wb') as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(part, path)
    except BaseException:
        try:
            part.unlink()
        except FileNotFoundError:
            pass
        raise


def _read_json(path: pathlib.Path) -> dict:
    try:
        with open(path, encoding='utf-8') as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path: pathlib.Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'w', encoding='utf-8') as handle:
        json.dump(data, handle, indent=2, sort_keys=True)
        handle.write('\n')


def _now() -> str:
    return datetime.datetime.now(
        datetime.timezone.utc).isoformat(timespec='seconds')


def resolve_chart_url(root, date, page):
    """Resolve a chart page URL from the cached ENR 6 index."""
    if page != ENR618_PAGE:
        return page_url(page, date)
    index = read_cached_page(root, date, 'ENR-6')
    if index is None:
        raise ValueError('ENR-6 index is not cached or invalid')
    from eaip.enr618 import parse_enr6_chart_url
    return parse_enr6_chart_url(index, page_url('ENR-6', date))


def fetch_pages(
        pages: typing.Iterable[str],
        eaip_date: typing.Union[str, datetime.date, datetime.datetime, None] = None,
        cache_root: typing.Union[str, pathlib.Path, None] = None,
        opener: typing.Callable[..., typing.Any] = None,
        sleep: typing.Callable[[float], typing.Any] = None,
        delay: float = 2.0,
        limit: typing.Optional[int] = None,
        force: bool = False,
        timeout: float = HTTP_TIMEOUT) -> dict:
    """
    Fetch eAIP pages sequentially into an AIRAC-keyed cache.

    Pages are processed in the order given. Cache hits make no request and no
    wait; each live request after the first waits ``delay`` seconds first,
    including when the previous request failed. There are no retries.

    A page is a success only for HTTP 200 content that passes
    :func:`looks_like_page`; invalid content is never cached. A failed page is
    not cached, so a later run tries it again.

    The run aborts immediately on HTTP 403 or 429. Otherwise it aborts after
    five consecutive failures (timeouts and connection errors included); a
    successful download resets the count. ``limit`` counts live requests,
    successful or not, while cache hits do not consume it.

    ``manifest.json`` is merged with any existing manifest; per fetched page it
    records the URL, byte count, SHA-256 and fetch time. ``fetch_failures.json``
    records this run's failures (page, URL, status or error, timestamp) and
    never an HTTP error body.

    :param pages: Page names (``menu``, ENR pages, ``AD-2.<ICAO>``).
    :param eaip_date: Date override, or ``None`` for the latest AIRAC date.
    :param cache_root: Cache root; defaults to :func:`default_cache_root`.
    :param opener: Callable ``opener(url, timeout=...)`` returning a response
        with ``.status`` and ``.read()``; defaults to urllib.
    :param sleep: Callable taking seconds; defaults to :func:`time.sleep`.
    :param delay: Seconds between live requests.
    :param limit: Maximum live requests, or ``None`` for no limit.
    :param force: Ignore valid cache hits and re-download pages.
    :param timeout: Per-request timeout in seconds.
    :return: ``{eaip_date, fetched, cached, failed, not_attempted, aborted}``
        where ``failed`` entries hold ``page``, ``url``, ``status`` and
        ``error`` (one of the last two is ``None`` for an HTTP status vs an
        exception/invalid content).
    """
    date = resolve_date(eaip_date)
    date_text = get_formatted_date(date)
    root = pathlib.Path(cache_root) if cache_root is not None else default_cache_root()
    opener = opener if opener is not None else _default_opener
    sleep = sleep if sleep is not None else time.sleep

    if delay < 0:
        raise ValueError('delay must not be negative')
    if limit is not None and limit < 0:
        raise ValueError('limit must not be negative')

    page_list = list(pages)
    if ENR618_PAGE in page_list and 'ENR-6' not in page_list:
        page_list.insert(0, 'ENR-6')
    # Validate every page name before making any request.
    for page in page_list:
        page_filename(page)
        page_url(page, date)

    fetched = []
    cached = []
    failed = []
    not_attempted = []
    aborted = False
    abort_reason = None
    live_requests = 0
    consecutive_failures = 0
    manifest_path = cache_directory(root, date) / 'manifest.json'

    for index, page in enumerate(page_list):
        url = page_url(page, date)

        if not force:
            content = read_cached_page(root, date, page)
            if content is not None:
                if page == ENR618_PAGE:
                    try:
                        url = resolve_chart_url(root, date, page)
                    except ValueError:
                        saved = _read_json(manifest_path)
                        saved_pages = saved.get('pages')
                        saved_page = (saved_pages.get(page)
                                      if isinstance(saved_pages, dict)
                                      else None)
                        if (isinstance(saved_page, dict)
                                and saved_page.get('url')):
                            url = saved_page['url']
                cached.append({
                    'page': page,
                    'url': url,
                    'path': str(cache_path(root, date, page)),
                    'bytes': len(content),
                })
                continue

        if limit is not None and live_requests >= limit:
            not_attempted.append(page)
            continue

        if page == ENR618_PAGE:
            try:
                url = resolve_chart_url(root, date, page)
            except ValueError as exc:
                failure = {'page': page, 'url': url, 'status': None,
                           'error': str(exc)}
                failed.append(failure)
                consecutive_failures += 1
                if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    aborted = True
                    abort_reason = 'consecutive_failures'
                    not_attempted.extend(page_list[index + 1:])
                    break
                continue

        if live_requests:
            sleep(delay)
        live_requests += 1

        failure = None
        try:
            response = opener(url, timeout=timeout)
        except urllib.error.HTTPError as exc:
            _close(exc)
            failure = {'page': page, 'url': url,
                       'status': exc.code, 'error': None}
        except Exception as exc:
            failure = {'page': page, 'url': url, 'status': None,
                       'error': str(exc) or type(exc).__name__}
        else:
            read_error = None
            try:
                status = _status_of(response)
                if status == 200:
                    try:
                        content = response.read()
                    except Exception as exc:
                        # A timeout, reset or IncompleteRead while reading the
                        # body is a failed page, not a crash.
                        content = None
                        read_error = str(exc) or type(exc).__name__
                else:
                    # Never read or write an HTTP error body.
                    content = None
            finally:
                _close(response)

            if read_error is not None:
                failure = {'page': page, 'url': url,
                           'status': status, 'error': read_error}
            elif status != 200:
                failure = {'page': page, 'url': url,
                           'status': status, 'error': None}
            elif not looks_like_page(page, content):
                failure = {
                    'page': page, 'url': url, 'status': 200,
                    'error': 'content does not match the requested page',
                }
            else:
                path = cache_path(root, date, page)
                try:
                    _write_atomic(path, content)
                except OSError as exc:
                    failure = {'page': page, 'url': url, 'status': 200,
                               'error': f'cache write failed: {exc}'}
                else:
                    consecutive_failures = 0
                    entry = {
                        'url': url,
                        'bytes': len(content),
                        'sha256': hashlib.sha256(content).hexdigest(),
                        'fetch_time': _now(),
                    }
                    fetched.append({
                        'page': page,
                        'url': url,
                        'path': str(path),
                        'bytes': len(content),
                        'sha256': entry['sha256'],
                    })
                    manifest = _read_json(manifest_path)
                    manifest_pages = manifest.get('pages')
                    if not isinstance(manifest_pages, dict):
                        manifest_pages = {}
                    manifest_pages[page] = entry
                    manifest['eaip_date'] = date_text
                    manifest['pages'] = manifest_pages
                    _write_json(manifest_path, manifest)
                    continue

        failed.append(failure)
        consecutive_failures += 1

        if failure['status'] in (403, 429):
            aborted = True
            abort_reason = f'http_{failure["status"]}'
        elif consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
            aborted = True
            abort_reason = 'consecutive_failures'

        if aborted:
            not_attempted.extend(page_list[index + 1:])
            break

    _write_json(cache_directory(root, date) / 'fetch_failures.json', {
        'eaip_date': date_text,
        'failures': [dict(entry, timestamp=_now()) for entry in failed],
    })

    return {
        'eaip_date': date_text,
        'fetched': fetched,
        'cached': cached,
        'failed': failed,
        'not_attempted': not_attempted,
        'aborted': aborted,
        'abort_reason': abort_reason,
    }

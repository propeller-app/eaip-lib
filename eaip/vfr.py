"""Discover and download the NATS VFR database CSV and the VRP list zip.

This module only discovers the current download link on the NATS pages and
caches the bytes. It does not parse the datasets, the KML or the obstacle
list.

Both datasets are dated in their filenames, so the page is read first:
:func:`discover_vfr_database` and :func:`discover_vrp_list` take page HTML and
return ``{'url', 'date'}``, resolving the page's root-relative links. Exactly
one link per page is expected; zero or several raise :class:`ValueError`, as
does a link that is not https on the NATS host.

Downloads follow :mod:`eaip.fetch`: one request at a time, ``delay`` seconds
between live requests, no retries, ``.part`` + :func:`os.replace`, a
``manifest.json`` per date directory, and an immediate abort on HTTP 403 or
429. Content is validated before it is written, so a bad download never
replaces a good cache file, and a cache file is reused only while its SHA-256
still matches the manifest.

Cache layout::

    .cache/vfr-db/2026-10-29/VFR-Database-<name>-<date>.csv
    .cache/vrp/2026-09-03/EG_VRP_DS_AREA1_FULL_20260903_CSV.zip
    .cache/vrp/2026-09-03/EG_VRP_DS_AREA1_FULL_20260903.csv
"""

import csv
import datetime
import hashlib
import io
import json
import os
import pathlib
import re
import time
import typing
import urllib.error
import urllib.request
import zipfile
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

NATS_HOST = 'nats-uk.ead-it.com'
"""Host all download links must use; links to any other host are rejected."""

NATS_BASE_URL = 'https://' + NATS_HOST
"""Base URL for the NATS UK site."""

VFR_RESOURCES_URL = (
    NATS_BASE_URL + '/cms-nats/opencms/en/Charts/vfr-charts/Resources/')
"""VFR charts Resources page, which links the VFR database CSV."""

VRP_DATASETS_URL = (
    NATS_BASE_URL
    + '/cms-nats/opencms/en/Publications/digital-datasets/')
"""Digital Datasets page, which links the VRP CSV zip."""

VFR_DATASET = 'vfr'
"""Dataset key for the VFR database CSV."""

VRP_DATASET = 'vrp'
"""Dataset key for the VRP list CSV zip."""

DATASETS = (VFR_DATASET, VRP_DATASET)
"""Dataset keys, in fetch order."""

DEFAULT_DELAY = 2.0
"""Seconds between live requests."""

HTTP_TIMEOUT = 60.0
"""Default per-request timeout, in seconds."""

USER_AGENT = 'eaip-lib/0.0.1 (+https://github.com/propeller-app/eaip-lib)'
"""Identifying User-Agent sent with live requests."""

VFR_CSV_HEADER = (
    'NAME',
    'UK Location Indicators - UK AIP GEN 2.4',
    'Postcode',
    'Nearest town',
    'Local Authority Planning consent obtained',
    'Status',
    'Type',
    'Operating hours (UTC)',
    'Services (ATC/Air-Ground/FISO)',
    'RFF category (if applicable)',
    'ARP LAT - WGS84 ddmmss.ss',
    'ARP LONG - WGS84 ddmmss.ss',
    'ELEV (ft) AMSL',
    'Runway/Heli Landing Area (HLA) surface',
    'Runway/HLA dimensions (M)',
    'Runway/HLA directions (if known)',
    'ACTIVITY P-Primary then Y-Yes',
    'Powered Flight',
    'Hang Gliding',
    'Ultra/microlight',
    'Kite Flying',
    'Parascending',
    'Training AD',
    'Unusual Aerial Activity',
    'Gliding with Winch',
    'Gliding with Aerial Tow',
    'Parachuting',
    'Ballooning',
    'General Aviation',
    'Emergency Services',
    'Commercial Operations',
    'AIP Visual Reporting Point',
    'Movements',
    'Vertical Operating Limits (e.g. winch/cable, para DZ) (feet above aerodrome elevation)',
    'Approximate number of active days per year',
    'Approximate number of movements (on average): Per Day',
    'Approximate number of movements (on average): Per Week',
    'Approximate number of movements (on average): Per Month',
    'Special events (per year)',
    'Active weekdays/weekends/both',
    'Traffic Y-Yes',
    'International Traffic',
    'National Traffic',
    'IFR Traffic',
    'VFR Traffic',
    'Scheduled Traffic',
    'Non-Scheduled Traffic',
    'Private Traffic',
    'Open to Public Traffic',
    'Civ/Mil Traffic',
    'Lighting',
    'AD LIGHT',
    'IDENT',
    'FREQ',
    '',
    'REMARKS',
    'Operators Contact Details',
    'Website',
    'SENG',
    'NENG',
    'SCOT',
    'SHEET 1',
    'SHEET 2',
    'SHEET 3',
    'SHEET 4',
    'SHEET 5',
    'SHEET 6',
    'SHEET 7',
    'SHEET 8',
    'LON HELI',
)
"""Expected VFR database CSV header; the page gives no column version."""

VRP_CSV_HEADER = (
    'VRP name',
    'Latitude',
    'Longitude',
    'Associated Aerodrome',
    'ICAO Code',
    'Valid From',
)
"""Expected VRP CSV header, as published in the NATS VRP zip."""

_VFR_FILENAME = re.compile(
    r'^VFR-Database-.*-(\d{1,2})-([A-Za-z]{3})-(\d{4})\.csv$',
    re.IGNORECASE)
_VRP_FILENAME = re.compile(
    r'^EG_VRP_DS_AREA1_FULL_(\d{8})_CSV\.zip$', re.IGNORECASE)

_PAGE_URLS = {
    VFR_DATASET: VFR_RESOURCES_URL,
    VRP_DATASET: VRP_DATASETS_URL,
}

_CACHE_SUBDIRS = {
    VFR_DATASET: 'vfr-db',
    VRP_DATASET: 'vrp',
}

_MONTHS = {
    'jan': 1, 'feb': 2, 'mar': 3, 'apr': 4, 'may': 5, 'jun': 6,
    'jul': 7, 'aug': 8, 'sep': 9, 'oct': 10, 'nov': 11, 'dec': 12,
}

_REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


class FetchError(Exception):
    """A live request failed; ``status`` is ``None`` for connection errors."""

    def __init__(self, url: str, status: typing.Optional[int] = None,
                 reason: typing.Optional[str] = None):
        self.url = url
        self.status = status
        if reason is None:
            reason = (f'HTTP {status}' if status is not None
                      else 'request failed')
        self.reason = reason
        super().__init__(f'{url}: {reason}')


class AbortError(FetchError):
    """HTTP 403 or 429: stop the run instead of trying the next dataset."""


def default_cache_root() -> pathlib.Path:
    """Return the repo-local cache directory, ``<repo>/.cache``."""
    return _REPO_ROOT / '.cache'


def page_url(dataset: str) -> str:
    """Return the page that links ``dataset``."""
    _check_dataset(dataset)
    return _PAGE_URLS[dataset]


def _check_dataset(dataset: str) -> None:
    if dataset not in DATASETS:
        raise ValueError(
            f'Unknown dataset {dataset!r}; expected one of '
            + ', '.join(DATASETS))


def _link_basename(url: str) -> str:
    """Return the last path segment of a URL, without query or fragment."""
    return urlsplit(url.strip()).path.rsplit('/', 1)[-1]


def _resolve_link(href: str, page: str, dataset: str) -> str:
    """Resolve ``href`` and require https on :data:`NATS_HOST`."""
    absolute = urljoin(page, href.strip())
    parts = urlsplit(absolute)
    if parts.scheme.lower() != 'https':
        raise ValueError(
            f'{dataset}: download link is not https: {absolute}')
    if (parts.hostname or '').lower() != NATS_HOST:
        raise ValueError(
            f'{dataset}: download link is not on the NATS host '
            f'{NATS_HOST}: {absolute}')
    return absolute


def _parse_vfr_date(match: 're.Match', filename: str) -> str:
    day, month_name, year = match.group(1), match.group(2), match.group(3)
    month = _MONTHS.get(month_name.lower())
    if month is None:
        raise ValueError(f'vfr: unknown month {month_name!r} in {filename}')
    try:
        return datetime.date(int(year), month, int(day)).isoformat()
    except ValueError:
        raise ValueError(f'vfr: invalid date in {filename}') from None


def _parse_vrp_date(match: 're.Match', filename: str) -> str:
    try:
        return datetime.datetime.strptime(
            match.group(1), '%Y%m%d').date().isoformat()
    except ValueError:
        raise ValueError(f'vrp: invalid date in {filename}') from None


def _discover(dataset: str, html: typing.Union[str, bytes], page: str,
              pattern: 're.Pattern',
              parse_date: typing.Callable[['re.Match', str], str]) -> dict:
    soup = BeautifulSoup(html, 'html.parser')
    matches = []
    seen = set()
    for anchor in soup.find_all('a', href=True):
        href = anchor['href']
        filename = _link_basename(href)
        matched = pattern.match(filename)
        if matched is None:
            continue
        url = _resolve_link(href, page, dataset)
        if url in seen:
            continue
        seen.add(url)
        matches.append((url, filename, matched))

    if not matches:
        raise ValueError(
            f'{dataset}: no matching download link on {page}')
    if len(matches) > 1:
        found = ', '.join(url for url, _, _ in matches)
        raise ValueError(
            f'{dataset}: {len(matches)} matching download links on {page}, '
            f'expected one: {found}')

    url, filename, matched = matches[0]
    return {'url': url, 'date': parse_date(matched, filename)}


def discover_vfr_database(
        html: typing.Union[str, bytes],
        page: str = VFR_RESOURCES_URL) -> dict:
    """
    Return the current VFR database CSV link and its date.

    The date comes from the dated filename, for example
    ``...-29-Oct-2026.csv``; the page text carries no date.

    :param html: The Resources page HTML.
    :param page: Base URL for resolving a relative link.
    :return: ``{'url': str, 'date': 'YYYY-MM-DD'}``.
    :raises ValueError: on zero or several matches, an off-host/non-https
        link, or an unparseable filename date.
    """
    return _discover(VFR_DATASET, html, page, _VFR_FILENAME, _parse_vfr_date)


def discover_vrp_list(
        html: typing.Union[str, bytes],
        page: str = VRP_DATASETS_URL) -> dict:
    """
    Return the current VRP CSV zip link and its date.

    The date comes from the filename, ``..._20260903_CSV.zip``; the table's
    "Effective From" cell shows the same date as dd/mm/yyyy but is not
    parsed, so a layout change cannot silently change the date.

    :param html: The Digital Datasets page HTML.
    :param page: Base URL for resolving a relative link.
    :return: ``{'url': str, 'date': 'YYYY-MM-DD'}``.
    :raises ValueError: as :func:`discover_vfr_database`.
    """
    return _discover(VRP_DATASET, html, page, _VRP_FILENAME, _parse_vrp_date)


_DISCOVERERS = {
    VFR_DATASET: discover_vfr_database,
    VRP_DATASET: discover_vrp_list,
}


def discover(dataset: str, html: typing.Union[str, bytes],
             page: typing.Optional[str] = None) -> dict:
    """Discover ``dataset`` with the matching discoverer."""
    _check_dataset(dataset)
    discoverer = _DISCOVERERS[dataset]
    if page is None:
        return discoverer(html)
    return discoverer(html, page=page)


def cache_directory(
        dataset: str, date: str,
        cache_root: typing.Union[str, pathlib.Path, None] = None
) -> pathlib.Path:
    """Return ``<cache_root>/<dataset subdir>/<date>`` for a YYYY-MM-DD date."""
    _check_dataset(dataset)
    try:
        day = datetime.date.fromisoformat(date)
    except (TypeError, ValueError):
        raise ValueError(
            f'Invalid dataset date {date!r}; expected YYYY-MM-DD') from None
    root = (pathlib.Path(cache_root) if cache_root is not None
            else default_cache_root())
    return root / _CACHE_SUBDIRS[dataset] / day.isoformat()


def cache_name(url: str) -> str:
    """Return the plain cache filename for a download URL."""
    name = _link_basename(url)
    if (not name or name in ('.', '..') or '/' in name or '\\' in name
            or pathlib.PurePosixPath(name).is_absolute()):
        raise ValueError(f'Unsafe download filename in {url!r}')
    return name


def cache_path(
        dataset: str, date: str, url: str,
        cache_root: typing.Union[str, pathlib.Path, None] = None
) -> pathlib.Path:
    """Return the cache path of a download, without checking it exists."""
    return cache_directory(dataset, date, cache_root) / cache_name(url)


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


def fetch_page(url: str, opener: typing.Callable[..., typing.Any] = None,
               timeout: float = HTTP_TIMEOUT) -> bytes:
    """
    Request ``url`` and return the body of an HTTP 200 response.

    The body is not read or returned for any other status, and there is no
    retry. 403 and 429 raise :class:`AbortError`; other failures raise
    :class:`FetchError`.
    """
    opener = opener if opener is not None else _default_opener
    try:
        response = opener(url, timeout=timeout)
    except urllib.error.HTTPError as exc:
        _close(exc)
        if exc.code in (403, 429):
            raise AbortError(url, exc.code) from None
        raise FetchError(url, exc.code) from None
    except Exception as exc:
        raise FetchError(url, None, str(exc) or type(exc).__name__) from None

    try:
        status = _status_of(response)
        if status != 200:
            if status in (403, 429):
                raise AbortError(url, status)
            raise FetchError(url, status)
        try:
            return response.read()
        except Exception as exc:
            raise FetchError(
                url, status, str(exc) or type(exc).__name__) from None
    finally:
        _close(response)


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


def _write_json(path: pathlib.Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'w', encoding='utf-8') as handle:
        json.dump(data, handle, indent=2, sort_keys=True)
        handle.write('\n')


def _now() -> str:
    return datetime.datetime.now(
        datetime.timezone.utc).isoformat(timespec='seconds')


def _read_manifest(directory: pathlib.Path) -> dict:
    try:
        with open(directory / 'manifest.json', encoding='utf-8') as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def is_cached(dataset: str, discovery: dict,
              cache_root: typing.Union[str, pathlib.Path, None] = None) -> bool:
    """
    Return whether a valid cached copy of ``discovery`` exists.

    A hit needs the manifest to describe the same URL, the file to exist, and
    the file's SHA-256 to still match the manifest.
    """
    path = cache_path(dataset, discovery['date'], discovery['url'],
                      cache_root)
    manifest = _read_manifest(path.parent)
    if manifest.get('url') != discovery['url']:
        return False
    try:
        content = path.read_bytes()
    except OSError:
        return False
    return hashlib.sha256(content).hexdigest() == manifest.get('sha256')


def _looks_like_html(content: bytes) -> bool:
    head = content[:1024].lstrip()
    if head.startswith(b'\xef\xbb\xbf'):
        head = head[3:].lstrip()
    head = head.lower()
    return head.startswith(b'<!doctype html') or head.startswith(b'<html')


def _csv_header(content: bytes, label: str) -> list:
    try:
        text = content.decode('utf-8-sig')
    except UnicodeDecodeError as exc:
        raise ValueError(f'{label} is not UTF-8 text: {exc}') from None
    try:
        header = next(csv.reader(io.StringIO(text)), None)
    except csv.Error as exc:
        raise ValueError(f'{label} header is not readable CSV: {exc}') from None
    return header or []


def _check_header(header: list, expected: typing.Tuple[str, ...],
                  label: str) -> None:
    if len(header) != len(expected):
        raise ValueError(
            f'{label} header has {len(header)} columns, '
            f'expected {len(expected)}')
    for index, (got, want) in enumerate(zip(header, expected), start=1):
        if got != want:
            raise ValueError(
                f'{label} header column {index} is {got!r}, expected {want!r}')


def _validate_vfr_csv(content: bytes) -> None:
    if _looks_like_html(content):
        raise ValueError('VFR database download is an HTML page, not a CSV')
    _check_header(_csv_header(content, 'VFR database CSV'),
                  VFR_CSV_HEADER, 'VFR database CSV')


def _vrp_member(content: bytes) -> typing.Tuple[str, bytes]:
    if _looks_like_html(content):
        raise ValueError('VRP download is an HTML page, not a zip')
    if not zipfile.is_zipfile(io.BytesIO(content)):
        raise ValueError('VRP download is not a zip archive')
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        infos = [info for info in archive.infolist()
                 if not info.is_dir()
                 and info.filename.lower().endswith('.csv')]
        if len(infos) != 1:
            raise ValueError(
                f'VRP zip holds {len(infos)} data CSVs, expected exactly one')
        info = infos[0]
        name = info.filename
        if ('/' in name or '\\' in name or name in ('', '.', '..')
                or pathlib.PurePosixPath(name).is_absolute()):
            raise ValueError(
                f'VRP zip member {name!r} is not a plain filename')
        data = archive.read(info)

    if _looks_like_html(data):
        raise ValueError('VRP CSV member is an HTML page, not a CSV')
    _check_header(_csv_header(data, 'VRP CSV'), VRP_CSV_HEADER, 'VRP CSV')
    return name, data


def validate_download(dataset: str, content: bytes) -> dict:
    """
    Validate downloaded bytes before they are cached.

    :param dataset: ``vfr`` or ``vrp``.
    :param content: Response body.
    :return: ``{}`` for the VFR CSV, ``{'member': name}`` for the VRP zip.
    :raises ValueError: when the body is an HTML page, not a zip, or the CSV
        header differs from the expected signature.
    """
    _check_dataset(dataset)
    if not isinstance(content, (bytes, bytearray)):
        raise TypeError('content must be bytes')
    content = bytes(content)
    if dataset == VFR_DATASET:
        _validate_vfr_csv(content)
        return {}
    name, _ = _vrp_member(content)
    return {'member': name}


def _download(dataset: str, discovery: dict,
              cache_root: typing.Union[str, pathlib.Path, None],
              client: '_Client') -> dict:
    url, date = discovery['url'], discovery['date']
    path = cache_path(dataset, date, url, cache_root)

    content = client.get(url)
    extra = validate_download(dataset, content)

    _write_atomic(path, content)
    extracted = None
    if dataset == VRP_DATASET:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            data = archive.read(extra['member'])
        extracted_path = path.parent / extra['member']
        _write_atomic(extracted_path, data)
        extracted = str(extracted_path)

    entry = {
        'dataset': dataset,
        'date': date,
        'url': url,
        'file': path.name,
        'path': str(path),
        'bytes': len(content),
        'sha256': hashlib.sha256(content).hexdigest(),
        'fetch_time': _now(),
        'extracted': extracted,
    }
    _write_json(path.parent / 'manifest.json', {
        key: entry[key]
        for key in ('dataset', 'date', 'url', 'file', 'bytes', 'sha256',
                    'fetch_time', 'extracted')
    })
    return dict(entry, cached=False)


class _Client:
    """Sequential request helper: one at a time, ``delay`` between them."""

    def __init__(self, opener, sleep, delay: float):
        self.opener = opener if opener is not None else _default_opener
        self.sleep = sleep if sleep is not None else time.sleep
        self.delay = delay
        self.requests = 0

    def get(self, url: str) -> bytes:
        if self.requests:
            self.sleep(self.delay)
        self.requests += 1
        return fetch_page(url, opener=self.opener)


def run(datasets: typing.Iterable[str] = DATASETS,
        cache_root: typing.Union[str, pathlib.Path, None] = None,
        opener: typing.Callable[..., typing.Any] = None,
        sleep: typing.Callable[[float], typing.Any] = None,
        delay: float = DEFAULT_DELAY,
        force: bool = False,
        dry_run: bool = False,
        pages: typing.Optional[typing.Dict[str, typing.Union[str, bytes]]] = None
        ) -> dict:
    """
    Discover and cache each dataset's current download.

    Requests are sequential: the page, then the download, per dataset, with
    ``delay`` seconds before every live request after the first. There are no
    retries. HTTP 403/429 aborts the whole run and leaves the remaining
    datasets ``not_attempted``; any other failure is recorded for that dataset
    and the next dataset is tried.

    ``dry_run`` requests the pages (a URL cannot be known without them),
    reports the plan, and downloads or writes nothing.

    :param datasets: Dataset keys, default both in :data:`DATASETS` order.
    :param cache_root: Cache root; defaults to :func:`default_cache_root`.
    :param opener: Callable ``opener(url, timeout=...)`` returning a response
        with ``.status`` and ``.read()``; defaults to urllib.
    :param sleep: Callable taking seconds; defaults to :func:`time.sleep`.
    :param delay: Seconds between live requests.
    :param force: Ignore valid cache hits and re-download.
    :param dry_run: Report the plan without downloading or writing.
    :param pages: Optional ``{dataset: page HTML}`` so discovery can run
        offline; when absent the page is requested.
    :return: ``{'planned', 'fetched', 'cached', 'failed', 'not_attempted',
        'aborted', 'abort_reason'}``. Entries are plain dicts holding the
        dataset, date and URL, plus bytes/sha256/path once downloaded.
    """
    if delay < 0:
        raise ValueError('delay must not be negative')
    chosen = []
    for dataset in datasets:
        _check_dataset(dataset)
        if dataset not in chosen:
            chosen.append(dataset)
    pages = dict(pages or {})

    client = _Client(opener, sleep, delay)
    result = {
        'planned': [],
        'fetched': [],
        'cached': [],
        'failed': [],
        'not_attempted': [],
        'aborted': False,
        'abort_reason': None,
    }

    for index, dataset in enumerate(chosen):
        try:
            html = pages.get(dataset)
            if html is None:
                html = client.get(page_url(dataset))
            discovery = discover(dataset, html)
        except AbortError as exc:
            # The aborting request is this dataset's failure; anything after
            # it was never attempted.
            _record_abort(result, dataset, exc, chosen[index + 1:])
            break
        except (FetchError, ValueError) as exc:
            result['failed'].append({
                'dataset': dataset,
                'url': page_url(dataset),
                'status': getattr(exc, 'status', None),
                'error': getattr(exc, 'reason', str(exc)),
            })
            continue

        if dry_run:
            path = cache_path(dataset, discovery['date'], discovery['url'],
                              cache_root)
            result['planned'].append({
                'dataset': dataset,
                'date': discovery['date'],
                'url': discovery['url'],
                'path': str(path),
                'cached': (False if force
                           else is_cached(dataset, discovery, cache_root)),
            })
            continue

        if not force and is_cached(dataset, discovery, cache_root):
            path = cache_path(dataset, discovery['date'], discovery['url'],
                              cache_root)
            result['cached'].append({
                'dataset': dataset,
                'date': discovery['date'],
                'url': discovery['url'],
                'path': str(path),
                'bytes': path.stat().st_size,
            })
            continue

        try:
            result['fetched'].append(
                _download(dataset, discovery, cache_root, client))
        except AbortError as exc:
            _record_abort(result, dataset, exc, chosen[index + 1:])
            break
        except FetchError as exc:
            result['failed'].append({
                'dataset': dataset,
                'url': exc.url,
                'status': exc.status,
                'error': exc.reason,
            })
        except ValueError as exc:
            result['failed'].append({
                'dataset': dataset,
                'url': discovery['url'],
                'status': 200,
                'error': str(exc),
            })

    return result


def _record_abort(result: dict, dataset: str, exc: FetchError,
                  rest: typing.Iterable[str]) -> None:
    result['aborted'] = True
    result['abort_reason'] = (
        f'http_{exc.status}' if exc.status is not None else 'aborted')
    result['failed'].append({
        'dataset': dataset,
        'url': exc.url,
        'status': exc.status,
        'error': exc.reason,
    })
    result['not_attempted'].extend(rest)


_DMS_LAT_RE = re.compile(r'^(\d{2})(\d{2})(\d{2}(?:\.\d+)?)([NS])$')
_DMS_LON_RE = re.compile(r'^(\d{3})(\d{2})(\d{2}(?:\.\d+)?)([EW])$')
_FREQUENCY_VALUE_RE = re.compile(r'^(\d+(?:\.\d+)?)$')
_VHF_MHZ = (108.0, 137.0)
_NAV_MHZ = (108.0, 117.975)
_RADIO_MHZ = (118.0, 137.0)
_NDB_KHZ = (190.0, 1750.0)
_BARE_NAV_MHZ = ('110', '111')


def _dms(text: str, pattern: 're.Pattern', label: str) -> float:
    """
    One printed DMS component to signed WGS84 decimal degrees.

    ``label`` is ``latitude`` or ``longitude`` and appears in the error.
    """
    match = pattern.match(text.strip().upper())
    if match is None:
        raise ValueError(f'unparseable {label} {text!r}')
    degrees, minutes, seconds, direction = match.groups()
    value = int(degrees) + int(minutes) / 60 + float(seconds) / 3600
    return -value if direction in ('S', 'W') else value


def _location(lat_text: str, lon_text: str) -> dict:
    """A ``{'lat', 'lng'}`` point from two printed DMS cells."""
    return {
        'lat': _dms(lat_text, _DMS_LAT_RE, 'latitude'),
        'lng': _dms(lon_text, _DMS_LON_RE, 'longitude'),
    }


def _frequency(raw: str, site_type: typing.Optional[str]) -> typing.Tuple[
        str, typing.Optional[str], typing.Optional[int],
        typing.Optional[str], typing.Optional[str]]:
    """
    Parse a VFR ``FREQ`` cell into published text, MHz/kHz and type.

    ``frequency_type`` is ``'nav'`` for 108.000-117.975 MHz or an NDB kHz
    value, ``'radio'`` for 118.000-137.000 MHz, and ``None`` when the cell is
    blank or its value cannot be classified. Only a value with a decimal point
    is MHz; a ``NAV`` integer is kHz in the NDB band (190-1750), or the bare
    ``110``/``111`` MHz values, and anything else is left null and reported.
    Other site types keep the VHF airband rule (108-137 MHz).

    :return: ``(published, frequency_mhz, frequency_khz, frequency_type,
        reason)``.
    """
    text = raw.strip()
    if not text:
        return '', None, None, None, None

    parts = [part for part in re.split(r'\s*[/,;]\s*|\s+', text) if part]
    if len(parts) > 1:
        return text, None, None, None, (
            f'multiple frequencies in one cell: {text!r}')
    match = _FREQUENCY_VALUE_RE.match(text)
    if match is None:
        return text, None, None, None, f'unparseable frequency {text!r}'

    value = float(match.group(1))
    is_nav = (site_type or '').upper() == 'NAV'
    has_decimal = '.' in text
    if has_decimal:
        if _NAV_MHZ[0] <= value <= _NAV_MHZ[1]:
            return text, f'{value:.3f}', None, 'nav', None
        if _RADIO_MHZ[0] <= value <= _RADIO_MHZ[1]:
            return text, f'{value:.3f}', None, 'radio', None
    elif is_nav:
        if text in _BARE_NAV_MHZ:
            return text, f'{value:.3f}', None, 'nav', None
        if _NDB_KHZ[0] <= value <= _NDB_KHZ[1]:
            return text, None, int(value), 'nav', None
    elif _VHF_MHZ[0] <= value <= _VHF_MHZ[1]:
        frequency_type = 'nav' if value <= _NAV_MHZ[1] else 'radio'
        return text, f'{value:.3f}', None, frequency_type, None
    return text, None, None, None, (
        f'frequency {text!r} is not an unambiguous MHz or NAV kHz value')


def _elevation(raw: str) -> typing.Optional[int]:
    """The printed elevation in feet, or ``None`` for blank/N/A."""
    text = raw.strip()
    if not text or text.upper() in ('N/A', 'NIL', '-'):
        return None
    if re.fullmatch(r'-?\d+', text) is None:
        raise ValueError(f'unparseable elevation {text!r}')
    return int(text)


def _failure(row: int, name: str, reason: str) -> dict:
    """One row-level parse failure for the VFR or VRP export."""
    return {'row': row, 'name': name, 'reason': reason}


def parse_vfr_csv(text: str, date: str) -> typing.Tuple[
        typing.List[dict], typing.List[dict]]:
    """
    Parse the VFR database CSV into ``vfr_sites.json`` records.

    Every data row is exported, including duplicate names and disused sites;
    region headers and blank rows are skipped. Names have outer whitespace
    trimmed only. A bad coordinate skips that row (and is reported); any other
    bad field leaves that field null and is reported. Frequency values carry a
    ``frequency_type`` (``nav`` or ``radio``): a decimal value in
    108.000-117.975 MHz is ``nav`` and in 118.000-137.000 MHz is ``radio``; a
    ``NAV`` integer in the NDB band is kHz. Anything else is null and
    reported.

    :param text: The decoded CSV text.
    :param date: The dataset date, used in ``source``.
    :return: ``(sites, failures)``. Coordinates are WGS84 decimal degrees,
        elevation is feet, and ``charts``/``panels`` hold the printed chart
        flags.
    """
    reader = csv.reader(io.StringIO(text, newline=''))
    try:
        header = next(reader)
    except StopIteration:
        raise ValueError('VFR database CSV is empty') from None
    _check_header(header, VFR_CSV_HEADER, 'VFR database CSV')

    sites = []
    failures = []
    for row_number, row in enumerate(reader, start=2):
        if all(cell.strip() == '' for cell in row):
            continue
        if len(row) != len(VFR_CSV_HEADER):
            failures.append(_failure(
                row_number, row[0].strip() if row else '',
                f'expected {len(VFR_CSV_HEADER)} columns, found {len(row)}'))
            continue

        name = row[0].strip()
        if not row[10].strip() and not row[11].strip():
            if name and all(not cell.strip() for cell in row[1:]):
                continue  # region header, for example ENGLAND
            failures.append(_failure(
                row_number, name, 'missing ARP latitude or longitude'))
            continue

        try:
            location = _location(row[10], row[11])
        except ValueError as error:
            failures.append(_failure(row_number, name, str(error)))
            continue

        site_type = row[6].strip() or None
        published, frequency_mhz, frequency_khz, frequency_type, reason = (
            _frequency(row[53], site_type))
        if reason is not None:
            failures.append(_failure(row_number, name, reason))

        try:
            elevation = _elevation(row[12])
        except ValueError as error:
            elevation = None
            failures.append(_failure(row_number, name, str(error)))

        site = {
            'name': name,
            'icao': row[1].strip() or None,
            'type': site_type,
            'status': row[5].strip() or None,
            'location': location,
            'elevation_ft': elevation,
            'ident': row[52].strip() or None,
            'remarks': row[55].strip() or None,
            'civ_mil': row[49].strip() or None,
            'frequency_published': published,
            'frequency_mhz': frequency_mhz,
            'frequency_khz': frequency_khz,
            'frequency_type': frequency_type,
            'charts': [label for label, index in (
                ('SENG', 58), ('NENG', 59), ('SCOT', 60))
                if row[index].strip()],
            'panels': [number for number in range(1, 9)
                       if row[60 + number].strip()],
            'london_heli': bool(row[69].strip()),
            'source': f'NATS VFR database {date}',
        }
        sites.append(site)

    sites.sort(key=lambda site: (
        site['name'], site['location']['lat'], site['location']['lng']))
    return sites, failures


def parse_vrp_csv(text: str, date: str) -> typing.Tuple[
        typing.List[dict], typing.List[dict]]:
    """
    Parse the VRP CSV into ``vrps.json`` records.

    Each printed aerodrome/ICAO pair becomes one ``aerodromes`` entry; comma
    separated cells are split and must stay aligned. Only records with the
    same name and exactly the same coordinates are merged, joining their
    aerodrome lists. A bad row is reported and skipped.

    :param text: The decoded CSV text.
    :param date: The dataset date, used in ``source``.
    :return: ``(vrps, failures)`` sorted by name, latitude and longitude.
    """
    reader = csv.reader(io.StringIO(text, newline=''))
    try:
        header = next(reader)
    except StopIteration:
        raise ValueError('VRP CSV is empty') from None
    _check_header(header, VRP_CSV_HEADER, 'VRP CSV')

    records = []
    by_key = {}
    failures = []
    for row_number, row in enumerate(reader, start=2):
        if all(cell.strip() == '' for cell in row):
            continue
        if len(row) != len(VRP_CSV_HEADER):
            failures.append(_failure(
                row_number, row[0].strip() if row else '',
                f'expected {len(VRP_CSV_HEADER)} columns, found {len(row)}'))
            continue

        name = row[0].strip()
        try:
            location = _location(row[1], row[2])
        except ValueError as error:
            failures.append(_failure(row_number, name, str(error)))
            continue

        aerodrome_names = [value.strip() for value in row[3].split(',')
                           if value.strip()]
        icaos = [value.strip() for value in row[4].split(',')
                 if value.strip()]
        if not icaos:
            icaos = [None] * len(aerodrome_names)
        if len(aerodrome_names) != len(icaos):
            failures.append(_failure(
                row_number, name,
                f'{len(aerodrome_names)} aerodromes but '
                f'{len(icaos)} ICAO codes'))
            continue

        valid_from = row[5].strip()
        aerodromes = [
            {'name': aerodrome, 'icao': icao or None,
             'valid_from': valid_from}
            for aerodrome, icao in zip(aerodrome_names, icaos)
        ]
        key = (name, location['lat'], location['lng'])
        if key in by_key:
            by_key[key]['aerodromes'].extend(aerodromes)
            continue

        record = {
            'name': name,
            'location': location,
            'aerodromes': aerodromes,
            'source': f'NATS VRP dataset {date}',
        }
        by_key[key] = record
        records.append(record)

    records.sort(key=lambda record: (
        record['name'], record['location']['lat'], record['location']['lng']))
    return records, failures


def _cache_entry(
        dataset: str, directory: pathlib.Path) -> typing.Optional[dict]:
    """
    A valid entry in one date directory, or ``None``.

    The manifest must name this dataset and directory date, the file must be a
    plain name inside the directory, and its SHA-256 must still match.
    """
    manifest = _read_manifest(directory)
    if manifest.get('dataset') != dataset:
        return None
    if manifest.get('date') != directory.name:
        return None
    filename = manifest.get('file')
    if not isinstance(filename, str) or not filename:
        return None
    if pathlib.PurePosixPath(filename).name != filename:
        return None
    path = directory / filename
    try:
        content = path.read_bytes()
    except OSError:
        return None
    if hashlib.sha256(content).hexdigest() != manifest.get('sha256'):
        return None
    return {'manifest': manifest, 'path': path, 'content': content}


def load_cached_dataset(
        dataset: str,
        cache_root: typing.Union[str, pathlib.Path, None] = None) -> dict:
    """
    The newest valid cached copy of ``dataset``, with its CSV text.

    Date directories are tried newest first. A directory is valid only when
    its manifest names the dataset and date and the file still matches the
    manifest SHA-256. The VRP zip is read through its single CSV member.

    :param dataset: ``'vfr'`` or ``'vrp'``.
    :param cache_root: Cache root; defaults to :func:`default_cache_root`.
    :return: ``{'dataset', 'date', 'path', 'text', 'manifest'}``.
    :raises FileNotFoundError: when no valid cached dataset exists.
    """
    _check_dataset(dataset)
    root = (pathlib.Path(cache_root) if cache_root is not None
            else default_cache_root())
    base = root / _CACHE_SUBDIRS[dataset]
    directories = ([path for path in base.iterdir() if path.is_dir()]
                   if base.is_dir() else [])
    for directory in sorted(directories, key=lambda path: path.name,
                            reverse=True):
        entry = _cache_entry(dataset, directory)
        if entry is None:
            continue
        try:
            if dataset == VFR_DATASET:
                _validate_vfr_csv(entry['content'])
                text = entry['content'].decode('utf-8-sig')
            else:
                _, data = _vrp_member(entry['content'])
                text = data.decode('utf-8-sig')
        except (UnicodeDecodeError, ValueError):
            continue
        return {
            'dataset': dataset,
            'date': directory.name,
            'path': str(entry['path']),
            'text': text,
            'manifest': entry['manifest'],
        }
    raise FileNotFoundError(
        f'{dataset}: no valid cached dataset under {base}')

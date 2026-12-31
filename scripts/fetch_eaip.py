"""
Fetch eAIP pages into the AIRAC-keyed cache, one request at a time.

The menu is read first when AD 2 pages have to be discovered. With
``--icao`` the menu is never requested, and ``--pages enr`` never requests
it either. Requests are sequential: menu, ENR pages, then AD 2 sorted by
ICAO. ``--dry-run`` makes no request and writes no files.

Run from the repository root::

    PYTHONPATH=. uv run python scripts/fetch_eaip.py --date 2026-11-26
    PYTHONPATH=. uv run python scripts/fetch_eaip.py --dry-run --icao EGKA,EGKK

Exit status: 0 all ok, 1 some failed or not attempted, 2 aborted or bad
arguments.
"""

import argparse
import json
import pathlib
import sys
import time

import eaip.fetch as fetch


def _normalise_icaos(values):
    """Flatten repeatable comma-separated ``--icao`` values, sorted."""
    codes = set()
    for value in values or ():
        for part in value.split(','):
            code = part.strip().upper()
            if code:
                codes.add(code)
    return sorted(codes)


def _parse_args(argv):
    parser = argparse.ArgumentParser(
        description='Fetch eAIP pages into the AIRAC-keyed cache.')
    parser.add_argument('--date', metavar='YYYY-MM-DD',
                        help='AIRAC effective date (default: latest)')
    parser.add_argument('--icao', action='append', default=[],
                        metavar='ICAO[,ICAO...]',
                        help='AD 2 ICAO codes; repeatable; skips the menu')
    parser.add_argument('--pages', choices=('ad2', 'enr', 'all'),
                        default='all',
                        help='which pages to fetch (default: all)')
    parser.add_argument('--limit', type=int, metavar='N',
                        help='maximum live requests, including the menu')
    parser.add_argument('--delay', type=float, default=2.0, metavar='SECONDS',
                        help='delay between live requests (default: 2.0)')
    parser.add_argument('--force', action='store_true',
                        help='ignore valid cache hits and re-download')
    parser.add_argument('--dry-run', action='store_true',
                        help='print the plan without requesting or writing')
    parser.add_argument('--list-dates', action='store_true',
                        help='print published eAIP dates as JSON and exit')
    parser.add_argument('--cache-root', metavar='DIR',
                        help='cache root (default: the repo-local cache)')
    args = parser.parse_args(argv)
    args.icaos = _normalise_icaos(args.icao)
    return args


def _empty_result():
    return {
        'fetched': [],
        'cached': [],
        'failed': [],
        'not_attempted': [],
        'aborted': False,
    }


def _status_of(page, result):
    for key, label in (('fetched', 'fetched'), ('cached', 'cached'),
                       ('failed', 'failed')):
        if any(entry['page'] == page for entry in result[key]):
            return label
    return 'not attempted'


def _print_page_statuses(pages, result):
    for page in pages:
        print(f'{page}: {_status_of(page, result)}')


def _print_summary(result):
    print(f'fetched: {len(result["fetched"])}')
    print(f'cached: {len(result["cached"])}')
    print(f'failed: {len(result["failed"])}')
    print(f'not attempted: {len(result["not_attempted"])}')


def _has_live_page(pages, root, date, force):
    if force:
        return bool(pages)
    return any(fetch.read_cached_page(root, date, page) is None
               for page in pages)


def _dry_run(args, date, root, pages, icaos, wanted_ad2):
    """Print the plan; do not request, create directories or write files."""
    cached = []
    would_fetch = []
    not_attempted = []
    budget = args.limit

    for page in pages:
        content = None if args.force else fetch.read_cached_page(
            root, date, page)
        if content is not None:
            cached.append(page)
        elif budget is not None and budget <= 0:
            not_attempted.append(page)
        else:
            would_fetch.append(page)
            if budget is not None:
                budget -= 1

    print(f'cached: {len(cached)}')
    for page in cached[:10]:
        print(f'  {fetch.page_url(page, date)}')
    print(f'would fetch: {len(would_fetch)}')
    for page in would_fetch[:10]:
        print(f'  {fetch.page_url(page, date)}')
    if len(would_fetch) > 10:
        print(f'  ... and {len(would_fetch) - 10} more')
    if not_attempted:
        print(f'not attempted: {len(not_attempted)}')
    if wanted_ad2 and icaos is None:
        print('AD 2 pages: unknown until the menu is fetched')
    return 0


def _menu_plan(args, date, root):
    """
    Return ``(pages, icaos)`` for dry-run planning.

    ``icaos`` is ``None`` when the menu is needed but neither cached nor
    parseable, so the AD 2 pages are not yet known.
    """
    pages = []
    icaos = list(args.icaos)
    if args.menu_needed:
        menu_content = fetch.read_cached_page(root, date, 'menu')
        if menu_content is not None:
            icaos = fetch.parse_menu_icaos(menu_content)
            if args.force:
                print('menu: cached but --force would fetch it again')
            else:
                print('menu: cached')
        else:
            icaos = None
            print('menu: needed but not cached')
        pages.append('menu')
    else:
        print('menu: not needed')

    if args.wanted_enr:
        pages.extend(fetch.ENR_PAGES + fetch.CHART_PAGES)
    if args.wanted_ad2 and icaos is not None:
        pages.extend(f'AD-2.{code}' for code in sorted(set(icaos)))
    return pages, icaos


def _run_live(args, date, root):
    """Fetch the plan; return the exit status."""
    menu_result = _empty_result()
    menu_live = False
    icaos = list(args.icaos)

    if args.menu_needed:
        menu_result = fetch.fetch_pages(
            ['menu'], eaip_date=date, cache_root=root,
            opener=args.opener, sleep=args.sleeper, delay=args.delay,
            limit=args.limit, force=args.force)
        if menu_result['fetched']:
            menu_live = True
            print('menu: fetched')
        elif menu_result['cached']:
            print('menu: cached')
        elif menu_result['failed']:
            print('menu: failed')
        else:
            print('menu: not attempted')

        menu_content = fetch.read_cached_page(root, date, 'menu')
        menu_codes = (fetch.parse_menu_icaos(menu_content)
                      if menu_content is not None else [])
        if not menu_result['fetched'] and not menu_result['cached']:
            menu_codes = []
        if not menu_codes:
            if menu_result['failed'] or not menu_result['cached']:
                # A failed menu, or a limit that skipped it, stops the run.
                menu_result['not_attempted'].extend(
                    fetch.ENR_PAGES + fetch.CHART_PAGES if args.wanted_enr else ())
                _print_summary(menu_result)
                return 2
        elif not args.icaos:
            icaos = menu_codes
    else:
        print('menu: not needed')

    pages = []
    if args.wanted_enr:
        pages.extend(fetch.ENR_PAGES + fetch.CHART_PAGES)
    if args.wanted_ad2:
        pages.extend(f'AD-2.{code}' for code in sorted(set(icaos)))

    rest_result = _empty_result()
    remaining = None
    if args.limit is not None:
        remaining = max(0, args.limit - len(menu_result['fetched']))

    if pages:
        if (menu_live and remaining != 0
                and _has_live_page(pages, root, date, args.force)):
            args.sleeper(args.delay)
        rest_result = fetch.fetch_pages(
            pages, eaip_date=date, cache_root=root,
            opener=args.opener, sleep=args.sleeper, delay=args.delay,
            limit=remaining, force=args.force)
        _print_page_statuses(pages, rest_result)

    result = _empty_result()
    for key in result:
        if key == 'aborted':
            result[key] = menu_result[key] or rest_result[key]
        else:
            result[key] = menu_result[key] + rest_result[key]
    _print_summary(result)

    if result['aborted']:
        return 2
    if result['failed'] or result['not_attempted']:
        return 1
    return 0


def main(argv=None, opener=None, sleep=None):
    args = _parse_args(argv)
    args.opener = opener
    args.sleeper = sleep if sleep is not None else time.sleep

    if args.delay < 1.0:
        print('error: --delay must be at least 1.0 second', file=sys.stderr)
        return 2
    if args.limit is not None and args.limit < 0:
        print('error: --limit must not be negative', file=sys.stderr)
        return 2

    root = (pathlib.Path(args.cache_root) if args.cache_root is not None
            else fetch.default_cache_root())
    if args.list_dates:
        try:
            entries = fetch.list_published_dates(
                cache_root=root, opener=args.opener)
        except fetch.PublicationListingError as exc:
            print(f'error: {exc}', file=sys.stderr)
            return 2
        print(json.dumps(entries, indent=2))
        return 0

    try:
        date = fetch.resolve_date(args.date)
    except (TypeError, ValueError) as exc:
        print(f'error: {exc}', file=sys.stderr)
        return 2

    args.wanted_ad2 = args.pages in ('ad2', 'all')
    args.wanted_enr = args.pages in ('enr', 'all')
    args.menu_needed = args.wanted_ad2 and not args.icaos

    print(f'date: {date.strftime("%Y-%m-%d")}')
    print(f'cache: {fetch.cache_directory(root, date)}')

    if args.dry_run:
        pages, icaos = _menu_plan(args, date, root)
        return _dry_run(args, date, root, pages, icaos, args.wanted_ad2)
    return _run_live(args, date, root)


if __name__ == '__main__':
    sys.exit(main())

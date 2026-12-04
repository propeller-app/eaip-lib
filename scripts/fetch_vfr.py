"""Fetch the NATS VFR database CSV, VRP list zip and obstacle XLS zip.

The current link is discovered on the live NATS page (every filename is
dated), then the file is downloaded once and validated. Requests are
sequential with a delay, there are no retries, and HTTP 403/429 aborts. The
VFR CSV and the obstacles zip share one Resources page, which is read once.

Run from the repository root::

    PYTHONPATH=. uv run python scripts/fetch_vfr.py --dry-run
    PYTHONPATH=. uv run python scripts/fetch_vfr.py --only vfr
    PYTHONPATH=. uv run python scripts/fetch_vfr.py --only obstacles
    PYTHONPATH=. uv run python scripts/fetch_vfr.py

``--dry-run`` still reads the small index pages, because the download URL is
not known otherwise, but it downloads nothing and writes nothing.

Exit status: 0 all ok (or planned), 1 some failed, 2 aborted or bad
arguments.
"""

import argparse
import sys
import time

import eaip.vfr as vfr


def _parse_args(argv):
    parser = argparse.ArgumentParser(
        description='Fetch the VFR database CSV, VRP list zip and '
                    'obstacle XLS zip.')
    parser.add_argument('--only', choices=vfr.DATASETS,
                        help='fetch one dataset (default: all)')
    parser.add_argument('--force', action='store_true',
                        help='ignore valid cache hits and re-download')
    parser.add_argument('--dry-run', action='store_true',
                        help='discover and print the plan; download nothing')
    parser.add_argument('--delay', type=float, default=vfr.DEFAULT_DELAY,
                        metavar='SECONDS',
                        help=f'delay between live requests '
                             f'(default: {vfr.DEFAULT_DELAY})')
    parser.add_argument('--cache-root', metavar='DIR',
                        help='cache root (default: the repo-local cache)')
    return parser.parse_args(argv)


def _print_planned(entries):
    for entry in entries:
        print(f'{entry["dataset"]}: {entry["date"]} {entry["url"]}')
        state = 'cached' if entry['cached'] else 'would fetch'
        print(f'{entry["dataset"]}: {state}')


def _print_live(result):
    for entry in result['cached']:
        print(f'{entry["dataset"]}: cached {entry["path"]}')
    for entry in result['fetched']:
        print(f'{entry["dataset"]}: fetched {entry["bytes"]} bytes '
              f'-> {entry["path"]}')
        if entry.get('extracted'):
            print(f'{entry["dataset"]}: extracted {entry["extracted"]}')
    for entry in result['failed']:
        print(f'{entry["dataset"]}: failed: {entry["error"]}')


def main(argv=None, opener=None, sleep=None):
    args = _parse_args(argv)

    if args.delay < 1.0:
        print('error: --delay must be at least 1.0 second', file=sys.stderr)
        return 2

    datasets = (args.only,) if args.only else vfr.DATASETS
    try:
        result = vfr.run(
            datasets,
            cache_root=args.cache_root,
            opener=opener,
            sleep=sleep if sleep is not None else time.sleep,
            delay=args.delay,
            force=args.force,
            dry_run=args.dry_run)
    except ValueError as exc:
        print(f'error: {exc}', file=sys.stderr)
        return 2

    if args.dry_run:
        _print_planned(result['planned'])
        for entry in result['failed']:
            print(f'{entry["dataset"]}: failed: {entry["error"]}')
        print(f'would fetch: '
              f'{sum(1 for e in result["planned"] if not e["cached"])}')
        print(f'cached: {sum(1 for e in result["planned"] if e["cached"])}')
        print(f'failed: {len(result["failed"])}')
    else:
        _print_live(result)
        print(f'fetched: {len(result["fetched"])}')
        print(f'cached: {len(result["cached"])}')
        print(f'failed: {len(result["failed"])}')

    if result['not_attempted']:
        print(f'not attempted: {", ".join(result["not_attempted"])}')
    if result['aborted']:
        print(f'aborted: {result["abort_reason"]}')
        return 2
    if result['failed']:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())

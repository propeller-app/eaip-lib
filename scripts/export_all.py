"""
Write every caa-map JSON file from saved eAIP pages.

Offline only: the ENR pages and every ``EG-AD-2.*.html`` page are read from
disk; nothing is fetched.

Run from the repository root::

    PYTHONPATH=. uv run python scripts/export_all.py

    PYTHONPATH=. uv run python scripts/export_all.py \
        --date 2026-11-26 --out-dir out-live

With neither ``--date`` nor ``--pages-dir`` the page directory is
``tests/fixtures``, exactly as before. ``--date`` reads
``.cache/eaip-lib/<date>``; ``--pages-dir`` reads an explicit directory.
When either option is given, every page must come from that directory; a
missing required ENR page is an error and nothing is written.
"""
import argparse
import datetime
import json
import pathlib
import re
import sys

from eaip import fetch, vfr
from eaip.export import (write_airfields_file, write_airspace_files,
                         write_danger_vors_files)


ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / 'tests' / 'fixtures'
OUT = ROOT / 'out'
VFR_SITES_FILE = 'vfr_sites.json'
VRPS_FILE = 'vrps.json'
OBSTACLES_FILE = 'obstacles.json'
OBSTACLES_META_FILE = 'obstacles-meta.json'
FIXTURE_FILES = {
    'ENR-2.1': 'EG-ENR-2.1.html',
    'ENR-5.1': 'EG-ENR-5.1.html',
    'ENR-4.1': 'EG-ENR-4.1.html',
}
OUTPUT_FILES = (
    'ctas.json',
    'ctrs.json',
    'tma.json',
    'atzs.json',
    'airfields.json',
    'skipped_airspaces.json',
    'danger.json',
    'danger_skipped.json',
    'vors.json',
    'vors_skipped.json',
)
AD2_FAILURES_FILE = 'ad2_failures.json'
ENR_FAILURES_FILE = 'enr_failures.json'
_AD2_FILENAME_RE = re.compile(r'^EG-AD-2\.([A-Za-z0-9]+)\.html$')


def _ad2_icao(filename):
    """The ICAO code in an AD-2 page filename, or ``''`` when it has none."""
    match = _AD2_FILENAME_RE.match(filename)
    return match.group(1).upper() if match is not None else ''


def resolve_pages_dir(date=None, pages_dir=None, cache_root=None,
                      fixtures_dir=FIXTURES):
    """
    The directory pages are read from.

    ``pages_dir`` wins, then ``date`` under ``cache_root`` (default: the
    repo-local cache), then ``fixtures_dir``. ``date`` and ``pages_dir`` are
    mutually exclusive.
    """
    if date is not None and pages_dir is not None:
        raise ValueError('--date and --pages-dir are mutually exclusive')
    if pages_dir is not None:
        return pathlib.Path(pages_dir)
    if date is not None:
        root = (pathlib.Path(cache_root) if cache_root is not None
                else fetch.default_cache_root())
        return root / date
    return pathlib.Path(fixtures_dir)


def _manifest_warnings(pages_dir, date):
    """Warnings for a missing, unreadable or mismatched ``manifest.json``."""
    path = pathlib.Path(pages_dir) / 'manifest.json'
    if not path.is_file():
        return [f'manifest.json missing: {path}']
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        return [f'manifest.json unreadable: {path}: {error}']
    found = data.get('eaip_date') if isinstance(data, dict) else None
    if found != date:
        return [
            f'manifest.json date {found!r} differs from --date {date!r}'
        ]
    return []


def _read_enr_documents(pages_dir):
    """
    The three ENR documents as text, and the path each one came from.

    Every page must be in ``pages_dir``; a missing one raises
    ``FileNotFoundError`` naming the page and directory.
    """
    documents = {}
    sources = {}
    for label, filename in FIXTURE_FILES.items():
        path = pathlib.Path(pages_dir) / filename
        if not path.is_file():
            raise FileNotFoundError(
                f'required {label} page missing: {path} '
                f'(page directory: {pages_dir})')
        documents[label] = path.read_text(encoding='utf-8')
        sources[label] = str(path)
    return documents, sources


def _read_ad2_pages(pages_dir):
    """
    Every ``EG-AD-2.*.html`` page keyed by filename, plus read failures.

    One unreadable page is recorded and the others are still read.
    """
    pages = {}
    failures = []
    for path in sorted(pathlib.Path(pages_dir).glob('EG-AD-2.*.html')):
        try:
            pages[path.name] = path.read_text(encoding='utf-8')
        except (OSError, UnicodeError) as error:
            failures.append({
                'name': path.name,
                'reason': f'page failed to read: {error}',
                'icao': _ad2_icao(path.name),
            })
    return pages, failures


def _obstacles_meta(data, row_count):
    """The ``obstacles-meta.json`` sidecar for a loaded obstacle cache."""
    manifest = data['manifest']
    return {
        'source_url': manifest.get('url'),
        'effective_date': data['date'],
        'sha256': manifest.get('sha256'),
        'row_count': row_count,
        'generated_at': datetime.datetime.now(
            datetime.timezone.utc).isoformat(timespec='seconds'),
    }


def _write_vfr_outputs(out_dir, cache_root):
    """
    Write the VFR, VRP and obstacle files from the newest valid caches.

    Each dataset is independent: a missing or invalid cache is recorded in its
    ``*_error`` and does not stop the other files or the eAIP exports.
    ``obstacles.json`` is a plain array; the fetch metadata goes beside it in
    ``obstacles-meta.json``.
    """
    result = {
        'vfr_sites': [],
        'vfr_failures': [],
        'vfr_date': None,
        'vfr_error': None,
        'vrps': [],
        'vrp_failures': [],
        'vrp_date': None,
        'vrp_error': None,
        'obstacles': [],
        'obstacle_failures': [],
        'obstacles_date': None,
        'obstacles_error': None,
    }

    try:
        data = vfr.load_cached_dataset(vfr.VFR_DATASET, cache_root)
        sites, failures = vfr.parse_vfr_csv(data['text'], data['date'])
        with open(pathlib.Path(out_dir) / VFR_SITES_FILE, 'w',
                  encoding='utf-8') as handle:
            json.dump(sites, handle, ensure_ascii=False, indent=1)
        result.update({
            'vfr_sites': sites,
            'vfr_failures': failures,
            'vfr_date': data['date'],
        })
    except (OSError, ValueError) as error:
        result['vfr_error'] = str(error)

    try:
        data = vfr.load_cached_dataset(vfr.VRP_DATASET, cache_root)
        vrps, failures = vfr.parse_vrp_csv(data['text'], data['date'])
        with open(pathlib.Path(out_dir) / VRPS_FILE, 'w',
                  encoding='utf-8') as handle:
            json.dump(vrps, handle, ensure_ascii=False, indent=1)
        result.update({
            'vrps': vrps,
            'vrp_failures': failures,
            'vrp_date': data['date'],
        })
    except (OSError, ValueError) as error:
        result['vrp_error'] = str(error)

    try:
        data = vfr.load_cached_dataset(vfr.OBSTACLES_DATASET, cache_root)
        obstacles, failures = vfr.read_obstacles_xls(data['content'])
        with open(pathlib.Path(out_dir) / OBSTACLES_FILE, 'w',
                  encoding='utf-8') as handle:
            json.dump(obstacles, handle, ensure_ascii=False, indent=1)
        meta = _obstacles_meta(data, len(obstacles))
        with open(pathlib.Path(out_dir) / OBSTACLES_META_FILE, 'w',
                  encoding='utf-8') as handle:
            json.dump(meta, handle, indent=2, sort_keys=True)
            handle.write('\n')
        result.update({
            'obstacles': obstacles,
            'obstacle_failures': failures,
            'obstacles_date': data['date'],
        })
    except (OSError, ValueError) as error:
        result['obstacles_error'] = str(error)

    return result


def export_all(out_dir=OUT, fixtures_dir=FIXTURES, pages_dir=None, date=None,
               cache_root=None):
    """
    Parse the saved pages and write all caa-map JSON files to ``out_dir``.

    AD 2 page and row failures are written to ``ad2_failures.json`` in the
    output directory; ENR-2.1 boundary failures are written to
    ``enr_failures.json``. Neither stops the other output, and the latter is
    written as an empty list when there are none.

    :return: ``{'airspaces': ..., 'airfields': [...], 'danger_vors': ...,
        'ad2_failures': [...], 'enr_failures': [...], 'pages_dir': str,
        'ad2_pages_read': int, 'enr_sources': {...}, 'warnings': [...]}``,
        plus the ``--date`` VFR keys (``vfr_sites``, ``vrps``, ``obstacles``
        and their failures/dates/errors).
    :raises FileNotFoundError: If the page directory or a required ENR page is
        missing.
    """
    pages_dir = resolve_pages_dir(
        date=date, pages_dir=pages_dir, cache_root=cache_root,
        fixtures_dir=fixtures_dir)
    if not pages_dir.is_dir():
        raise FileNotFoundError(f'pages directory missing: {pages_dir}')

    warnings = _manifest_warnings(pages_dir, date) if date is not None else []
    documents, sources = _read_enr_documents(pages_dir)
    ad2_pages, read_failures = _read_ad2_pages(pages_dir)

    out_dir = pathlib.Path(out_dir)
    airspaces = write_airspace_files(
        documents['ENR-2.1'], str(out_dir), ad2_pages=ad2_pages)
    airfields = write_airfields_file(ad2_pages, str(out_dir))
    danger_vors = write_danger_vors_files(
        documents['ENR-5.1'], documents['ENR-4.1'], str(out_dir))

    failures = read_failures + list(airspaces.get('failures') or [])
    enr_failures = list(airspaces.get('enr_failures') or [])
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / AD2_FAILURES_FILE).write_text(
        json.dumps(failures, ensure_ascii=False, indent=1),
        encoding='utf-8')
    (out_dir / ENR_FAILURES_FILE).write_text(
        json.dumps(enr_failures, ensure_ascii=False, indent=1),
        encoding='utf-8')

    vfr_outputs = (_write_vfr_outputs(out_dir, cache_root)
                   if date is not None else {})
    result = {
        'airspaces': airspaces,
        'airfields': airfields,
        'danger_vors': danger_vors,
        'ad2_failures': failures,
        'enr_failures': enr_failures,
        'pages_dir': str(pages_dir),
        'ad2_pages_read': len(ad2_pages),
        'enr_sources': sources,
        'warnings': warnings,
    }
    result.update(vfr_outputs)
    return result


def _print_dataset_failures(name, failures):
    """Print a dataset's failure count and one ENR-style line per failure."""
    print(f'{name} failures: {len(failures)}')
    for failure in failures:
        row_id = failure['row'] if failure['row'] is not None else '-'
        print(f'  skipped {failure["name"]} (row {row_id}): '
              f'{failure["reason"]}', file=sys.stderr)


def main(out_dir=OUT, fixtures_dir=FIXTURES, pages_dir=None, date=None,
         cache_root=None):
    """
    Export everything and print the page source, counts and any failures.
    """
    result = export_all(out_dir, fixtures_dir, pages_dir=pages_dir, date=date,
                        cache_root=cache_root)
    print(f'pages directory: {result["pages_dir"]}')
    print(f'AD 2 pages read: {result["ad2_pages_read"]}')

    for warning in result['warnings']:
        print(f'warning: {warning}', file=sys.stderr)

    airspaces = result['airspaces']
    danger_vors = result['danger_vors']
    counts = {
        'ctas.json': len(airspaces['ctas']),
        'ctrs.json': len(airspaces['ctrs']),
        'tma.json': len(airspaces['tma']),
        'atzs.json': len(airspaces['atzs']),
        'airfields.json': len(result['airfields']),
        'skipped_airspaces.json': len(airspaces['skipped']),
        'danger.json': len(danger_vors['danger']['danger']),
        'danger_skipped.json': len(danger_vors['danger']['skipped']),
        'vors.json': len(danger_vors['vors']['vors']),
        'vors_skipped.json': len(danger_vors['vors']['skipped']),
    }
    for filename in OUTPUT_FILES:
        print(f'{filename}: {counts[filename]} entries')

    if date is not None:
        if result['vfr_error'] is not None:
            print(f'warning: vfr: {result["vfr_error"]}', file=sys.stderr)
        else:
            print(f'{VFR_SITES_FILE}: {len(result["vfr_sites"])} entries '
                  f'(dataset date {result["vfr_date"]})')
            _print_dataset_failures('vfr', result['vfr_failures'])
        if result['vrp_error'] is not None:
            print(f'warning: vrp: {result["vrp_error"]}', file=sys.stderr)
        else:
            print(f'{VRPS_FILE}: {len(result["vrps"])} entries '
                  f'(dataset date {result["vrp_date"]})')
            _print_dataset_failures('vrp', result['vrp_failures'])
        if result['obstacles_error'] is not None:
            print(f'warning: obstacles: {result["obstacles_error"]}',
                  file=sys.stderr)
        else:
            print(f'{OBSTACLES_FILE}: {len(result["obstacles"])} entries '
                  f'(dataset date {result["obstacles_date"]})')
            _print_dataset_failures('obstacle', result['obstacle_failures'])

    failures = result['ad2_failures']
    print(f'{AD2_FAILURES_FILE}: {len(failures)} failures')
    for failure in failures:
        print(f'  {failure["icao"] or "?"} {failure["name"]}: '
              f'{failure["reason"]}', file=sys.stderr)

    enr_failures = result['enr_failures']
    print(f'{ENR_FAILURES_FILE}: {len(enr_failures)} failures')
    for failure in enr_failures:
        row_id = failure['row_id'] if failure['row_id'] is not None else '-'
        print(f'  skipped {failure["name"]} (row {row_id}): '
              f'{failure["error"]}', file=sys.stderr)
    return result


def parse_args(argv=None):
    """Parse the command line. ``--date`` and ``--pages-dir`` conflict."""
    parser = argparse.ArgumentParser(
        description='Export caa-map JSON from saved eAIP pages (offline).')
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        '--date', metavar='YYYY-MM-DD',
        help='read pages from .cache/eaip-lib/<date>')
    source.add_argument(
        '--pages-dir', metavar='PATH',
        help='read pages from this directory')
    parser.add_argument(
        '--cache-root', metavar='DIR',
        help='cache root used with --date (default: the repo-local cache)')
    parser.add_argument(
        '--out-dir', metavar='DIR', default=str(OUT),
        help=f'output directory (default: {OUT})')
    args = parser.parse_args(argv)
    if args.date is not None:
        try:
            datetime.date.fromisoformat(args.date)
        except ValueError:
            parser.error(
                f'invalid --date {args.date!r}; expected YYYY-MM-DD')
    return args


def cli(argv=None):
    """
    Run the command; return 1 when any AD 2 row or ENR-2.1 boundary failed.
    """
    args = parse_args(argv)
    try:
        result = main(
            out_dir=args.out_dir, fixtures_dir=FIXTURES,
            pages_dir=args.pages_dir, date=args.date,
            cache_root=args.cache_root)
    except (FileNotFoundError, NotADirectoryError) as error:
        print(f'error: {error}', file=sys.stderr)
        return 2
    failed = (
        result['ad2_failures']
        or result['enr_failures']
        or result.get('vfr_error')
        or result.get('vrp_error')
        or result.get('obstacles_error')
        or result.get('vfr_failures')
        or result.get('vrp_failures')
        or result.get('obstacle_failures')
    )
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(cli())

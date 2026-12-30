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
missing required ENR page is an error and nothing is written. The ENR-1.6,
ENR-2.2, ENR-5.2, ENR-5.3, ENR-5.5 and ENR-5.6 pages are optional: when one
is absent the other exports still run and its JSON is not written. The ENR
6-18 chart PDF (``EG-ENR-6-18.pdf``) is optional as well; when present it
writes ``asr.json``. When any of these optional inputs cannot be parsed, its
JSON is not written, the reason is reported and the exit code is 1, but the
other exports still run; stale files for that page are removed in both cases.
"""
import argparse
import datetime
import json
import pathlib
import re
import sys

from eaip import enr618, fetch, vfr
from eaip.export import (AERIAL_SITES_FAILURES_FILE, AERIAL_SITES_FILE,
                         AERODROME_NAVAIDS_FILE,
                         AERODROME_NAVAIDS_SKIPPED_FILE,
                         _AIRFIELDS_SOURCE,
                         AIAA_ATA_FAILURES_FILE, AIAA_ATA_FILE,
                         BIRD_AREAS_FAILURES_FILE, BIRD_AREAS_FILE,
                         ENR53_HAZARDS_FAILURES_FILE, ENR53_HAZARDS_FILE,
                         FIR_UIR_FILE, FMC_FAILURES_FILE, FMC_FILE,
                         LARS_FAILURES_FILE,
                         LARS_FILE, MATZ_FAILURES_FILE, MATZ_FILE,
                         MILITARY_ATZ_FAILURES_FILE, MILITARY_ATZ_FILE,
                         NAVAIDS_FILE, NAVAIDS_SKIPPED_FILE,
                         link_heliport_overlaps,
                         write_aerial_sites_file,
                         write_aerodrome_navaids_file,
                         write_aiaa_ata_file,
                         write_airfields_file, write_airspace_files,
                         write_bird_areas_file, write_danger_vors_files,
                         write_enr53_hazards_file, write_fmc_file,
                         write_lars_file, write_matz_file,
                         write_military_atzs_file, write_navaids_file)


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
    FIR_UIR_FILE,
    'atzs.json',
    'airfields.json',
    'skipped_airspaces.json',
    'danger.json',
    'danger_skipped.json',
    'vors.json',
    'vors_skipped.json',
    'navaids.json',
    'aerodrome_navaids.json',
)
AD2_FAILURES_FILE = 'ad2_failures.json'
ENR_FAILURES_FILE = 'enr_failures.json'
LARS_PAGE = 'EG-ENR-1.6.html'
MATZ_PAGE = 'EG-ENR-2.2.html'
AERIAL_PAGE = 'EG-ENR-5.5.html'
BIRD_PAGE = 'EG-ENR-5.6.html'
ENR52_PAGE = 'EG-ENR-5.2.html'
ENR53_PAGE = 'EG-ENR-5.3.html'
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


def _airfields_source(pages_dir, date):
    """The airfields.json source label for the exported page set."""
    if date is not None:
        return f'UK eAIP AIRAC {date}'
    manifest = pathlib.Path(pages_dir) / 'manifest.json'
    if manifest.is_file():
        try:
            data = json.loads(manifest.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            data = None
        found = data.get('eaip_date') if isinstance(data, dict) else None
        if isinstance(found, str) and found:
            return f'UK eAIP AIRAC {found}'
    return _AIRFIELDS_SOURCE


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


def _discard_lars_files(out_dir):
    """Remove ``lars.json`` and ``lars_failures.json`` if they exist."""
    for filename in (LARS_FILE, LARS_FAILURES_FILE):
        (pathlib.Path(out_dir) / filename).unlink(missing_ok=True)


def _discard_matz_files(out_dir):
    """Remove ``matz_raw.json`` and ``matz_failures.json`` if they exist."""
    for filename in (MATZ_FILE, MATZ_FAILURES_FILE):
        (pathlib.Path(out_dir) / filename).unlink(missing_ok=True)


def _discard_military_atzs_files(out_dir):
    """Remove ``military_atzs.json`` and its failures file if they exist."""
    for filename in (MILITARY_ATZ_FILE, MILITARY_ATZ_FAILURES_FILE):
        (pathlib.Path(out_dir) / filename).unlink(missing_ok=True)


def _discard_aerial_sites_files(out_dir):
    """Remove ``aerial_sites.json`` and its failures file if they exist."""
    for filename in (AERIAL_SITES_FILE, AERIAL_SITES_FAILURES_FILE):
        (pathlib.Path(out_dir) / filename).unlink(missing_ok=True)


def _discard_bird_areas_files(out_dir):
    """Remove ``bird_areas.json`` and its failures file if they exist."""
    for filename in (BIRD_AREAS_FILE, BIRD_AREAS_FAILURES_FILE):
        (pathlib.Path(out_dir) / filename).unlink(missing_ok=True)


def _discard_enr53_hazards_files(out_dir):
    """Remove ``enr53_hazards.json`` and its failures file if they exist."""
    for filename in (ENR53_HAZARDS_FILE, ENR53_HAZARDS_FAILURES_FILE):
        (pathlib.Path(out_dir) / filename).unlink(missing_ok=True)


def _discard_aiaa_ata_files(out_dir):
    """Remove ``aiaa_ata.json`` and its failures file if they exist."""
    for filename in (AIAA_ATA_FILE, AIAA_ATA_FAILURES_FILE):
        (pathlib.Path(out_dir) / filename).unlink(missing_ok=True)


def _enr53_reference_geometries(boundaries):
    """
    ENR-5.1 parsed boundaries in ENR-5.3 geometry shape, by ident and name.

    ENR-5.3 ``Same extent as EGD127`` refers to an ENR-5.1 area, so the
    danger-area geometry is supplied to the ENR-5.3 export.
    """
    references = {}
    for ident, boundary in boundaries.items():
        circle = boundary.get('circle')
        if circle is None:
            geometry = {
                'shape': 'polygon',
                'points': [dict(point) for point in boundary['points']],
            }
        else:
            geometry = {
                'shape': 'circle',
                'centre': dict(circle['centre']),
                'radius_nm': circle['radius_nm'],
                'radius_printed': circle['printed_radius'],
                'radius_unit': circle['printed_unit'],
                'boundary': [dict(point) for point in boundary['points']],
            }
        references[ident] = geometry
        if boundary.get('name'):
            references[boundary['name']] = geometry
    return references


def export_all(out_dir=OUT, fixtures_dir=FIXTURES, pages_dir=None, date=None,
               cache_root=None):
    """
    Parse the saved pages and write all caa-map JSON files to ``out_dir``.

    AD 2 page and row failures are written to ``ad2_failures.json`` in the
    output directory; ENR-2.1 boundary failures are written to
    ``enr_failures.json``. Every AD 2.22 Frequency Monitoring Code is written
    to ``fmcs.json``; any code that cannot be paired or FMC boundary shape
    that fails to parse is written to ``fmc_failures.json``. None of these
    stops the other output, and the ENR
    failure file is written as an empty list when there are none. When the
    optional ENR-1.6 page is present, ``lars.json`` and
    ``lars_failures.json`` are written. When it is absent or cannot be
    parsed, both are removed from the output directory, ``lars_error``
    records any parse reason, and the other exports still run. The optional
    ENR-2.2 page works the same way for ``matz_raw.json``,
    ``matz_failures.json``, ``military_atzs.json`` and
    ``military_atzs_failures.json`` (``matz``, ``matz_error``,
    ``military_atzs``, ``military_atzs_error``). The optional ENR-5.5 page
    writes ``aerial_sites.json`` and ``aerial_sites_failures.json``; when it
    is absent both are removed and the other exports still run. The optional
    ENR-5.6 page works the same way for ``bird_areas.json`` and
    ``bird_areas_failures.json`` (``bird_areas``, ``bird_area_failures``,
    ``bird_areas_error``). The optional ENR-5.2 page writes
    ``aiaa_ata.json`` and ``aiaa_ata_failures.json`` for the charted AIAA
    and ATA categories only (``aiaa_ata``, ``aiaa_ata_failures``,
    ``aiaa_ata_error``); the page's other categories are counted but not
    exported. The optional ENR-5.3 page writes
    ``enr53_hazards.json`` and ``enr53_hazards_failures.json`` for the charted
    HIRTA, GVS and laser categories (``enr53_hazards``,
    ``enr53_hazard_failures``, ``enr53_hazards_error``); the page's other
    categories are not exported.

    :return: ``{'airspaces': ..., 'airfields': [...], 'danger_vors': ...,
        'navaids': {...}, 'aerodrome_navaids': {...}, 'fmcs': [...],
        'fmc_failures': [...],
        'ad2_failures': [...], 'enr_failures': [...], 'lars': {...} or None,
        'lars_error': str or None, 'lars_page': str, 'matz': {...} or None,
        'matz_error': str or None, 'matz_page': str,
        'military_atzs': {...} or None, 'military_atzs_error': str or None,
        'aerial_sites': [...] or None, 'aerial_site_failures': [...],
        'aerial_sites_error': str or None, 'aerial_page': str,
        'bird_areas': [...] or None, 'bird_area_failures': [...],
        'bird_areas_error': str or None, 'bird_page': str,
        'aiaa_ata': [...] or None, 'aiaa_ata_failures': [...],
        'aiaa_ata_error': str or None, 'aiaa_ata_page': str,
        'enr53_hazards': [...] or None, 'enr53_hazard_failures': [...],
        'enr53_hazards_error': str or None, 'enr53_page': str,
        'pages_dir': str, 'ad2_pages_read': int, 'enr_sources': {...},
        'warnings': [...]}``,
        plus the ``--date`` VFR
        keys (``vfr_sites``, ``vrps``, ``obstacles`` and their
        failures/dates/errors).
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
    airfields = write_airfields_file(
        ad2_pages, str(out_dir),
        source=_airfields_source(pages_dir, date))
    fmc = write_fmc_file(ad2_pages, str(out_dir))
    danger_vors = write_danger_vors_files(
        documents['ENR-5.1'], documents['ENR-4.1'], str(out_dir))
    enr53_references = _enr53_reference_geometries(
        danger_vors['boundaries'])
    navaids = write_navaids_file(documents['ENR-4.1'], str(out_dir))
    aerodrome_navaids = write_aerodrome_navaids_file(
        ad2_pages, str(out_dir), enr41_html=documents['ENR-4.1'])

    aerial_path = pathlib.Path(pages_dir) / AERIAL_PAGE
    aerial = None
    aerial_error = None
    if aerial_path.is_file():
        try:
            aerial = write_aerial_sites_file(
                aerial_path.read_text(encoding='utf-8'), str(out_dir),
                source=(f'ENR-5.5 {date}' if date else 'ENR-5.5'))
        except ValueError as error:
            aerial_error = str(error)
    if aerial is None:
        _discard_aerial_sites_files(out_dir)

    bird_path = pathlib.Path(pages_dir) / BIRD_PAGE
    bird = None
    bird_error = None
    if bird_path.is_file():
        try:
            bird = write_bird_areas_file(
                bird_path.read_text(encoding='utf-8'), str(out_dir),
                source=(f'ENR-5.6 {date}' if date else 'ENR-5.6'))
        except ValueError as error:
            bird_error = str(error)
    if bird is None:
        _discard_bird_areas_files(out_dir)

    enr53_path = pathlib.Path(pages_dir) / ENR53_PAGE
    enr53 = None
    enr53_error = None
    if enr53_path.is_file():
        try:
            enr53 = write_enr53_hazards_file(
                enr53_path.read_text(encoding='utf-8'), str(out_dir),
                source=(f'ENR-5.3 {date}' if date else 'ENR-5.3'),
                references=enr53_references)
        except ValueError as error:
            enr53_error = str(error)
    if enr53 is None:
        _discard_enr53_hazards_files(out_dir)

    enr52_path = pathlib.Path(pages_dir) / ENR52_PAGE
    aiaa_ata = None
    aiaa_ata_error = None
    if enr52_path.is_file():
        try:
            aiaa_ata = write_aiaa_ata_file(
                enr52_path.read_text(encoding='utf-8'), str(out_dir),
                source=(f'ENR-5.2 {date}' if date else 'ENR-5.2'))
        except ValueError as error:
            aiaa_ata_error = str(error)
    if aiaa_ata is None:
        _discard_aiaa_ata_files(out_dir)

    lars_path = pathlib.Path(pages_dir) / LARS_PAGE
    lars = None
    lars_error = None
    if lars_path.is_file():
        try:
            lars = write_lars_file(
                lars_path.read_text(encoding='utf-8'), str(out_dir))
        except ValueError as error:
            lars_error = str(error)
    if lars is None:
        _discard_lars_files(out_dir)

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
    if aerial and vfr_outputs.get('vfr_sites'):
        linked_aerial, linked_vfr, matches = link_heliport_overlaps(
            aerial['aerial_sites'], vfr_outputs['vfr_sites'])
        if matches:
            aerial['aerial_sites'] = linked_aerial
            vfr_outputs['vfr_sites'] = linked_vfr
            for filename, records in (
                    (AERIAL_SITES_FILE, linked_aerial),
                    (VFR_SITES_FILE, linked_vfr)):
                with open(pathlib.Path(out_dir) / filename, 'w',
                          encoding='utf-8') as handle:
                    json.dump(records, handle, ensure_ascii=False, indent=1)

    matz_path = pathlib.Path(pages_dir) / MATZ_PAGE
    matz_html = (matz_path.read_text(encoding='utf-8')
                 if matz_path.is_file() else None)
    matz = None
    matz_error = None
    if matz_html is not None:
        try:
            matz = write_matz_file(
                matz_html, str(out_dir),
                airfields=airfields,
                vfr_sites=vfr_outputs.get('vfr_sites') or [])
        except ValueError as error:
            matz_error = str(error)
    if matz is None:
        _discard_matz_files(out_dir)

    military_atzs = None
    military_atzs_error = None
    if matz_html is not None:
        try:
            military_atzs = write_military_atzs_file(
                matz_html, str(out_dir),
                civil_atz_names=[entry['name']
                                 for entry in airspaces['atzs']])
        except ValueError as error:
            military_atzs_error = str(error)
    if military_atzs is None:
        _discard_military_atzs_files(out_dir)

    asr_pdf = pathlib.Path(pages_dir) / 'EG-ENR-6-18.pdf'
    asr = None
    asr_error = None
    if asr_pdf.is_file():
        try:
            asr = enr618.write_asr_file(
                asr_pdf, out_dir,
                source=(f'ENR 6-18 {date}' if date else 'ENR 6-18'))
        except (OSError, ValueError) as error:
            asr_error = str(error)
    if asr is None:
        (pathlib.Path(out_dir) / 'asr.json').unlink(missing_ok=True)

    result = {
        'asr': asr,
        'asr_error': asr_error,
        'asr_page': str(asr_pdf),
        'airspaces': airspaces,
        'airfields': airfields,
        'danger_vors': danger_vors,
        'navaids': navaids,
        'aerodrome_navaids': aerodrome_navaids,
        'aerial_sites': aerial['aerial_sites'] if aerial else None,
        'aerial_site_failures': aerial['failures'] if aerial else [],
        'aerial_sites_error': aerial_error,
        'aerial_page': str(aerial_path),
        'bird_areas': bird['bird_areas'] if bird else None,
        'bird_area_failures': bird['failures'] if bird else [],
        'bird_areas_error': bird_error,
        'bird_page': str(bird_path),
        'enr53_hazards': enr53['enr53_hazards'] if enr53 else None,
        'enr53_hazard_failures': enr53['failures'] if enr53 else [],
        'enr53_hazards_error': enr53_error,
        'enr53_page': str(enr53_path),
        'aiaa_ata': aiaa_ata['aiaa_ata'] if aiaa_ata else None,
        'aiaa_ata_failures': aiaa_ata['failures'] if aiaa_ata else [],
        'aiaa_ata_error': aiaa_ata_error,
        'aiaa_ata_page': str(enr52_path),
        'fmcs': fmc['fmcs'],
        'fmc_failures': fmc['failures'],
        'ad2_failures': failures,
        'enr_failures': enr_failures,
        'lars': lars,
        'lars_error': lars_error,
        'lars_page': str(lars_path),
        'matz': matz,
        'matz_error': matz_error,
        'matz_page': str(matz_path),
        'military_atzs': military_atzs,
        'military_atzs_error': military_atzs_error,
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
        FIR_UIR_FILE: len(airspaces['fir_uir']),
        'atzs.json': len(airspaces['atzs']),
        'airfields.json': len(result['airfields']),
        'skipped_airspaces.json': len(airspaces['skipped']),
        'danger.json': len(danger_vors['danger']['danger']),
        'danger_skipped.json': len(danger_vors['danger']['skipped']),
        'vors.json': len(danger_vors['vors']['vors']),
        'vors_skipped.json': len(danger_vors['vors']['skipped']),
        'navaids.json': len(result['navaids']['navaids']),
        'aerodrome_navaids.json': len(
            result['aerodrome_navaids']['navaids']),
    }
    for filename in OUTPUT_FILES:
        print(f'{filename}: {counts[filename]} entries')
    if result['asr'] is None:
        if result['asr_error'] is not None:
            print(f'asr.json: not written ({result["asr_error"]})')
        else:
            print(f'asr.json: not written '
                  f'(ENR-6-18 PDF missing: {result["asr_page"]})')
    else:
        print(f'asr.json: {len(result["asr"]["regions"])} regions')

    navaids_skipped = result['navaids']['skipped']
    if navaids_skipped:
        print(f'{NAVAIDS_SKIPPED_FILE}: {len(navaids_skipped)} failures')
        for failure in navaids_skipped:
            print(f'  skipped {failure["name"]} '
                  f'({failure["type"]} {failure["id"]}): '
                  f'{failure["reason"]}', file=sys.stderr)
    else:
        print(f'{NAVAIDS_SKIPPED_FILE}: not written (0 skipped)')

    aerodrome_navaids = result['aerodrome_navaids']
    aerodrome_skipped = aerodrome_navaids['skipped']
    if aerodrome_skipped:
        print(f'{AERODROME_NAVAIDS_SKIPPED_FILE}: '
              f'{len(aerodrome_skipped)} failures')
        for failure in aerodrome_skipped:
            print(f'  skipped {failure["aerodrome"]} {failure["id"]}: '
                  f'{failure["reason"]}', file=sys.stderr)
    else:
        print(f'{AERODROME_NAVAIDS_SKIPPED_FILE}: not written (0 skipped)')

    aerial = result['aerial_sites']
    if aerial is None:
        if result['aerial_sites_error'] is not None:
            print(f'{AERIAL_SITES_FILE}: not written '
                  f'({result["aerial_sites_error"]})')
        else:
            print(f'{AERIAL_SITES_FILE}: not written '
                  f'(ENR-5.5 page missing: {result["aerial_page"]})')
    else:
        print(f'{AERIAL_SITES_FILE}: {len(aerial)} entries')
        print(f'{AERIAL_SITES_FAILURES_FILE}: '
              f'{len(result["aerial_site_failures"])} failures')
        for failure in result['aerial_site_failures']:
            row_id = (failure['row_id']
                      if failure['row_id'] is not None else '-')
            print(f'  skipped {failure["name"]} (row {row_id}): '
                  f'{failure["reason"]}', file=sys.stderr)

    bird = result['bird_areas']
    if bird is None:
        if result['bird_areas_error'] is not None:
            print(f'{BIRD_AREAS_FILE}: not written '
                  f'({result["bird_areas_error"]})')
        else:
            print(f'{BIRD_AREAS_FILE}: not written '
                  f'(ENR-5.6 page missing: {result["bird_page"]})')
    else:
        print(f'{BIRD_AREAS_FILE}: {len(bird)} entries')
        print(f'{BIRD_AREAS_FAILURES_FILE}: '
              f'{len(result["bird_area_failures"])} failures')
        for failure in result['bird_area_failures']:
            row = failure['row'] if failure['row'] is not None else '-'
            print(f'  skipped {failure["name"]} (row {row}): '
                  f'{failure["reason"]}', file=sys.stderr)

    enr53 = result['enr53_hazards']
    if enr53 is None:
        if result['enr53_hazards_error'] is not None:
            print(f'{ENR53_HAZARDS_FILE}: not written '
                  f'({result["enr53_hazards_error"]})')
        else:
            print(f'{ENR53_HAZARDS_FILE}: not written '
                  f'(ENR-5.3 page missing: {result["enr53_page"]})')
    else:
        print(f'{ENR53_HAZARDS_FILE}: {len(enr53)} entries')
        print(f'{ENR53_HAZARDS_FAILURES_FILE}: '
              f'{len(result["enr53_hazard_failures"])} failures')
        for failure in result['enr53_hazard_failures']:
            row = failure['row'] if failure['row'] is not None else '-'
            print(f'  skipped {failure["name"]} (row {row}): '
                  f'{failure["reason"]}', file=sys.stderr)

    aiaa_ata = result['aiaa_ata']
    if aiaa_ata is None:
        if result['aiaa_ata_error'] is not None:
            print(f'{AIAA_ATA_FILE}: not written '
                  f'({result["aiaa_ata_error"]})')
        else:
            print(f'{AIAA_ATA_FILE}: not written '
                  f'(ENR-5.2 page missing: {result["aiaa_ata_page"]})')
    else:
        print(f'{AIAA_ATA_FILE}: {len(aiaa_ata)} entries')
        print(f'{AIAA_ATA_FAILURES_FILE}: '
              f'{len(result["aiaa_ata_failures"])} failures')
        for failure in result['aiaa_ata_failures']:
            row = failure['row'] if failure['row'] is not None else '-'
            print(f'  skipped {failure["name"]} (row {row}): '
                  f'{failure["reason"]}', file=sys.stderr)

    print(f'{FMC_FILE}: {len(result["fmcs"])} entries')
    fmc_failures = result['fmc_failures']
    print(f'{FMC_FAILURES_FILE}: {len(fmc_failures)} failures')
    for failure in fmc_failures:
        print(f'  {failure["icao"] or "?"} {failure["source"]}: '
              f'{failure["reason"]}', file=sys.stderr)

    lars = result['lars']
    if lars is None:
        if result['lars_error'] is not None:
            print(f'{LARS_FILE}: not written ({result["lars_error"]})')
        else:
            print(f'{LARS_FILE}: not written '
                  f'(ENR-1.6 page missing: {result["lars_page"]})')
    else:
        print(f'{LARS_FILE}: {len(lars["lars"])} entries')
        print(f'{LARS_FAILURES_FILE}: {len(lars["failures"])} failures')
        for failure in lars['failures']:
            print(f'  skipped {failure["name"]} (row {failure["row"]}): '
                  f'{failure["reason"]}', file=sys.stderr)

    matz = result['matz']
    if matz is None:
        if result['matz_error'] is not None:
            print(f'{MATZ_FILE}: not written ({result["matz_error"]})')
        else:
            print(f'{MATZ_FILE}: not written '
                  f'(ENR-2.2 page missing: {result["matz_page"]})')
    else:
        print(f'{MATZ_FILE}: {len(matz["matz"])} entries')
        print(f'{MATZ_FAILURES_FILE}: {len(matz["failures"])} failures')
        for failure in matz['failures']:
            print(f'  skipped {failure["name"]} (row {failure["row"]}): '
                  f'{failure["reason"]}', file=sys.stderr)

    military_atzs = result['military_atzs']
    if military_atzs is None:
        if result['military_atzs_error'] is not None:
            print(f'{MILITARY_ATZ_FILE}: not written '
                  f'({result["military_atzs_error"]})')
        else:
            print(f'{MILITARY_ATZ_FILE}: not written '
                  f'(ENR-2.2 page missing: {result["matz_page"]})')
    else:
        print(f'{MILITARY_ATZ_FILE}: '
              f'{len(military_atzs["military_atzs"])} entries')
        print(f'{MILITARY_ATZ_FAILURES_FILE}: '
              f'{len(military_atzs["failures"])} failures')
        for failure in military_atzs['failures']:
            print(f'  skipped {failure["name"]} (row {failure["row"]}): '
                  f'{failure["reason"]}', file=sys.stderr)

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
    Run the command; return 1 when any row or boundary parse failed.

    A missing ENR-1.6, ENR-2.2, ENR-5.2 or ENR-5.5 page is not a failure: its
    JSON is simply not written and the exit code is unchanged. An
    unparseable optional page is a failure: its JSON is not written, the
    reason is printed and the exit code is 1; the other outputs are still
    written. A military ATZ row failure, or an exact name collision with a
    civil AD 2.17 ATZ, also returns 1 and is reported in
    ``military_atzs_failures.json``.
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
    lars_failures = (result['lars']['failures']
                     if result['lars'] is not None else [])
    matz_failures = (result['matz']['failures']
                     if result['matz'] is not None else [])
    military_atz_failures = (result['military_atzs']['failures']
                             if result['military_atzs'] is not None else [])
    failed = (
        result['ad2_failures']
        or result['enr_failures']
        or result['fmc_failures']
        or lars_failures
        or matz_failures
        or military_atz_failures
        or result['lars_error']
        or result['matz_error']
        or result['military_atzs_error']
        or result.get('aerial_sites_error')
        or result.get('aerial_site_failures')
        or result.get('bird_areas_error')
        or result.get('bird_area_failures')
        or result.get('aiaa_ata_error')
        or result.get('aiaa_ata_failures')
        or result.get('asr_error')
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

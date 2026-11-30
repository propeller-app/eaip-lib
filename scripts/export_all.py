"""
Write every caa-map JSON file from the saved eAIP fixtures.

Offline only: the ENR fixtures and every ``EG-AD-2.*.html`` page are read from
disk; nothing is fetched.

Run from the repository root::

    PYTHONPATH=. uv run python scripts/export_all.py
"""
import pathlib

from eaip.export import write_airspace_files, write_danger_vors_files


ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / 'tests' / 'fixtures'
OUT = ROOT / 'out'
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
    'skipped_airspaces.json',
    'danger.json',
    'danger_skipped.json',
    'vors.json',
    'vors_skipped.json',
)


def _read_fixtures(fixtures_dir):
    """
    The three fixture documents as text, raising when one is missing.
    """
    documents = {}
    for label, filename in FIXTURE_FILES.items():
        path = pathlib.Path(fixtures_dir) / filename
        if not path.is_file():
            raise FileNotFoundError(f'{label} fixture missing: {path}')
        documents[label] = path.read_text(encoding='utf-8')
    return documents


def _read_ad2_pages(fixtures_dir):
    """
    Every ``EG-AD-2.*.html`` fixture, keyed by filename in sorted order.
    """
    return {
        path.name: path.read_text(encoding='utf-8')
        for path in sorted(pathlib.Path(fixtures_dir).glob('EG-AD-2.*.html'))
    }


def export_all(out_dir=OUT, fixtures_dir=FIXTURES):
    """
    Parse the saved fixtures and write all caa-map JSON files to ``out_dir``.

    :return: ``{'airspaces': ..., 'danger_vors': ...}`` writer results.
    :raises FileNotFoundError: If a fixture is missing.
    """
    documents = _read_fixtures(fixtures_dir)
    ad2_pages = _read_ad2_pages(fixtures_dir)
    out_dir = pathlib.Path(out_dir)
    airspaces = write_airspace_files(
        documents['ENR-2.1'], str(out_dir), ad2_pages=ad2_pages)
    danger_vors = write_danger_vors_files(
        documents['ENR-5.1'], documents['ENR-4.1'], str(out_dir))
    return {'airspaces': airspaces, 'danger_vors': danger_vors}


def main(out_dir=OUT, fixtures_dir=FIXTURES):
    """
    Export everything and print one line per written file.
    """
    result = export_all(out_dir, fixtures_dir)
    airspaces = result['airspaces']
    danger_vors = result['danger_vors']
    counts = {
        'ctas.json': len(airspaces['ctas']),
        'ctrs.json': len(airspaces['ctrs']),
        'tma.json': len(airspaces['tma']),
        'atzs.json': len(airspaces['atzs']),
        'skipped_airspaces.json': len(airspaces['skipped']),
        'danger.json': len(danger_vors['danger']['danger']),
        'danger_skipped.json': len(danger_vors['danger']['skipped']),
        'vors.json': len(danger_vors['vors']['vors']),
        'vors_skipped.json': len(danger_vors['vors']['skipped']),
    }
    for filename in OUTPUT_FILES:
        print(f'{filename}: {counts[filename]} entries')
    return result


if __name__ == '__main__':
    main()

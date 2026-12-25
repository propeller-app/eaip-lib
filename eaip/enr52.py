"""Parse ENR 5.2 military exercise, AIAA and ATA areas.

The page has one three-column table: designation/lateral limits, vertical
limits and remarks. AIAA and ATA rows are the charted overlay records exported
by :mod:`eaip.export`. The same table also holds MTA, TRA, TRAG, AARA/ARA,
NSGA, one ASAC training area and one navigational flying training area; they
are parsed and categorised so they can be counted, but are deliberately not
exported until their chart visibility is decided.

The page has no dedicated frequency field. ``frequency`` collects the printed
MHz-form frequencies in the remarks cell in page order; a row with no printed
frequency has an empty list, never a guessed value.
"""

import re
import typing

from bs4 import BeautifulSoup

from eaip.amendments import remove_noncurrent_amendments
from eaip.enr21 import _text_with_breaks
from eaip.enr51 import (_activation, _boundary_text, _field, _limits,
                        _limits_cell, parse_enr51_boundary)


#: Categories exported as chart overlays: AIAA and ATA only.
CHARTED_CATEGORIES = ('aiaa', 'ata')

_PREFIX_CATEGORIES = (
    ('AIAA ', 'aiaa'),
    ('ATA ', 'ata'),
    ('MTA ', 'mta'),
    ('TRA ', 'tra'),
    ('TRAG ', 'trag'),
    ('AARA ', 'aara'),
    ('ARA ', 'ara'),
    ('NSGA ', 'nsga'),
)
_FREQUENCY_RE = re.compile(r'\b\d{3}\.\d{3}\b')
_BUT_EXCLUDING_RE = re.compile(
    r'\s+\bbut\s+excluding\s+(?P<text>.+?)\.?\s*$', re.IGNORECASE)


def _category(name: str) -> typing.Optional[str]:
    """
    Category from the printed designation prefix, or None when unknown.
    """
    upper = (name or '').upper()
    if upper.startswith('AIRBORNE SURVEILLANCE AND CONTROL'):
        return 'asac'
    if upper.startswith('NAVIGATIONAL FLYING'):
        return 'navigational_flying_training'
    for prefix, category in _PREFIX_CATEGORIES:
        if upper.startswith(prefix):
            return category
    return None


def _strip_but_excluding(text: str
                         ) -> typing.Tuple[str, typing.List[str]]:
    """
    Split a trailing ``but excluding ...`` sentence from the boundary text.

    The captured wording is kept as an exclusion; no geometry is subtracted.
    This is the ENR 5.2 wording variant of ENR 5.1's ``Excluding ...``.
    """
    match = _BUT_EXCLUDING_RE.search(text)
    if match is None:
        return text, []
    captured = match.group('text').strip()
    if captured.endswith('.'):
        captured = captured[:-1]
    return text[:match.start()].rstrip(), [captured]


def _text_or_none(cell) -> typing.Optional[str]:
    """Visible cell text, or None when it is blank or a printed ``-``."""
    text = _text_with_breaks(cell)
    return None if text in ('', '-') else text


def parse_enr52(html: str) -> typing.Tuple[
        typing.List[typing.Dict[str, typing.Any]],
        typing.List[typing.Dict[str, typing.Any]]]:
    """
    Parse an eAIP ENR-5.2 document into raw records, all categories included.

    Header and column-number rows have no ``td`` cells and are skipped. A row
    with the wrong cell count, no tagged name or an unrecognised category
    becomes a failure, never a guessed record.

    :param html: The eAIP ENR-5.2 HTML document.
    :return: ``(records, failures)`` in document order. A record has ``row``
        (1-based data-row number), ``row_id`` (str or None), ``name`` (str),
        ``category`` (str), ``boundary_text`` (str), ``limits`` (ENR-5.1
        ``{'upper', 'lower'}`` dicts with ``value``, ``uom``, ``code``,
        ``annotation`` and ``text``), ``frequency`` (list of printed MHz
        strings), ``remarks`` (str or None) and ``activation`` (list of
        printed activity texts). A failure has ``row``, ``row_id``, ``name``
        and ``reason``.
    """
    soup = remove_noncurrent_amendments(
        BeautifulSoup(html, 'html.parser'))

    records = []
    failures = []
    row_number = 0
    for row in soup.find_all('tr'):
        cells = row.find_all('td', recursive=False)
        if not cells:
            continue
        row_number += 1
        row_id = row.get('row_id') or None
        name = _field(cells[0], 'TAIRSPACE;TXT_NAME')

        def failure(reason):
            return {
                'row': row_number,
                'row_id': row_id,
                'name': name or '',
                'reason': reason,
            }

        if len(cells) != 3:
            failures.append(failure(
                f'expected 3 cells, found {len(cells)}'))
            continue
        if not name:
            failures.append(failure('missing TXT_NAME'))
            continue

        category = _category(name)
        if category is None:
            failures.append(failure('unrecognised category'))
            continue

        boundary_text = _boundary_text(cells[0], '', name)
        if not boundary_text:
            failures.append(failure(
                'unrecognised lateral-limit wording'))
            continue

        remarks = _text_or_none(cells[2])
        records.append({
            'row': row_number,
            'row_id': row_id,
            'name': name,
            'category': category,
            'boundary_text': boundary_text,
            'limits': _limits(_limits_cell(cells)),
            'frequency': _FREQUENCY_RE.findall(remarks or ''),
            'remarks': remarks,
            'activation': _activation(cells),
        })

    return records, failures


def parse_enr52_geometry(record: typing.Mapping[str, typing.Any]
                         ) -> typing.Dict[str, typing.Any]:
    """
    Parse one ENR-5.2 record's lateral limits with the ENR-5.1 machinery.

    A trailing ``but excluding ...`` sentence is recorded with the other
    exclusions; ``then along ... to`` coastline phrases become straight chords
    flagged as approximations, exactly as :func:`eaip.enr51.parse_enr51_boundary`
    does. Nothing else is guessed.

    :param record: A record from :func:`parse_enr52` (only ``boundary_text``
        is used).
    :return: The :func:`eaip.enr51.parse_enr51_boundary` dict: ``shape``,
        ``points``, ``exclusions``, ``approximations``, ``approximate`` and
        ``circle``. Coordinates are WGS84 decimal degrees and ``points`` is
        closed (first equals last).
    :raises BoundaryError: If the text does not fit the printed grammar.
    """
    text = re.sub(r'\s+', ' ', record.get('boundary_text') or '').strip()
    text, extra_exclusions = _strip_but_excluding(text)
    parsed = parse_enr51_boundary(text)
    if extra_exclusions:
        parsed = dict(parsed)
        parsed['exclusions'] = (
            list(parsed.get('exclusions') or []) + extra_exclusions)
    return parsed

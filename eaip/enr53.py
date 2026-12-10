"""Parse ENR 5.3 other activities and select the charted hazard categories.

The page is one logical five-column table split over two HTML tables. Its rows
are not labelled by category: they form contiguous blocks and most blocks carry
a keyword in the record name. The two laser rows whose names have no ``LASER``
(``MOD PORTON DOWN`` and ``QINETIQ PERSHORE``) are named explicitly, and an
unrecognised name inside a block inherits the preceding category. The balloon
block is the one mixed block: its three exercise areas carry an ``EXERCISE``
keyword but do not start a new category.

Only ``CHARTED_CATEGORIES`` are exported by :mod:`eaip.export`; the page's
other categories are parsed so they can be counted, never so they can be drawn.
"""

import re
import typing

from bs4 import BeautifulSoup

from eaip.amendments import remove_noncurrent_amendments
from eaip.airspace.boundary import (BoundaryError, _COORD_RE, parse_ad2_boundary,
                                    parse_boundary)
from eaip.enr21 import _text_with_breaks
from eaip.enr51 import (_activation, _boundary_text, _field, _limits,
                        _limits_cell)


#: Categories named by the 2025 chart legend: HIRTA, GVS and permanent lasers.
CHARTED_CATEGORIES = ('hirta', 'gas_venting_station', 'laser_site')

#: Laser rows in the laser block whose names contain no ``LASER``.
_LASER_NAMES = frozenset(('MOD PORTON DOWN', 'QINETIQ PERSHORE'))
_POLYGON_PREFIX_RE = re.compile(
    r'^\s*Area\s+bounded\s+by\s+straight\s+lines\s+joining\s+successively\s+'
    r'the\s+following\s+points\s*:\s*',
    re.IGNORECASE)


def _category(name: str, previous: typing.Optional[str]
              ) -> typing.Optional[str]:
    """
    Category of a record from its name and the preceding block.

    ``exercise_area`` is a keyword inside the balloon block, so the caller does
    not let it replace the preceding block category. An unrecognised name
    inherits ``previous``; immediately after the flares block that is the
    balloon block.
    """
    upper = name.upper()
    if 'SMALL ARMS' in upper:
        return 'small_arms_range'
    if 'FLARES AND ILLUMINANTS' in upper:
        return 'flares_illuminants'
    if 'EXERCISE AREAS' in upper:
        return 'exercise_area'
    if upper.endswith(' GVS') or 'GAS VENTING' in upper:
        return 'gas_venting_station'
    if 'HIRTA' in upper:
        return 'hirta'
    if 'LASER' in upper or upper in _LASER_NAMES:
        return 'laser_site'
    if 'UK ORBIT AREA' in upper:
        return 'orbit_lobe' if 'LOBE' in upper else 'orbit_area'
    if upper.endswith(' OSA'):
        return 'osa'
    if 'MET RESEARCH FLIGHTS AREA' in upper:
        return 'met_research_area'
    if 'UK OPERATING AREA' in upper:
        return 'operating_area'
    if previous == 'flares_illuminants':
        return 'balloon_site'
    return previous


def _text_or_none(cell) -> typing.Optional[str]:
    """Visible cell text, or None when it is blank or a printed ``-``."""
    text = _text_with_breaks(cell)
    return None if text in ('', '-') else text


def parse_enr53(html: str) -> typing.Tuple[
        typing.List[typing.Dict[str, typing.Any]],
        typing.List[typing.Dict[str, typing.Any]]]:
    """
    Parse an eAIP ENR-5.3 document into raw records, all categories included.

    Both HTML tables are read in document order. Header rows have no ``td``
    cells and are skipped. A row with the wrong cell count, no tagged name or
    no lateral-limit text becomes a failure, never a guessed record.

    :param html: The eAIP ENR-5.3 HTML document.
    :return: ``(records, failures)`` in document order. A record has ``row``
        (1-based data-row number), ``row_id`` (str or None), ``name`` (str),
        ``category`` (str), ``boundary_text`` (str), ``limits`` (ENR-5.1
        ``{'upper', 'lower'}`` dicts with ``value``, ``uom``, ``code``,
        ``annotation`` and ``text``), ``remarks`` (str or None) and
        ``activation`` (list of printed activity texts). A failure has
        ``row``, ``row_id``, ``name`` and ``reason``.
    """
    soup = remove_noncurrent_amendments(
        BeautifulSoup(html, 'html.parser'))

    records = []
    failures = []
    row_number = 0
    previous = None
    for row in soup.find_all('tr'):
        cells = row.find_all('td', recursive=False)
        if not cells:
            continue
        row_number += 1
        row_id = row.get('row_id') or None
        name = (_field(cells[0], 'TAIRSPACE;TXT_NAME')
                if len(cells) == 5 else None)

        def failure(reason):
            return {
                'row': row_number,
                'row_id': row_id,
                'name': name or '',
                'reason': reason,
            }

        if len(cells) != 5:
            failures.append(failure(
                f'expected 5 cells, found {len(cells)}'))
            continue
        if not name:
            failures.append(failure('missing TXT_NAME'))
            continue

        category = _category(name, previous)
        if category is None:
            failures.append(failure('unrecognised category'))
            continue
        if category != 'exercise_area':
            previous = category

        boundary_text = _boundary_text(cells[0], '', name)
        if not boundary_text:
            failures.append(failure(
                'unrecognised lateral-limit wording'))
            continue

        records.append({
            'row': row_number,
            'row_id': row_id,
            'name': name,
            'category': category,
            'boundary_text': boundary_text,
            'limits': _limits(_limits_cell(cells)),
            'remarks': _text_or_none(cells[4]),
            'activation': _activation(cells),
        })

    return records, failures


def parse_enr53_geometry(record: typing.Mapping[str, typing.Any]
                         ) -> typing.Dict[str, typing.Any]:
    """
    Parse one charted record's lateral limits into geometry.

    Circles use the AD 2.17 wording (``A circle, <r> <unit> radius, centred
    at <DMS>``), including a trailing parenthetical site name. A polygon is
    either a plain printed vertex list or the same list behind the ``Area
    bounded by straight lines ...`` prefix. A same-extent reference is a
    failure: its target is on another page, so it is never guessed.

    :param record: A record from :func:`parse_enr53` (only ``boundary_text``
        is used).
    :return: Circle: ``{'shape': 'circle', 'centre': {'lat', 'lng'},
        'radius_nm', 'radius_printed', 'radius_unit', 'boundary'}``.
        Polygon: ``{'shape': 'polygon', 'points': [...]}``. Coordinates are
        WGS84 decimal degrees, ``radius_nm`` nautical miles and points are
        closed (first equals last).
    :raises BoundaryError: If the text does not fit either printed wording.
    """
    text = re.sub(r'\s+', ' ', record['boundary_text']).strip()
    if text.endswith('.'):
        text = text[:-1].rstrip()

    if text.startswith('A circle'):
        parsed = parse_ad2_boundary(text)
        circle = parsed.get('circle')
        if circle is None:
            raise BoundaryError(f'unrecognised circle: {text[:120]!r}')
        return {
            'shape': 'circle',
            'centre': circle['centre'],
            'radius_nm': circle['radius_nm'],
            'radius_printed': circle['printed_radius'],
            'radius_unit': circle['printed_unit'],
            'boundary': [dict(point) for point in parsed['points']],
        }

    prefix = _POLYGON_PREFIX_RE.match(text)
    if prefix is not None:
        text = text[prefix.end():]

    if _COORD_RE.match(text):
        return {'shape': 'polygon', 'points': parse_boundary(text)}

    raise BoundaryError(f'unrecognised geometry: {text[:120]!r}')

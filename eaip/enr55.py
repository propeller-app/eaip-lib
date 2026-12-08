"""Parse ENR 5.5 aerial sporting and recreational activities.

The page has one four-column table: designation/lateral limits, vertical
limits, operator, and remarks/activity times. Its rows mix every activity
type alphabetically, so the type is inferred from the designation with an
ordered keyword match. Point rows print one DMS coordinate; circle rows use
the same ``A circle, ...`` grammar as ENR-5.1.
"""

import re
import typing

from bs4 import BeautifulSoup

from eaip.amendments import remove_noncurrent_amendments
from eaip.airspace.boundary import (BoundaryError, _COORD_RE, _coordinate)
from eaip.enr21 import _text_with_breaks
from eaip.enr51 import (_activation, _field, _limits, _limits_cell,
                        parse_enr51_boundary)


# Ordered: HANGGLIDER must win over GLIDER, and TRAINING AERODROME over
# HELIPORT for designations such as CULTER HELIPAD TRAINING AERODROME.
_ACTIVITY_KEYWORDS = (
    ('HANGGLIDER', 'hangglider'),
    ('MICROLIGHT', 'microlight'),
    ('HOSPITAL HELICOPTER', 'hospital'),
    ('TRAINING AERODROME', 'training'),
    ('KITE FLYING', 'kite'),
    ('MODEL AIRCRAFT', 'model'),
    ('PARACHUTE', 'parachute'),
    ('ROCKET', 'rocket'),
    ('BALLOON', 'balloon'),
    ('UNUSUAL ACT', 'unusual'),
    ('HELIPORT', 'heliport'),
    ('GLIDER', 'glider'),
)

ACTIVITY_TYPES = tuple(value for _, value in _ACTIVITY_KEYWORDS)
"""The twelve inferred activity types, in matching order."""

_WINCH_SUFFIX_RE = re.compile(
    r'\((W|W\s+AND\s+T|W\s*&\s*T|T)\)\s*$', re.IGNORECASE)
_SITE_ELEVATION_RE = re.compile(
    r'Site elevation:\s*(\d+)\s*FT\s*AMSL', re.IGNORECASE)
_VFR_ID_RE = re.compile(r'VFR ID:\s*([A-Za-z0-9/]+)', re.IGNORECASE)
_HOURS_PREFIX = 'Hours:'


def _boundary_text(cell, name: str) -> str:
    """
    The lateral-limit text with the designation removed, otherwise as printed.
    """
    text = _text_with_breaks(cell)
    if text.startswith(name):
        text = text[len(name):]
    return re.sub(r'\s+', ' ', text).strip()


def _operator(cell) -> typing.Optional[str]:
    """Column 2 as visible text, or None when it is blank or ``-``."""
    text = _text_with_breaks(cell)
    return None if text in ('', '-') else text


def _hours(cell) -> typing.List[str]:
    """
    Plain ``Hours: ...`` lines in a remarks cell, in printed order.

    Activation spans are collected separately by ENR-5.1's ``_activation``;
    this only keeps the visible text that is not inside an activation span.
    """
    values = []
    for line in _text_with_breaks(cell).split('\n'):
        line = ' '.join(line.split())
        if line.startswith(_HOURS_PREFIX):
            values.append(line)
    return values


def parse_enr55(html: str) -> typing.Tuple[
        typing.List[typing.Dict[str, typing.Any]],
        typing.List[typing.Dict[str, typing.Any]]]:
    """
    Parse an eAIP ENR-5.5 document into raw records.

    Only rows with exactly four ``td`` cells and a visible ``TXT_NAME`` are
    records. Header rows (``th``) are skipped. Any other row is a failure, so
    a malformed row is never silently dropped.

    :param html: The eAIP ENR-5.5 HTML document.
    :return: ``(records, failures)`` in document order. A record has
        ``row_id`` (str or None), ``name`` (str), ``boundary_text`` (str, the
        lateral-limit text with the name removed), ``limits`` (ENR-5.1
        ``{'upper', 'lower'}`` dicts with ``value``, ``uom``, ``code``,
        ``annotation`` and ``text``), ``operator`` (str or None), ``remarks``
        (str or None), ``activation`` (list of printed activation texts),
        ``hours`` (list of plain ``Hours: ...`` lines) and ``activity_times``
        (``activation`` when present, else ``hours``). A failure has
        ``row_id``, ``name`` and ``reason``.
    """
    soup = remove_noncurrent_amendments(
        BeautifulSoup(html, 'html.parser'))
    records = []
    failures = []

    for row in soup.find_all('tr'):
        cells = row.find_all('td', recursive=False)
        if not cells:
            continue
        row_id = row.get('row_id') or None
        name = _field(cells[0], 'TAIRSPACE;TXT_NAME')
        if len(cells) != 4:
            failures.append({
                'row_id': row_id,
                'name': name or '',
                'reason': f'expected 4 cells, found {len(cells)}',
            })
            continue
        if not name:
            failures.append({
                'row_id': row_id,
                'name': '',
                'reason': 'missing TXT_NAME',
            })
            continue

        activation = _activation(cells)
        hours = _hours(cells[-1])
        records.append({
            'row_id': row_id,
            'name': name,
            'boundary_text': _boundary_text(cells[0], name),
            'limits': _limits(_limits_cell(cells)),
            'operator': _operator(cells[2]),
            'remarks': _field(cells[-1], 'TAIRSPACE;ANNOTATION') or None,
            'activation': activation,
            'hours': hours,
            'activity_times': activation if activation else hours,
        })

    return records, failures


def parse_enr55_geometry(record: typing.Mapping[str, typing.Any]
                         ) -> typing.Dict[str, typing.Any]:
    """
    Parse one raw record's lateral limits into geometry.

    A circle reuses the ENR-5.1 ``A circle, ...`` grammar; anything else must
    be one printed DMS point. No other shape occurs on this page.

    :param record: A record from :func:`parse_enr55`.
    :return: Point: ``{'shape': 'point', 'location': {'lat', 'lng'}}``.
        Circle: ``{'shape': 'circle', 'centre', 'radius_nm',
        'radius_printed', 'radius_unit', 'boundary'}``.
    :raises BoundaryError: If the text is not a point or supported circle.
    """
    text = record['boundary_text']
    if text.startswith('A circle,'):
        parsed = parse_enr51_boundary(text)
        circle = parsed['circle']
        return {
            'shape': 'circle',
            'centre': circle['centre'],
            'radius_nm': circle['radius_nm'],
            'radius_printed': circle['printed_radius'],
            'radius_unit': circle['printed_unit'],
            'boundary': [dict(point) for point in parsed['points']],
        }

    match = _COORD_RE.match(text)
    if match is None:
        raise BoundaryError(f'unparsed point: {text[:120]!r}')
    return {'shape': 'point', 'location': _coordinate(match.groups())}


def activity_type(name: str) -> typing.Optional[str]:
    """
    Infer the activity type from a designation, or None when no keyword fits.
    """
    upper = (name or '').upper()
    for keyword, value in _ACTIVITY_KEYWORDS:
        if keyword in upper:
            return value
    return None


def _winch_flags(name: str) -> typing.Tuple[bool, bool]:
    """
    ``(winch, aerotow)`` from a trailing ``(W)``, ``(T)``, ``(W AND T)`` or
    ``(W & T)`` designation suffix. The page prints no legend; the flags are
    the conventional reading of the letters.
    """
    match = _WINCH_SUFFIX_RE.search(name or '')
    if match is None:
        return False, False
    suffix = match.group(1).upper()
    return (bool(re.search(r'\bW\b', suffix)),
            bool(re.search(r'\bT\b', suffix)))


def _winch_max_altitude(upper: typing.Optional[typing.Mapping[str, typing.Any]],
                        winch: bool) -> typing.Optional[int]:
    """
    The upper limit in feet AGL for a winch site, else None.
    """
    if not winch or not upper:
        return None
    if ((upper.get('uom') or '').upper() != 'FT'
            or (upper.get('code') or '').upper() != 'AGL'):
        return None
    value = str(upper.get('value') or '').strip()
    if re.fullmatch(r'\d+', value) is None:
        return None
    return int(value)


def _site_elevation(remarks: typing.Optional[str]) -> typing.Optional[int]:
    """The printed ``Site elevation: NNN FT AMSL`` in feet, or None."""
    if not remarks:
        return None
    match = _SITE_ELEVATION_RE.search(remarks)
    return int(match.group(1)) if match is not None else None


def _vfr_id(remarks: typing.Optional[str]) -> typing.Optional[str]:
    """The printed ``VFR ID: X`` value, or None."""
    if not remarks:
        return None
    match = _VFR_ID_RE.search(remarks)
    return match.group(1) if match is not None else None


def parse_enr55_types(
        records: typing.Iterable[typing.Mapping[str, typing.Any]]
) -> typing.List[typing.Dict[str, typing.Any]]:
    """
    Add the inferred activity type and derived flags to raw records.

    Every input record is copied and returned in the same order. Added keys
    are ``activity_type`` (one of :data:`ACTIVITY_TYPES` or None), ``winch``,
    ``aerotow``, ``winch_max_altitude_ft_agl`` (int only when winch-marked and
    the upper limit is number + FT + AGL), ``site_elevation_ft`` (int from
    ``Site elevation: NNN FT AMSL``, else None) and ``vfr_id`` (str or None).

    :param records: Records from :func:`parse_enr55`.
    :return: New record dicts with the derived fields added.
    """
    result = []
    for record in records:
        enriched = dict(record)
        name = record['name']
        winch, aerotow = _winch_flags(name)
        upper = (record.get('limits') or {}).get('upper')
        enriched.update({
            'activity_type': activity_type(name),
            'winch': winch,
            'aerotow': aerotow,
            'winch_max_altitude_ft_agl': _winch_max_altitude(upper, winch),
            'site_elevation_ft': _site_elevation(record.get('remarks')),
            'vfr_id': _vfr_id(record.get('remarks')),
        })
        result.append(enriched)
    return result

"""Parse ENR 5.6 bird migration and sensitive-fauna areas.

The page's first table has three columns: identification/name with lateral
limits in one cell, a combined upper/lower vertical limit, and remarks. The
name and geometry are separated only by the geometry's opening words, and the
page prints two circle/polygon wordings with occasional missing spaces. The
second table is the pigeon-release airport list and is not a record table, so
this parser ignores it.
"""

import re
import typing

from bs4 import BeautifulSoup

from eaip.amendments import remove_noncurrent_amendments
from eaip.airspace.boundary import (BoundaryError, _COORD, _coordinate,
                                    circle_points, parse_boundary)
from eaip.enr21 import _text_with_breaks


_GEOMETRY_START_RE = re.compile(r'(?:A\s+circle\b|Area\s+bounded\b)',
                                re.IGNORECASE)
_CIRCLE_RE = re.compile(
    r'^A\s+circle\s*,?\s*(?P<radius>\d+(?:\.\d+)?)\s*'
    r'(?P<unit>NM|M)\s*,?\s*radius\s*,?\s*'
    r'cent(?:red|ered)\s+(?:on|at)\s+' + _COORD + r'(?:\s+.*)?$',
    re.IGNORECASE)
_POLYGON_PREFIX_RE = re.compile(
    r'^\s*Area\s+bounded\s+by\s+straight\s+lines\s+joining\s+successively\s+'
    r'the\s+following\s+points\s*:\s*',
    re.IGNORECASE)
_LIMITS_RE = re.compile(
    r'^(?P<value>\d+)\s*(?P<uom>FT|FL)\s*'
    r'(?P<code>ALT|AGL|AMSL)?\s*(?P<lower>SFC|UNL|-)$',
    re.IGNORECASE)
_NM_METRES = 1852.0


def _text_or_none(cell) -> typing.Optional[str]:
    """Visible cell text, or None when it is blank or a printed ``-``."""
    text = _text_with_breaks(cell)
    return None if text in ('', '-') else text


def _split_name_geometry(text: str) -> typing.Tuple[str, str]:
    """
    Split the first cell into name and lateral-limit text.

    The opening ``A circle`` or ``Area bounded`` is the only delimiter; it is
    found by word, so a missing space after the name (``Stert FlatsArea ...``)
    is still split correctly.
    """
    match = _GEOMETRY_START_RE.search(text)
    if match is None:
        name = text.split('\n', 1)[0].strip()
        return name, ''
    return text[:match.start()].strip(), text[match.start():].strip()


def _limit(value: typing.Optional[str], uom: typing.Optional[str],
           code: typing.Optional[str], text: str) -> dict:
    """One vertical limit in the ENR-5.1/aerial_sites.json shape."""
    return {
        'value': value,
        'uom': uom,
        'code': code,
        'annotation': None,
        'text': text,
    }


def _parse_limits(text: str) -> typing.Dict[str, dict]:
    """
    Parse the combined vertical-limit cell.

    The page prints the upper limit and lower limit in one cell with no
    labels, for example ``2000 FT ALT SFC``. A missing space between the
    upper code and ``SFC`` (``1500 FT ALTSFC``) is accepted. An unrecognised
    cell raises instead of guessing a limit.
    """
    collapsed = re.sub(r'\s+', ' ', text).strip()
    match = _LIMITS_RE.match(collapsed)
    if match is None:
        raise ValueError(f'unrecognised vertical limits: {text!r}')
    value = match.group('value')
    uom = match.group('uom').upper()
    code = match.group('code')
    code = code.upper() if code else None
    lower = match.group('lower').upper()
    upper_text = f'{value} {uom}' + (f' {code}' if code else '')
    return {
        'upper': _limit(value, uom, code, upper_text),
        'lower': _limit(None, None, None, lower),
    }


def parse_enr56(html: str) -> typing.Tuple[
        typing.List[typing.Dict[str, typing.Any]],
        typing.List[typing.Dict[str, typing.Any]]]:
    """
    Parse an eAIP ENR-5.6 document into raw bird-area records.

    Only the first table is read; the second table is the pigeon-release
    airport list and is skipped entirely. A row that cannot be split, has the
    wrong cell count or has unrecognised vertical limits becomes a failure,
    never a guessed record.

    :param html: The eAIP ENR-5.6 HTML document.
    :return: ``(records, failures)`` in document order. A record has ``row``
        (1-based data-row number), ``row_id`` (str or None), ``name`` (str),
        ``boundary_text`` (str), ``limits`` (``{'upper', 'lower'}`` dicts with
        ``value``, ``uom``, ``code``, ``annotation`` and ``text``) and
        ``remarks`` (str or None). A failure has ``row``, ``row_id``, ``name``
        and ``reason``.
    """
    soup = remove_noncurrent_amendments(
        BeautifulSoup(html, 'html.parser'))
    tables = soup.find_all('table')
    if not tables:
        return [], []

    records = []
    failures = []
    row_number = 0
    for row in tables[0].find_all('tr'):
        cells = row.find_all('td', recursive=False)
        if not cells:
            continue
        row_number += 1
        row_id = row.get('row_id') or None
        name, boundary_text = _split_name_geometry(
            _text_with_breaks(cells[0]))

        def failure(reason):
            return {
                'row': row_number,
                'row_id': row_id,
                'name': name,
                'reason': reason,
            }

        if len(cells) != 3:
            failures.append(failure(
                f'expected 3 cells, found {len(cells)}'))
            continue
        if not name:
            failures.append(failure('missing name'))
            continue
        if not boundary_text:
            failures.append(failure(
                'unrecognised lateral-limit wording'))
            continue

        try:
            limits = _parse_limits(_text_with_breaks(cells[1]))
        except ValueError as error:
            failures.append(failure(str(error)))
            continue

        records.append({
            'row': row_number,
            'row_id': row_id,
            'name': name,
            'boundary_text': boundary_text,
            'limits': limits,
            'remarks': _text_or_none(cells[2]),
        })

    return records, failures


def _close_polygon(text: str) -> str:
    """
    Repeat the first printed vertex when the last vertex is different.

    The page prints its polygons closed today, but closing an explicitly
    listed straight-line boundary adds no new vertex and is not a guess.
    """
    matches = list(re.finditer(_COORD, text))
    if len(matches) < 3:
        return text
    first = _coordinate(matches[0].groups())
    last = _coordinate(matches[-1].groups())
    if (first['lat'] == last['lat'] and first['lng'] == last['lng']):
        return text
    tail = text[matches[-1].end():].strip()
    if tail not in ('', '.'):
        return text
    return (text[:matches[-1].end()].rstrip('. ')
            + ' - ' + matches[0].group(0))


def parse_enr56_geometry(record: typing.Mapping[str, typing.Any]
                         ) -> typing.Dict[str, typing.Any]:
    """
    Parse one raw record's lateral limits into geometry.

    :param record: A record from :func:`parse_enr56` (only ``boundary_text``
        is used).
    :return: Circle: ``{'shape': 'circle', 'centre': {'lat', 'lng'},
        'radius_nm', 'radius_printed', 'radius_unit', 'boundary'}``.
        Polygon: ``{'shape': 'polygon', 'points': [...]}``. Points are WGS84
        decimal degrees and closed (first equals last).
    :raises BoundaryError: If the text does not fit either printed wording.
    """
    text = re.sub(r'\s+', ' ', record['boundary_text']).strip()
    if text.endswith('.'):
        text = text[:-1].rstrip()

    circle = _CIRCLE_RE.match(text)
    if circle is not None:
        printed_radius = circle.group('radius')
        printed_unit = circle.group('unit').upper()
        radius = float(printed_radius)
        radius_nm = (radius if printed_unit == 'NM'
                     else radius / _NM_METRES)
        centre = _coordinate(circle.groups(), 2)
        return {
            'shape': 'circle',
            'centre': centre,
            'radius_nm': radius_nm,
            'radius_printed': printed_radius,
            'radius_unit': printed_unit,
            'boundary': circle_points(centre, radius_nm),
        }

    if _GEOMETRY_START_RE.match(text):
        prefix = _POLYGON_PREFIX_RE.match(text)
        if prefix is None:
            raise BoundaryError(
                f'unrecognised polygon wording: {text[:120]!r}')
        return {
            'shape': 'polygon',
            'points': parse_boundary(_close_polygon(text[prefix.end():])),
        }

    raise BoundaryError(f'unrecognised geometry: {text[:120]!r}')

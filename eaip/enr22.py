"""Parse ENR 2.2 paragraph 2.4, MATZ participating aerodromes.

The page prints one table: designation and mid-point of the longest runway,
AD elevation, core radius/limits, two stubs, controlling unit and frequency,
hours and remarks. Values are kept as printed; no geometry is invented and
the stub headings are the printed ``°T to AD`` values.
"""

import re
import typing

from bs4 import BeautifulSoup

from eaip.amendments import remove_noncurrent_amendments
from eaip.enr21 import _text_with_breaks
from eaip.enr41 import _parse_coordinate


_SECTION_ID = 'ENR-2.2.2.4'
_SECTION_NUMBER = '2.4'
_SECTION_TITLE = 'MATZ Participating Aerodromes'
_HEADERS = (
    'MATZ Designation',
    'AD Elevation',
    'MATZ Core Radius/Limits',
    '1st Stub',
    '2nd Stub',
    'Controlling',
    'Hours of applicability',
    'Remarks',
)
_MISSING = frozenset(('', '-', '–', '—'))
_SEE_REMARK = 'see remark'
_COORD_RE = re.compile(
    r'(?P<lat>\d{6}(?:\.\d+)?[NS])\s+'
    r'(?P<lng>\d{7}(?:\.\d+)?[EW])')
_CORE_RE = re.compile(
    r'Radius:\s*(?P<radius>\d+(?:\.\d+)?)\s*NM\s*'
    r'Upper\s+Limit:\s*(?P<upper>.*?)\s*'
    r'Lower\s+Limit:\s*(?P<lower>.*)',
    re.IGNORECASE | re.DOTALL)
_STUB_RE = re.compile(
    r'^(?P<heading>\d{2,3})\s*(?P<distance>\d+(?:\.\d+)?)\s*NM\s*'
    r'Upper\s+Limit:\s*(?P<upper>.*?)\s*'
    r'Lower\s+Limit:\s*(?P<lower>.*)$',
    re.IGNORECASE | re.DOTALL)
_SEE_REMARK_RE = re.compile(r'\s*See\s+Remark\s*$', re.IGNORECASE)
_FREQUENCY_RE = re.compile(r'\b\d{3}\.\d{3}\b')
_NON_STANDARD_RE = re.compile(r'non-standard', re.IGNORECASE)


def _normalise(text: str) -> str:
    """Collapse whitespace runs and strip the ends."""
    return ' '.join(str(text or '').split())


def _number(text: str) -> typing.Union[int, float]:
    """A printed number as an int when integral, else a float."""
    value = float(text)
    return int(value) if value.is_integer() else value


def _strip_see_remark(text: str) -> str:
    """Remove a trailing ``See Remark`` reference from a limit value."""
    return _SEE_REMARK_RE.sub('', text).strip()


def _matz_section(soup: BeautifulSoup):
    """The ENR-2.2 paragraph 2.4 ``div``."""
    section = soup.find(id=_SECTION_ID)
    if section is not None:
        return section

    matches = []
    for div in soup.find_all('div'):
        number = div.find('span', class_='Numbering', recursive=False)
        if number is None:
            continue
        if _normalise(number.get_text(' ', strip=True)) != _SECTION_NUMBER:
            continue
        if (_SECTION_TITLE.lower()
                in _normalise(div.get_text(' ', strip=True)).lower()):
            matches.append(div)

    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise ValueError(
            f'ENR 2.2 paragraph {_SECTION_NUMBER} is ambiguous: '
            f'{len(matches)} matches')
    raise ValueError(f'ENR 2.2 paragraph {_SECTION_NUMBER} not found')


def _failure(row: int, name: str, reason: str, source: str) -> dict:
    """One row failure retained in ``matz_failures.json``."""
    return {
        'row': row,
        'name': name,
        'reason': reason,
        'source': _normalise(source),
    }


def _name_and_centre(text: str) -> typing.Tuple[str, typing.Any]:
    """
    The printed name and WGS84 decimal-degree centre.

    A cell without a coordinate keeps its text as the centre instead of
    guessing one; the caller records that as a failure.
    """
    match = _COORD_RE.search(text)
    if match is None:
        return _normalise(text.split('\n')[0]), _normalise(text)
    name = text[:match.start()].strip()
    lat, lng = _parse_coordinate(match.group(0), label=name or 'MATZ')
    return _normalise(name), {'lat': lat, 'lng': lng}


def _core(text: str, row: int, name: str, failures: list) -> dict:
    """
    Core radius and limits. Unparseable text is kept as the source text.
    """
    match = _CORE_RE.search(text)
    if match is not None:
        return {
            'radius_nm': _number(match.group('radius')),
            'upper_limit': _normalise(match.group('upper')),
            'lower_limit': _strip_see_remark(match.group('lower')),
        }
    if _normalise(text).lower() == _SEE_REMARK:
        # A non-standard shape (Warton) defers its dimensions to Remarks.
        return {
            'radius_nm': _normalise(text),
            'upper_limit': _normalise(text),
            'lower_limit': _normalise(text),
        }
    failures.append(_failure(row, name, 'unparseable core radius/limits', text))
    return {
        'radius_nm': _normalise(text),
        'upper_limit': _normalise(text),
        'lower_limit': _normalise(text),
    }


def _stub(text: str, row: int, name: str, label: str,
          failures: list) -> typing.Optional[dict]:
    """
    One printed stub, or ``None`` for a dash or a ``See Remark`` reference.
    """
    value = _normalise(text)
    if value.lower() in _MISSING or value.lower() == _SEE_REMARK:
        return None

    match = _STUB_RE.match(value)
    if match is None:
        failures.append(_failure(row, name, f'unparseable {label}', text))
        return None
    return {
        'heading_true': int(match.group('heading')),
        'distance_nm': _number(match.group('distance')),
        'upper_limit': _normalise(match.group('upper')),
        'lower_limit': _strip_see_remark(match.group('lower')),
    }


def _control(cell, row: int, name: str,
             failures: list) -> typing.Tuple[
                 typing.Optional[str], typing.Optional[str], typing.List[str]]:
    """
    Controlling aerodrome, callsign and every printed frequency in the cell.
    """
    paragraphs = []
    for paragraph in cell.find_all('p') or [cell]:
        text = _normalise(_text_with_breaks(paragraph))
        if text:
            paragraphs.append(text)

    frequency_index = None
    for index, text in enumerate(paragraphs):
        if _FREQUENCY_RE.search(text):
            frequency_index = index
            break

    frequencies = _FREQUENCY_RE.findall(' '.join(paragraphs))
    if not frequencies:
        failures.append(_failure(
            row, name, 'missing frequency',
            cell.get_text(' ', strip=True)))

    controlling_unit = paragraphs[0] if paragraphs else None
    callsign = None
    if frequency_index is not None and frequency_index > 1:
        callsign = ' '.join(paragraphs[1:frequency_index])
    return controlling_unit, callsign, frequencies


def parse_enr22(html: str) -> typing.Tuple[
        typing.List[dict], typing.List[dict]]:
    """
    Parse ENR 2.2 paragraph 2.4 (MATZ participating aerodromes).

    One record is returned per table row, in page order. Distances are
    nautical miles, elevations are feet AMSL and coordinates are WGS84
    decimal degrees. Limits stay as printed (for example ``3283 FT ALT``);
    there is no AGL conversion and no polygon. Stub headings are the printed
    ``°T to AD`` values, integers.

    A row with the wrong cell count, or a field that cannot be parsed, is
    reported in the failure list and is not silently dropped. A value that
    cannot be parsed is kept as its source text. Warton's core prints
    ``See Remark`` and both its stubs are ``None``; that is a non-standard
    shape, not a dropped row.

    :param html: The eAIP ENR 2.2 HTML document.
    :return: ``(records, failures)``.
    :raises ValueError: If the paragraph, its single table or the expected
        eight-column header is missing.
    """
    soup = remove_noncurrent_amendments(
        BeautifulSoup(html, 'html.parser'))
    section = _matz_section(soup)

    tables = section.find_all('table')
    if len(tables) != 1:
        raise ValueError(
            f'ENR 2.2 paragraph {_SECTION_NUMBER}: expected one table, '
            f'found {len(tables)}')
    table = tables[0]
    rows = table.find_all('tr')
    if not rows:
        raise ValueError(
            f'ENR 2.2 paragraph {_SECTION_NUMBER}: table has no rows')

    header = rows[0].find_all(['th', 'td'], recursive=False)
    if len(header) != len(_HEADERS):
        raise ValueError(
            f'ENR 2.2 paragraph {_SECTION_NUMBER} header: expected '
            f'{len(_HEADERS)} columns, found {len(header)}')
    labels = [_normalise(_text_with_breaks(cell)) for cell in header]
    for label, expected in zip(labels, _HEADERS):
        if not label.startswith(expected):
            raise ValueError(
                f'ENR 2.2 paragraph {_SECTION_NUMBER} header: expected '
                f'{expected!r}, found {label!r}')

    records = []
    failures = []
    for row_number, row in enumerate(rows, start=1):
        cells = row.find_all(['td', 'th'], recursive=False)
        if not cells:
            continue
        if all(cell.name == 'th' for cell in cells):
            continue
        texts = [_normalise(_text_with_breaks(cell)) for cell in cells]
        if all(re.fullmatch(r'\d', text) for text in texts):
            # The page prints a 1..8 column-number row under the header.
            continue

        if len(cells) != len(_HEADERS):
            name = texts[0] if texts else ''
            failures.append(_failure(
                row_number, name,
                f'expected {len(_HEADERS)} columns, found {len(cells)}',
                ' | '.join(texts)))
            continue

        name, centre = _name_and_centre(_text_with_breaks(cells[0]))
        if not isinstance(centre, dict):
            failures.append(_failure(
                row_number, name, 'unparseable centre coordinate',
                _text_with_breaks(cells[0])))

        elevation_text = texts[1]
        if re.fullmatch(r'\d+', elevation_text):
            elevation = int(elevation_text)
        else:
            elevation = elevation_text
            failures.append(_failure(
                row_number, name, 'unparseable elevation', elevation_text))

        core = _core(_text_with_breaks(cells[2]), row_number, name, failures)
        stub_1 = _stub(_text_with_breaks(cells[3]), row_number, name,
                       '1st stub', failures)
        stub_2 = _stub(_text_with_breaks(cells[4]), row_number, name,
                       '2nd stub', failures)
        controlling_unit, callsign, frequencies = _control(
            cells[5], row_number, name, failures)

        hours = _normalise(_text_with_breaks(cells[6]))
        remarks = _normalise(_text_with_breaks(cells[7]))
        if hours.lower() in _MISSING:
            hours = None
        if remarks.lower() in _MISSING:
            remarks = None
        non_standard = bool(
            remarks and _NON_STANDARD_RE.search(remarks) is not None)

        records.append({
            'name': name,
            'icao': None,
            'centre': centre,
            'elevation_ft': elevation,
            'radius_nm': core['radius_nm'],
            'upper_limit': core['upper_limit'],
            'lower_limit': core['lower_limit'],
            'stub_1': stub_1,
            'stub_2': stub_2,
            'controlling_unit': controlling_unit,
            'callsign': callsign,
            'frequencies': frequencies,
            'hours': hours,
            'remarks': remarks,
            'non_standard': non_standard,
            'non_standard_source': remarks if non_standard else None,
        })

    return records, failures


def _normalise_name(name: str) -> str:
    """Case- and spacing-insensitive name for exact matching only."""
    return _normalise(name).casefold()


def _codes(value: typing.Any) -> typing.List[str]:
    """Non-empty ICAO-like strings from one exported name record."""
    codes = []
    for key in ('id', 'icao'):
        code = value.get(key) if isinstance(value, dict) else None
        if isinstance(code, str) and code.strip():
            codes.append(code.strip().upper())
    return codes


def match_icao(name: str,
               airfields: typing.Iterable[dict] = (),
               vfr_sites: typing.Iterable[dict] = ()) -> typing.Optional[str]:
    """
    Return the ICAO code for an exact normalised name match, else ``None``.

    Only case and spacing are normalised. There is no fuzzy matching and no
    alias table. Every matching record in ``airfields`` and ``vfr_sites``
    contributes its non-empty ``id`` and ``icao`` values. A name with no
    code, or with conflicting codes, returns ``None``.
    """
    target = _normalise_name(name)
    codes = set()
    for record in airfields:
        if isinstance(record, dict) and _normalise_name(record.get('name', '')) == target:
            codes.update(_codes(record))
    for record in vfr_sites:
        if isinstance(record, dict) and _normalise_name(record.get('name', '')) == target:
            codes.update(_codes(record))
    return codes.pop() if len(codes) == 1 else None

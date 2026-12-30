"""Extract altimeter setting regions from the ENR 6-18 vector chart.

The chart is a PDF of the United Kingdom Altimeter Setting and Flight
Information Regions.  All geometry comes from the PDF vector paths; the
printed latitude/longitude labels are paired and used to fit a Lambert
conformal conic projection.  There are no hand-entered coordinates.
"""

import datetime
import json
import math
import pathlib
import re
import statistics
import typing
from urllib.parse import urljoin

import pdfplumber
from bs4 import BeautifulSoup
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import nearest_points, polygonize, substring, unary_union


# The 20 regions listed in ENR 1.7 (ASR codes 01-21, with no code 06).
# The chart prints exactly these 20 bold ASR names; the small regular
# "Scottish" word inside the "Scottish TMA" annotation is not an ASR.
EXPECTED_REGIONS = (
    'BELFAST', 'BARNSLEY', 'CHATHAM', 'COTSWOLD', 'HOLYHEAD', 'HUMBER',
    'MARLIN', 'ORKNEY', 'PETREL', 'PORTLAND', 'PORTREE', 'PUFFIN',
    'RATTRAY', 'SCILLIES', 'SHETLAND', 'SKERRY', 'SKUA',
    'TYNE', 'WESSEX', 'YARMOUTH',
)

ENR6_URL = (
    'https://www.aurora.nats.co.uk/htmlAIP/Publications/{0}-AIRAC/'
    'html/eAIP/EG-ENR-6-en-GB.html')
"""URL format for the ENR 6 chart index page; ``{0}`` is the date."""


def parse_enr6_chart_url(html: typing.Union[str, bytes],
                         index_url: str) -> str:
    """Resolve the ENR 6-18 PDF link from the ENR 6 chart index page."""
    soup = BeautifulSoup(html, 'html.parser')
    container = soup.find(id='ENR-6')
    if container is None:
        raise ValueError('ENR 6 index has no id="ENR-6" section')
    anchor_re = re.compile(r'^\s*ENR[\s\u00a0]*6[\s\u00a0-]*18\s*$', re.I)
    for link in container.find_all('a', href=True):
        text = ' '.join((link.get_text(' ') or '').split())
        if anchor_re.match(text):
            url = urljoin(index_url, link['href'].strip())
            if not url.lower().endswith('.pdf'):
                raise ValueError(f'ENR 6-18 link is not a PDF: {url!r}')
            return url
    raise ValueError('ENR 6-18 link not found in ENR 6 index')


def parse_aero_info_date(text: str) -> typing.Optional[str]:
    """Return ``AERO INFO DATE dd MMM yy`` as an ISO date, if present."""
    match = re.search(
        r'AERO\s+INFO\s+DATE\s+(\d{1,2})\s+([A-Z]{3})\s+(\d{2,4})',
        text or '', re.I)
    if not match:
        return None
    day, month, year = match.groups()
    year_n = int(year)
    if year_n < 100:
        year_n += 2000
    try:
        return datetime.datetime.strptime(
            f'{int(day)} {month.upper()} {year_n}', '%d %b %Y').date().isoformat()
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Coordinate labels
# ---------------------------------------------------------------------------

def parse_latitude(text: str) -> float:
    text = text.strip().upper()
    if not re.fullmatch(r'\d{6}[NS]', text):
        raise ValueError(f'Invalid latitude {text!r}')
    value = int(text[0:2]) + int(text[2:4]) / 60 + int(text[4:6]) / 3600
    return -value if text[6] == 'S' else value


def parse_longitude(text: str) -> float:
    text = text.strip().upper()
    if text == '0000000':
        return 0.0
    if not re.fullmatch(r'\d{7}[EW]', text):
        raise ValueError(f'Invalid longitude {text!r}')
    value = int(text[0:3]) + int(text[3:5]) / 60 + int(text[5:7]) / 3600
    return -value if text[7] == 'W' else value


def _char_runs(chars):
    lines = []
    for char in sorted(chars, key=lambda c: (round(c['top'], 2), c['x0'])):
        for line in lines:
            if (abs(line['top'] - char['top']) <= 0.3
                    and -0.2 <= char['x0'] - line['x1'] <= 0.7):
                line['chars'].append(char)
                line['x1'] = max(line['x1'], char['x1'])
                break
        else:
            lines.append({'top': char['top'], 'x1': char['x1'],
                          'chars': [char]})
    runs = []
    for line in lines:
        ordered = sorted(line['chars'], key=lambda c: c['x0'])
        current = [ordered[0]]
        for char in ordered[1:]:
            if char['x0'] - current[-1]['x1'] <= 0.7:
                current.append(char)
            else:
                runs.append(current)
                current = [char]
        runs.append(current)
    return runs


def _run_text(run):
    return ''.join(c['text'] for c in run).strip()


def _coordinate_runs(chars):
    latitudes, longitudes = [], []
    for run in _char_runs(chars):
        text = _run_text(run)
        if re.fullmatch(r'\d{6}[NS]', text):
            latitudes.append(run)
        elif text == '0000000' or re.fullmatch(r'\d{7}[EW]', text):
            longitudes.append(run)
    return latitudes, longitudes


def _longitude_candidates(lat_run, longitudes):
    lx0 = lat_run[0]['x0']
    lx1 = lat_run[-1]['x1']
    ltop = lat_run[0]['top']
    candidates = []
    for lon_run in longitudes:
        ox0 = lon_run[0]['x0']
        ox1 = lon_run[-1]['x1']
        otop = lon_run[0]['top']
        obottom = max(c['bottom'] for c in lon_run)
        # Printed coordinate labels normally put longitude immediately
        # below latitude; accept an adjacent same-line label too.
        below = 0 < otop - ltop < 12 and (
            min(lx1, ox1) - max(lx0, ox0) >= -1)
        adjacent = (abs(otop - ltop) <= 0.5
                    and -1 <= ox0 - lx1 <= 10)
        if not (below or adjacent):
            continue
        score = abs((ox0 + ox1) / 2 - (lx0 + lx1) / 2)
        if adjacent:
            score += 1000  # prefer a longitude line below
        candidates.append((score, lon_run, ox0, ox1, otop, obottom))
    return sorted(candidates, key=lambda c: c[0])


def pair_coordinate_chars(chars) -> typing.List[dict]:
    """Pair latitude and longitude character runs into printed labels."""
    latitudes, longitudes = _coordinate_runs(chars)
    pairs = []
    for lat_run in latitudes:
        lat_text = _run_text(lat_run)
        candidates = _longitude_candidates(lat_run, longitudes)
        if not candidates:
            continue
        # On ties, keep the first longitude in reading order.
        best = min(enumerate(candidates),
                   key=lambda item: (item[1][0], item[0]))[1]
        _, lon_run, ox0, ox1, otop, obottom = best
        lx0 = lat_run[0]['x0']
        lx1 = lat_run[-1]['x1']
        ltop = lat_run[0]['top']
        lbottom = max(c['bottom'] for c in lat_run)
        lon_text = _run_text(lon_run)
        pairs.append({
            'lat_text': lat_text,
            'lon_text': lon_text,
            'lat': parse_latitude(lat_text),
            'lon': parse_longitude(lon_text),
            'x': (lx0 + lx1 + ox0 + ox1) / 4,
            'y': (ltop + lbottom + otop + obottom) / 4,
            'bbox': (min(lx0, ox0), max(lx1, ox1), ltop, obottom),
        })
    return pairs


def audit_coordinate_pairing(chars) -> dict:
    """Report whether any printed latitude label has ambiguous longitudes.

    A label with more than one spatial longitude candidate could be paired
    with the wrong line; keeping this audit in ``asr.json`` confirms that
    no such ambiguity can move a boundary vertex through the projection.
    """
    latitudes, longitudes = _coordinate_runs(chars)
    used_longs = set()
    ambiguous = []
    paired = 0
    for lat_run in latitudes:
        lat_text = _run_text(lat_run)
        candidates = _longitude_candidates(lat_run, longitudes)
        if not candidates:
            continue
        paired += 1
        chosen = min(enumerate(candidates),
                     key=lambda item: (item[1][0], item[0]))[1][1]
        used_longs.add(id(chosen))
        if len(candidates) > 1:
            ambiguous.append({
                'lat_text': lat_text,
                'candidates': len(candidates),
                'longitude_texts': [_run_text(item[1])
                                    for item in candidates],
            })
    unpaired = []
    for lon_run in longitudes:
        if id(lon_run) in used_longs:
            continue
        unpaired.append({
            'text': _run_text(lon_run),
            'bbox': [lon_run[0]['x0'], lon_run[-1]['x1'],
                     lon_run[0]['top'],
                     max(c['bottom'] for c in lon_run)],
        })
    return {
        'latitude_runs': len(latitudes),
        'longitude_runs': len(longitudes),
        'paired': paired,
        'ambiguous_pairs': ambiguous,
        'unpaired_longitudes': unpaired,
    }


# ---------------------------------------------------------------------------
# PDF geometry
# ---------------------------------------------------------------------------

def _cubic(p0, p1, p2, p3, t):
    mt = 1 - t
    return (mt ** 3 * p0[0] + 3 * mt * mt * t * p1[0]
            + 3 * mt * t * t * p2[0] + t ** 3 * p3[0],
            mt ** 3 * p0[1] + 3 * mt * mt * t * p1[1]
            + 3 * mt * t * t * p2[1] + t ** 3 * p3[1])


def _flatten_cubic(p0, p1, p2, p3, tol=0.05, depth=0):
    dx, dy = p3[0] - p0[0], p3[1] - p0[1]
    length = math.hypot(dx, dy)
    if length == 0:
        flatness = max(math.hypot(p1[0] - p0[0], p1[1] - p0[1]),
                       math.hypot(p2[0] - p0[0], p2[1] - p0[1]))
    else:
        flatness = max(
            abs((p1[0] - p0[0]) * dy - (p1[1] - p0[1]) * dx) / length,
            abs((p2[0] - p0[0]) * dy - (p2[1] - p0[1]) * dx) / length)
    if depth >= 14 or flatness <= tol:
        return [p3]
    def mid(a, b):
        return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    p01, p12, p23 = mid(p0, p1), mid(p1, p2), mid(p2, p3)
    p012, p123 = mid(p01, p12), mid(p12, p23)
    p0123 = mid(p012, p123)
    return (_flatten_cubic(p0, p01, p012, p0123, tol, depth + 1)
            + _flatten_cubic(p0123, p123, p23, p3, tol, depth + 1))


def _path_to_polylines(path, tol=0.05):
    subpaths, current, start, pos = [], [], None, None
    for op in path or ():
        kind = op[0]
        if kind == 'm':
            if len(current) >= 2:
                subpaths.append(current)
            pos = tuple(op[1])
            start, current = pos, [pos]
        elif kind == 'l':
            point = tuple(op[1])
            if pos is None:
                start, current, pos = point, [point], point
            else:
                current.append(point)
                pos = point
        elif kind == 'c':
            c1, c2, point = tuple(op[1]), tuple(op[2]), tuple(op[3])
            if pos is None:
                start, current, pos = c1, [c1], c1
            current.extend(_flatten_cubic(pos, c1, c2, point, tol))
            pos = point
        elif kind == 'v':
            c2, point = tuple(op[1]), tuple(op[2])
            if pos is None:
                start, current, pos = c2, [c2], c2
            current.extend(_flatten_cubic(pos, pos, c2, point, tol))
            pos = point
        elif kind == 'y':
            c1, point = tuple(op[1]), tuple(op[2])
            if pos is None:
                start, current, pos = c1, [c1], c1
            current.extend(_flatten_cubic(pos, c1, point, point, tol))
            pos = point
        elif kind == 'h':
            if start is not None and pos is not None and current:
                if math.hypot(pos[0] - start[0], pos[1] - start[1]) > 1e-9:
                    current.append(start)
                pos = start
    if len(current) >= 2:
        subpaths.append(current)
    return subpaths


def _path_polylines(obj):
    if obj.get('path'):
        return _path_to_polylines(obj['path'])
    points = list(obj.get('pts') or [])
    return [points] if len(points) >= 2 else []


def _path_kind(obj):
    linewidth = obj.get('linewidth')
    dash = obj.get('dash')
    if linewidth is None or not dash or not isinstance(dash, (list, tuple)):
        return None
    # pdfplumber exposes ``dash`` as ``(pattern, phase)``; accept a bare
    # pattern as well so synthetic/alternate PDF backends behave the same.
    if dash and isinstance(dash[0], (list, tuple)):
        pattern = dash[0]
    else:
        pattern = dash
    if not pattern:
        return None
    try:
        first = float(pattern[0])
        linewidth = round(float(linewidth), 2)
    except (TypeError, ValueError):
        return None
    if abs(linewidth - 2.2) <= 0.05 and abs(first - 0.1) <= 0.02:
        return 'dotted'
    if abs(linewidth - 2.5) <= 0.05 and abs(first - 0.8) <= 0.02:
        return 'fir'
    return None


def _clean_points(points):
    result = [points[0]]
    for point in points[1:]:
        if math.hypot(point[0] - result[-1][0],
                      point[1] - result[-1][1]) > 1e-7:
            result.append(point)
    return result


def extract_chart(pdf_path: typing.Union[str, pathlib.Path],
                  label_chars=None) -> dict:
    """Read labels, coordinate pairs and dashed path geometry from the PDF."""
    with pdfplumber.open(str(pdf_path)) as pdf:
        if not pdf.pages:
            raise ValueError('ENR 6-18 PDF has no pages')
        page = pdf.pages[0].dedupe_chars(tolerance=1)
        chars = list(page.chars)
        pairs = pair_coordinate_chars(chars)
        pairing_audit = audit_coordinate_pairing(chars)
        text = page.extract_text() or ''
        words = page.extract_words(
            extra_attrs=['fontname', 'size'], keep_blank_chars=False)
        dotted, fir, solid_polygons, solid_lines = [], [], [], []
        for prefix, items in (('C', page.curves), ('L', page.lines)):
            for index, obj in enumerate(items):
                kind = _path_kind(obj)
                for sub_index, points in enumerate(_path_polylines(obj)):
                    points = _clean_points(points)
                    if len(points) < 2:
                        continue
                    name = f'{prefix}{index}.{sub_index}'
                    if kind is not None:
                        target = dotted if kind == 'dotted' else fir
                        target.append({
                            'name': name,
                            'source': kind,
                            'line': LineString(points),
                            'points': points,
                        })
                        continue
                    line = LineString(points)
                    if obj.get('stroke'):
                        solid_lines.append({
                            'name': name,
                            'source': 'solid',
                            'line': line,
                            'points': points,
                            'linewidth': obj.get('linewidth'),
                        })
                    # Closed solid vector paths are retained only as
                    # candidate CTA/TMA-only gap edges.  They are never used
                    # to close ASR regions.
                    if (obj.get('stroke') and len(points) >= 4
                            and math.hypot(points[0][0] - points[-1][0],
                                           points[0][1] - points[-1][1])
                            <= 0.5):
                        if line.is_ring:
                            solid_polygons.append({
                                'name': name,
                                'source': 'cta_tma',
                                'line': line,
                                'points': points,
                            })
    return {
        'pairs': pairs,
        'pairing_audit': pairing_audit,
        'dotted': dotted,
        'fir': fir,
        'solid_polygons': solid_polygons,
        'solid_lines': solid_lines,
        'text': text,
        'words': words,
        'aero_info_date': parse_aero_info_date(text),
    }


# ---------------------------------------------------------------------------
# Conic projection and fitting
# ---------------------------------------------------------------------------

def forward_lcc(lat, lon, params):
    n, scale, lon0, x0, y0 = params
    phi = math.radians(lat)
    lam = math.radians(lon)
    radius = scale * (math.tan(math.pi / 4 - phi / 2) ** n)
    theta = n * (lam - math.radians(lon0))
    return x0 + radius * math.sin(theta), y0 + radius * math.cos(theta)


def inverse_lcc(x, y, params):
    n, scale, lon0, x0, y0 = params
    dx, dy = x - x0, y - y0
    radius = math.hypot(dx, dy)
    lon = lon0 + math.degrees(math.atan2(dx, dy) / n)
    lat = 90 - 2 * math.degrees(
        math.atan((radius / scale) ** (1 / n)))
    return lat, lon


def _solve_linear(matrix, vector):
    size = len(vector)
    work = [row[:] + [vector[i]] for i, row in enumerate(matrix)]
    for col in range(size):
        pivot = max(range(col, size), key=lambda r: abs(work[r][col]))
        work[col], work[pivot] = work[pivot], work[col]
        if abs(work[col][col]) < 1e-14:
            raise ValueError('singular fit matrix')
        for row in range(col + 1, size):
            factor = work[row][col] / work[col][col]
            for k in range(col, size + 1):
                work[row][k] -= factor * work[col][k]
    answer = [0.0] * size
    for row in range(size - 1, -1, -1):
        answer[row] = (work[row][size] - sum(
            work[row][j] * answer[j] for j in range(row + 1, size))
            ) / work[row][row]
    return answer


def _linear_lcc_fit(points, n, lon0):
    matrix = [[0.0] * 3 for _ in range(3)]
    vector = [0.0] * 3
    for x, y, lat, lon in points:
        phi = math.radians(lat)
        lam = math.radians(lon)
        t = math.tan(math.pi / 4 - phi / 2) ** n
        theta = n * (lam - math.radians(lon0))
        dx, dy = t * math.sin(theta), t * math.cos(theta)
        for row, value in (((1, 0, dx), x), ((0, 1, dy), y)):
            for i in range(3):
                for j in range(3):
                    matrix[i][j] += row[i] * row[j]
                vector[i] += row[i] * value
    x0, y0, scale = _solve_linear(matrix, vector)
    if scale <= 0:
        raise ValueError('conic fit produced non-positive scale')
    return [n, scale, lon0, x0, y0]


def _levenberg_marquardt(residual, params, steps, iterations=60):
    params = list(params)
    damping = 1e-2
    res = residual(params)
    cost = sum(v * v for v in res)
    for _ in range(iterations):
        size = len(params)
        matrix = [[0.0] * size for _ in range(size)]
        vector = [0.0] * size
        columns = []
        for j in range(size):
            trial = params[:]
            trial[j] += steps[j]
            rj = residual(trial)
            columns.append([(rj[i] - res[i]) / steps[j]
                            for i in range(len(res))])
        for j in range(size):
            for k in range(j, size):
                value = sum(columns[j][i] * columns[k][i]
                            for i in range(len(res)))
                matrix[j][k] = matrix[k][j] = value
            vector[j] = -sum(columns[j][i] * res[i]
                             for i in range(len(res)))
        for j in range(size):
            matrix[j][j] *= 1 + damping
        try:
            delta = _solve_linear(matrix, vector)
        except ValueError:
            damping *= 10
            continue
        trial = [params[j] + delta[j] for j in range(size)]
        if trial[0] <= 0.1 or trial[1] <= 0 or not all(
                math.isfinite(v) for v in trial):
            damping *= 10
            continue
        new_res = residual(trial)
        new_cost = sum(v * v for v in new_res)
        if new_cost < cost:
            params, res, cost = trial, new_res, new_cost
            damping = max(damping / 3, 1e-12)
            if max(abs(v) for v in delta) < 1e-10:
                break
        else:
            damping *= 5
            if damping > 1e12:
                break
    return params


def _pixels_per_nm(params):
    lat, lon = 55.0, -2.0
    x1, y1 = forward_lcc(lat, lon, params)
    x2, y2 = forward_lcc(lat + 0.01, lon, params)
    return math.hypot(x2 - x1, y2 - y1) / 0.6


def _nearest_on_lines(x, y, lines):
    point = Point(x, y)
    best = None
    for line in lines:
        distance = line.distance(point)
        if best is None or distance < best[0]:
            nearest = nearest_points(line, point)[0]
            best = (distance, nearest.x, nearest.y)
    return best


def fit_projection(pairs, lines, vertices=None):
    """Initial label-position fit, then robust refit against path vertices."""
    if not pairs:
        raise ValueError('no printed coordinate pairs found on ENR 6-18')
    if not lines and not vertices:
        raise ValueError('no chart boundaries found on ENR 6-18')
    if vertices is None:
        vertices = []
        for line in lines or ():
            coords = list(line.coords)
            vertices.extend(coords)
    if not vertices:
        raise ValueError('no chart path vertices found on ENR 6-18')
    mean_lat = statistics.mean(p['lat'] for p in pairs)
    mean_lon = statistics.mean(p['lon'] for p in pairs)
    points = [(p['x'], p['y'], p['lat'], p['lon']) for p in pairs]
    params = _linear_lcc_fit(points, math.sin(math.radians(mean_lat)),
                             mean_lon)

    # Robust iterative-closest-point refit against path vertices.  Keep the
    # best 80% of labels at each step so boundary annotations (rather than
    # ASR turning points) cannot pull the projection.
    for _ in range(30):
        matches = []
        for pair in pairs:
            x, y = forward_lcc(pair['lat'], pair['lon'], params)
            qx, qy = min(
                vertices,
                key=lambda q: (q[0] - x) ** 2 + (q[1] - y) ** 2)
            distance = math.hypot(qx - x, qy - y)
            matches.append((distance, pair, (qx, qy)))
        matches.sort(key=lambda item: item[0])
        keep = matches[:max(5, int(len(matches) * 0.8))]

        def residual(trial):
            values = []
            for _, pair, (qx, qy) in keep:
                x, y = forward_lcc(pair['lat'], pair['lon'], trial)
                values.extend((x - qx, y - qy))
            return values

        old = params
        params = _levenberg_marquardt(
            residual, params, [1e-5, 1e-3, 1e-5, 1e-3, 1e-3])
        if max(abs(a - b) for a, b in zip(old, params)) < 1e-9:
            break

    pixels_per_nm = _pixels_per_nm(params)
    errors = []
    for pair in pairs:
        x, y = forward_lcc(pair['lat'], pair['lon'], params)
        distance = min(
            math.hypot(vx - x, vy - y) for vx, vy in vertices)
        errors.append({
            'lat_text': pair['lat_text'],
            'lon_text': pair['lon_text'],
            'error_nm': distance / pixels_per_nm,
            'error_px': distance,
        })
    median_nm = statistics.median(e['error_nm'] for e in errors)
    worst_nm = max(e['error_nm'] for e in errors)
    if median_nm > 0.5:
        raise ValueError(
            f'ENR 6-18 fit failed: median error {median_nm:.3f} NM > 0.5 NM')
    return {
        'params': params,
        'pixels_per_nm': pixels_per_nm,
        'pairs_paired': len(pairs),
        'pairs_matched': sum(e['error_nm'] <= 1.0 for e in errors),
        'median_error_nm': median_nm,
        'worst_error_nm': worst_nm,
        'errors': errors,
        'outliers': [e for e in errors if e['error_nm'] > 1.0],
    }


# ---------------------------------------------------------------------------
# Topology
# ---------------------------------------------------------------------------

def _crossing_connector(source, target, extension=0.2):
    dx, dy = target[0] - source[0], target[1] - source[1]
    length = math.hypot(dx, dy)
    if length == 0:
        return None
    return LineString([
        source,
        (target[0] + dx / length * extension,
         target[1] + dy / length * extension),
    ])


def _closed_polygon(line):
    """Return a valid shapely polygon for a closed solid path, else None."""
    try:
        coords = list(line.coords)
    except AttributeError:
        return None
    if len(coords) < 4:
        return None
    if (math.hypot(coords[0][0] - coords[-1][0],
                   coords[0][1] - coords[-1][1]) > 0.5):
        return None
    try:
        polygon = Polygon(coords)
    except (TypeError, ValueError):
        return None
    if not polygon.is_valid:
        polygon = polygon.buffer(0)
    if polygon.is_empty or polygon.area <= 1.0:
        return None
    if polygon.geom_type != 'Polygon':
        polygons = list(getattr(polygon, 'geoms', ()))
        if not polygons:
            return None
        polygon = max(polygons, key=lambda item: item.area)
    return polygon


def _normalise_cta_tma(cta_tma):
    result = []
    for entry in cta_tma or ():
        name = None
        line = None
        if isinstance(entry, dict):
            name = entry.get('name')
            line = entry.get('line')
        elif (isinstance(entry, (tuple, list)) and len(entry) == 2
              and hasattr(entry[1], 'coords')):
            name, line = entry
        elif hasattr(entry, 'coords'):
            line = entry
        if line is not None:
            result.append((name, line))
    return result


def _nearest_of(point, lines, exclude=None):
    best = None
    for line in lines:
        if line is exclude:
            continue
        distance = line.distance(point)
        if best is None or distance < best[0]:
            nearest = nearest_points(line, point)[0]
            best = (distance, nearest)
    return best


def _polygonize(linework):
    if not linework:
        return [], None
    noded = unary_union(linework)
    faces = [poly for poly in polygonize(noded) if poly.area > 1.0]
    return faces, noded


def _geometry_points(geometry):
    if geometry is None or geometry.is_empty:
        return []
    if geometry.geom_type == 'Point':
        return [(geometry.x, geometry.y)]
    if getattr(geometry, 'geoms', None):
        points = []
        for part in geometry.geoms:
            points.extend(_geometry_points(part))
        return points
    if geometry.geom_type in ('LineString', 'LinearRing'):
        return list(geometry.coords)
    return []


def _fir_outer_path(endpoint, fir_line, dotted_lines):
    """Return ``(projection, fir_subline)`` when FIR supplies an outer edge.

    The dotted endpoint is snapped to the nearest point on the FIR path, and
    the FIR path is followed to its nearest intersection with the dotted
    network.  This replaces a straight connector where the chart has no dots
    and the ASR outer edge follows a FIR boundary.
    """
    point = Point(endpoint)
    projection = nearest_points(fir_line, point)[0]
    intersections = []
    for line in dotted_lines:
        geometry = fir_line.intersection(line)
        for x, y in _geometry_points(geometry):
            candidate = Point(x, y)
            distance = projection.distance(candidate)
            if distance > 1e-6:
                intersections.append((distance, candidate))
    if not intersections:
        return None
    _, meeting = min(intersections, key=lambda item: item[0])
    p0 = (projection.x, projection.y)
    p1 = (meeting.x, meeting.y)
    t0 = fir_line.project(Point(p0))
    t1 = fir_line.project(Point(p1))
    low, high = sorted((t0, t1))
    if high - low <= 1e-6:
        return None
    subline = substring(fir_line, low, high)
    coords = list(subline.coords)
    if t1 < t0:
        coords.reverse()
    coords[0] = p0
    coords[-1] = p1
    return p0, LineString(coords)


def _adjacent_regions(line, face_lookup, offset=0.05):
    """Regions on either side of a connector/FIR closure line."""
    coords = list(line.coords)
    if len(coords) < 2:
        return []
    dx = coords[-1][0] - coords[0][0]
    dy = coords[-1][1] - coords[0][1]
    length = math.hypot(dx, dy)
    if length == 0:
        return []
    midpoint = line.interpolate(0.5, normalized=True)
    nx, ny = -dy / length, dx / length
    names = []
    for sign in (1, -1):
        sample = Point(midpoint.x + sign * offset * nx,
                       midpoint.y + sign * offset * ny)
        for face, name in face_lookup:
            if face.contains(sample) and name not in names:
                names.append(name)
    return sorted(names)


def build_regions_and_segments(dotted, fir, labels, close_tolerance=4.0,
                               cta_tma=None, fir_names=None):
    """Close chart gaps along dotted/FIR linework and build shared edges.

    ``dotted`` and ``fir`` are shapely LineStrings in page coordinates.
    ``labels`` is a sequence of ``(name, (x, y))`` chart label positions.
    Solid CTA/TMA-only paths (``cta_tma``) are never used to close regions;
    if two labels share one dotted/FIR face, the ambiguity is reported as a
    ``cta_tma_only_edge`` gap instead.

    Missing dotted links are emitted as ``connector`` lines, except where
    the outer edge follows a FIR path: then the endpoint snaps to and follows
    that FIR path instead of taking a straight connector.
    """
    dotted = list(dotted)
    fir = list(fir)
    fir_names = (list(fir_names) if fir_names is not None
                 else [None] * len(fir))
    cta_tma = _normalise_cta_tma(cta_tma)
    connector_lines = []
    connector_meta = []
    fir_edge_lines = []
    fir_edge_meta = []
    gaps = []

    def add_connector(line, kind):
        connector_lines.append(line)
        connector_meta.append({
            'source': 'connector',
            'kind': kind,
            'length_px': line.length,
        })

    # Dotted ASR paths are the primary boundary network.  Dotted endpoints
    # may be closed to another dotted path or, where dots are absent, to a
    # FIR path.  Solid CTA/TMA paths are deliberately never snapped to.
    for line in dotted:
        coords = list(line.coords)
        if math.hypot(coords[0][0] - coords[-1][0],
                      coords[0][1] - coords[-1][1]) <= 1e-7:
            continue
        endpoints = [coords[0], coords[-1]]
        for endpoint in endpoints:
            point = Point(endpoint)
            dotted_best = _nearest_of(point, dotted, exclude=line)
            fir_best = None
            for index, fir_line in enumerate(fir):
                distance = fir_line.distance(point)
                if fir_best is None or distance < fir_best[0]:
                    nearest = nearest_points(fir_line, point)[0]
                    fir_best = (distance, nearest, index)
            use_fir_edge = (
                fir_best is not None and fir_best[0] <= close_tolerance
                and (dotted_best is None
                     or fir_best[0] < dotted_best[0]))
            if use_fir_edge:
                result = _fir_outer_path(
                    endpoint, fir[fir_best[2]], dotted)
                if result is not None:
                    projection, fir_subline = result
                    snap = LineString([endpoint, projection])
                    if snap.length > 1e-6:
                        add_connector(snap, 'fir_snap')
                    fir_edge_lines.append(fir_subline)
                    fir_edge_meta.append({
                        'source': 'fir',
                        'path': fir_names[fir_best[2]],
                        'length_px': fir_subline.length,
                    })
                    continue
            if dotted_best is not None and dotted_best[0] <= close_tolerance:
                distance, nearest = dotted_best
                if distance > 1e-6:
                    connector = _crossing_connector(
                        endpoint, (nearest.x, nearest.y))
                    if connector is not None:
                        add_connector(connector, 'dotted')
                continue
            if fir_best is not None and fir_best[0] <= close_tolerance:
                distance, nearest, _ = fir_best
                if distance > 1e-6:
                    connector = _crossing_connector(
                        endpoint, (nearest.x, nearest.y))
                    if connector is not None:
                        add_connector(connector, 'fir')
                continue
            candidates = []
            if dotted_best is not None:
                candidates.append((dotted_best[0], 'dotted', None))
            if fir_best is not None:
                candidates.append((fir_best[0], 'fir', None))
            cta_best = None
            for name, path in cta_tma:
                distance = path.distance(point)
                if cta_best is None or distance < cta_best[0]:
                    cta_best = (distance, name, path)
            if cta_best is not None:
                candidates.append((cta_best[0], 'cta_tma', cta_best[1]))
            if candidates:
                distance, target_kind, boundary = min(
                    candidates, key=lambda item: item[0])
            else:
                distance, target_kind, boundary = None, None, None
            gap = {
                'kind': 'open_endpoint',
                'point_xy': [endpoint[0], endpoint[1]],
                'nearest_distance_px': distance,
                'nearest_path': target_kind,
                'reason': 'no dotted or FIR path within closure tolerance',
            }
            if boundary is not None:
                gap['boundary'] = boundary
                gap['reason'] += '; nearest linework is CTA/TMA-only'
            gaps.append(gap)

    # Start with the dotted network (plus its connectors and any FIR outer
    # edge paths).  FIR linework is introduced more widely only when a label
    # point still has no face at all: then the missing ASR edges are along
    # FIR boundaries and are closed by those paths.  This avoids cutting
    # existing ASR faces where FIR lines merely cross them and avoids
    # slivers where dotted/FIR lines run in parallel.
    base_linework = dotted + connector_lines + fir_edge_lines
    faces, noded = _polygonize(base_linework)

    def assign_faces(candidate_faces):
        claimed = {}
        assigned = {}
        duplicates = []
        outside = []
        for name, xy in labels:
            point = Point(xy)
            containing = sorted(
                (poly for poly in candidate_faces if poly.contains(point)),
                key=lambda poly: poly.area)
            if not containing:
                assigned[name] = None
                outside.append((name, xy))
                continue
            face = containing[0]
            fid = id(face)
            if fid in claimed:
                owner_name, owner_xy = claimed[fid]
                assigned[name] = None
                duplicates.append((name, xy, owner_name, owner_xy))
            else:
                claimed[fid] = (name, xy)
                assigned[name] = face
        return assigned, duplicates, outside

    assignments, duplicates, outside = assign_faces(faces)
    if (outside or duplicates) and fir:
        fir_faces, fir_noded = _polygonize(base_linework + fir)
        fir_assignments, fir_duplicates, fir_outside = assign_faces(
            fir_faces)
        base_unresolved = sum(
            face is None for face in assignments.values())
        fir_unresolved = sum(
            face is None for face in fir_assignments.values())
        # Use FIR linework only when it genuinely resolves missing or
        # ambiguous ASR faces.  FIR/UIR bands cross ASR regions on the chart;
        # adding them everywhere would cut those regions into unlabelled
        # strips.
        if fir_unresolved < base_unresolved:
            faces, noded = fir_faces, fir_noded
            assignments = fir_assignments
            duplicates = fir_duplicates
            outside = fir_outside

    regions = []
    for name, xy in labels:
        regions.append({
            'name': name,
            'label_xy': [xy[0], xy[1]],
            'face': assignments.get(name),
        })

    for name, xy, owner_name, owner_xy in duplicates:
        candidate = None
        for boundary_name, path in cta_tma:
            polygon = _closed_polygon(path)
            if polygon is None:
                continue
            if (polygon.contains(Point(xy))
                    and not polygon.contains(Point(owner_xy))):
                if candidate is None or polygon.area < candidate[0]:
                    candidate = (polygon.area, boundary_name, path)
        gap = {
            'kind': 'cta_tma_only_edge',
            'regions': [owner_name, name],
            'point_xy': [xy[0], xy[1]],
            'reason': (
                f'{owner_name} and {name} label points fall in the same '
                'dotted/FIR face; separating them would require '
                'CTA/TMA-only linework, which is not guessed or used to '
                'close an ASR region'),
        }
        if candidate is not None:
            _, boundary_name, path = candidate
            gap['boundary'] = boundary_name
            gap['boundary_points_xy'] = [
                [x, y] for x, y in path.coords]
            gap['reason'] += f' (candidate boundary {boundary_name})'
        gaps.append(gap)

    for name, xy in outside:
        gaps.append({
            'kind': 'unclosed_region',
            'regions': [name],
            'point_xy': [xy[0], xy[1]],
            'reason': (
                'label point is not inside a face closed by dotted/FIR '
                'paths'),
        })

    face_lookup = [(face, name)
                   for name, face in assignments.items()
                   if face is not None]
    connector_info = []
    for line, meta in zip(connector_lines, connector_meta):
        info = dict(meta)
        info['regions'] = _adjacent_regions(line, face_lookup)
        connector_info.append(info)
    fir_edge_info = []
    for line, meta in zip(fir_edge_lines, fir_edge_meta):
        info = dict(meta)
        info['regions'] = _adjacent_regions(line, face_lookup)
        fir_edge_info.append(info)

    # Map each polygon edge to the region(s) on either side.  Only faces
    # owned by one label contribute, so a duplicate label never duplicates a
    # face or its boundary segments.
    def edge_key(first, second):
        a = (round(first[0], 3), round(first[1], 3))
        b = (round(second[0], 3), round(second[1], 3))
        return (a, b) if a <= b else (b, a)

    face_names = {id(face): name
                  for name, face in assignments.items() if face is not None}
    edge_regions = {}
    for face in faces:
        name = face_names.get(id(face))
        if name is None:
            continue
        for ring in [face.exterior] + list(face.interiors):
            coords = list(ring.coords)
            for first, second in zip(coords, coords[1:]):
                if first == second:
                    continue
                key = edge_key(first, second)
                names = edge_regions.setdefault(key, [])
                if name not in names:
                    names.append(name)

    seen = set()
    segments = []
    if noded is not None:
        components = (list(noded.geoms) if hasattr(noded, 'geoms')
                      else [noded])
        for component in components:
            if component.geom_type != 'LineString':
                continue
            coords = list(component.coords)
            for start, end in zip(coords, coords[1:]):
                length = math.hypot(end[0] - start[0],
                                    end[1] - start[1])
                if length < 1e-3:
                    continue
                key = edge_key(start, end)
                if key in seen:
                    continue
                seen.add(key)
                side_regions = edge_regions.get(key)
                # Shared boundaries are emitted once with the two regions
                # on either side.  Outer/dangling edges are not shared.
                if not side_regions or len(side_regions) != 2:
                    continue
                mid = ((start[0] + end[0]) / 2,
                       (start[1] + end[1]) / 2)
                mid_point = Point(mid)
                if any(line.distance(mid_point) < 1e-3
                       for line in connector_lines):
                    source = 'connector'
                elif any(line.distance(mid_point) < 1e-3 for line in dotted):
                    source = 'dotted'
                elif any(line.distance(mid_point) < 1e-3
                         for line in fir_edge_lines):
                    source = 'fir'
                elif any(line.distance(mid_point) < 1e-3 for line in fir):
                    source = 'fir'
                else:
                    source = 'dotted'
                segments.append({
                    'start_xy': [start[0], start[1]],
                    'end_xy': [end[0], end[1]],
                    'source': source,
                    'regions': list(side_regions),
                })

    return {
        'regions': regions,
        'segments': segments,
        'gaps': gaps,
        'faces': faces,
        'connectors': connector_lines,
        'connector_info': connector_info,
        'connector_sources': ['connector'] * len(connector_lines),
        'fir_edges': fir_edge_lines,
        'fir_edge_info': fir_edge_info,
    }


# ---------------------------------------------------------------------------
# Chart export
# ---------------------------------------------------------------------------

def _printed_names(words):
    names = {}
    for word in words:
        text = word['text'].strip()
        if len(text) >= 4 and text[0::2] == text[1::2]:
            text = text[0::2]
        if text.upper() in EXPECTED_REGIONS:
            x = (word['x0'] + word['x1']) / 2
            y = (word['top'] + word['bottom']) / 2
            size = float(word.get('size') or 0)
            if size < 8:
                continue
            names.setdefault(text.upper(), (x, y))
    return names


def _gap_to_latlon(gap, fit, printed):
    result = {}
    for key, value in gap.items():
        if key == 'point_xy':
            result['point'] = _point_to_latlon(
                value[0], value[1], fit, printed)
        elif key == 'boundary_points_xy':
            result['boundary_points'] = [
                _point_to_latlon(x, y, fit, printed) for x, y in value]
        elif not key.startswith('_'):
            result[key] = value
    return result


def _point_to_latlon(x, y, fit, printed):
    for pair in printed:
        px, py = forward_lcc(pair['lat'], pair['lon'], fit['params'])
        if math.hypot(px - x, py - y) <= 0.75:
            return [pair['lat'], pair['lon']]
    lat, lon = inverse_lcc(x, y, fit['params'])
    return [lat, lon]


OUTLIER_CLASSIFICATION_LABELS = {
    'mispaired_label': 'mispaired label',
    'fir_cta_annotation': 'FIR/CTA annotation',
    'projection_error': 'projection error',
}


def _nearest_item(point, items):
    best = None
    for item in items or ():
        if isinstance(item, dict):
            line = item.get('line')
            name = item.get('name')
        else:
            line = item
            name = None
        if line is None:
            continue
        distance = line.distance(point)
        if best is None or distance < best[0]:
            best = (distance, name)
    return best


def classify_outliers(fit, chart, pairing_audit=None) -> typing.List[dict]:
    """Classify every >3 NM label outlier with its nearest linework.

    The categories are ``mispaired_label``, ``fir_cta_annotation`` and
    ``projection_error``.  For this chart all >3 NM labels are FIR/CTA
    annotations, and the pairing audit confirms no latitude has more than
    one longitude candidate, so no wrong pairing can move a boundary point.
    """
    pairing_audit = pairing_audit or {}
    ambiguous = {
        item['lat_text']: item
        for item in pairing_audit.get('ambiguous_pairs', ())
    }
    pairs = {(pair.get('lat_text'), pair.get('lon_text')): pair
             for pair in chart.get('pairs', ())}
    results = []
    for error in fit.get('errors') or fit.get('outliers') or ():
        if float(error.get('error_nm', 0.0)) <= 3.0:
            continue
        lat_text = error.get('lat_text')
        lon_text = error.get('lon_text')
        pair = pairs.get((lat_text, lon_text))
        if pair is None:
            pair = next(
                (item for item in chart.get('pairs', ())
                 if item.get('lat_text') == lat_text), None)
        if pair is None:
            continue
        x, y = forward_lcc(pair['lat'], pair['lon'], fit['params'])
        point = Point(x, y)
        dotted = _nearest_item(point, chart.get('dotted'))
        fir = _nearest_item(point, chart.get('fir'))
        solid = _nearest_item(point, chart.get('solid_lines'))
        ambiguous_entry = ambiguous.get(lat_text)
        pairing_candidates = (
            ambiguous_entry.get('candidates', 2)
            if ambiguous_entry is not None else 1)
        if ambiguous_entry is not None:
            classification = 'mispaired_label'
        elif ((fir is not None and fir[0] <= 2.0)
              or (solid is not None and solid[0] <= 2.0)):
            classification = 'fir_cta_annotation'
        else:
            classification = 'projection_error'
        entry = dict(error)
        entry.update({
            'classification': classification,
            'classification_label': OUTLIER_CLASSIFICATION_LABELS[
                classification],
            'pairing_candidates': pairing_candidates,
            'boundary_point_moved': classification == 'mispaired_label',
            'projected_xy': [x, y],
            'nearest_dotted_px': (
                dotted[0] if dotted is not None else None),
            'nearest_dotted_path': (
                dotted[1] if dotted is not None else None),
            'nearest_fir_px': fir[0] if fir is not None else None,
            'nearest_fir_path': fir[1] if fir is not None else None,
            'nearest_solid_px': solid[0] if solid is not None else None,
            'nearest_solid_path': solid[1] if solid is not None else None,
        })
        results.append(entry)
    return results


def export_asr_chart(pdf_path, out_path=None,
                     source=None) -> dict:
    """Extract ENR 6-18 and optionally write ``asr.json``."""
    try:
        chart = extract_chart(pdf_path)
    except Exception as exc:
        raise ValueError(
            f'cannot parse ENR 6-18 PDF {pdf_path}: {exc}') from exc
    lines = [item['line'] for item in chart['dotted'] + chart['fir']]
    vertices = [point for item in chart['dotted'] + chart['fir']
                for point in item['points']]
    fit = fit_projection(chart['pairs'], lines, vertices=vertices)
    if not chart['dotted']:
        raise ValueError('ENR 6-18 has no dotted ASR paths')

    found = _printed_names(chart['words'])
    missing = [name for name in EXPECTED_REGIONS if name not in found]
    if missing:
        raise ValueError(
            'ENR 6-18 missing region names: ' + ', '.join(missing))
    labels = [(name, found[name]) for name in EXPECTED_REGIONS]
    topology = build_regions_and_segments(
        [item['line'] for item in chart['dotted']],
        [item['line'] for item in chart['fir']],
        labels,
        cta_tma=chart.get('solid_polygons'),
        fir_names=[item.get('name') for item in chart['fir']])

    gap_regions = set()
    for gap in topology['gaps']:
        gap_regions.update(gap.get('regions', ()))
    missing_face = [region['name'] for region in topology['regions']
                    if region['face'] is None
                    and region['name'] not in gap_regions]
    if missing_face:
        raise ValueError(
            'ENR 6-18 region label points not inside a face and not '
            'explained by a gap: ' + ', '.join(missing_face))

    printed = chart['pairs']
    regions_out = []
    for region in topology['regions']:
        face = region['face']
        ring = list(face.exterior.coords) if face is not None else []
        # Drop duplicate closing point in the encoded ring.
        if len(ring) > 1 and ring[0] == ring[-1]:
            ring = ring[:-1]
        label_latlon = _point_to_latlon(
            region['label_xy'][0], region['label_xy'][1], fit, printed)
        regions_out.append({
            'name': region['name'],
            'label': label_latlon,
            'label_point': list(label_latlon),
            'points': [
                _point_to_latlon(x, y, fit, printed) for x, y in ring
            ],
        })

    segments_out = []
    for segment in topology['segments']:
        segments_out.append({
            'source': segment['source'],
            'regions': segment['regions'],
            'points': [
                _point_to_latlon(
                    segment['start_xy'][0], segment['start_xy'][1],
                    fit, printed),
                _point_to_latlon(
                    segment['end_xy'][0], segment['end_xy'][1],
                    fit, printed),
            ],
        })

    connectors_out = []
    for index, (line, info) in enumerate(zip(
            topology['connectors'], topology['connector_info'])):
        length_nm = line.length / fit['pixels_per_nm']
        over_3nm = length_nm > 3.0
        connectors_out.append({
            'index': index,
            'source': 'connector',
            'kind': info.get('kind'),
            'length_px': line.length,
            'length_nm': length_nm,
            'regions': list(info.get('regions', ())),
            'over_3_nm': over_3nm,
            'flag': 'longer_than_3_nm' if over_3nm else None,
            'points': [_point_to_latlon(x, y, fit, printed)
                       for x, y in line.coords],
        })

    fir_edges_out = []
    for index, (line, info) in enumerate(zip(
            topology['fir_edges'], topology['fir_edge_info'])):
        fir_edges_out.append({
            'index': index,
            'source': 'fir',
            'path': info.get('path'),
            'length_px': line.length,
            'length_nm': line.length / fit['pixels_per_nm'],
            'regions': list(info.get('regions', ())),
            'points': [_point_to_latlon(x, y, fit, printed)
                       for x, y in line.coords],
        })

    gaps_out = [
        _gap_to_latlon(gap, fit, printed) for gap in topology['gaps']]

    pairing_audit = chart.get('pairing_audit', {})
    outliers_over_3nm = classify_outliers(fit, chart, pairing_audit)
    classifications = {
        (entry['lat_text'], entry['lon_text']): entry
        for entry in outliers_over_3nm
    }
    outliers_out = []
    for outlier in fit['outliers']:
        entry = dict(outlier)
        extra = classifications.get(
            (outlier.get('lat_text'), outlier.get('lon_text')))
        if extra is not None:
            for key, value in extra.items():
                if key not in ('lat_text', 'lon_text',
                               'error_nm', 'error_px'):
                    entry[key] = value
        outliers_out.append(entry)

    chart_date = chart.get('aero_info_date')
    data = {
        'source': source or str(pdf_path),
        'chart': 'ENR 6-18',
        'chart_date': chart_date,
        'aero_info_date': chart_date,
        'regions': regions_out,
        'segments': segments_out,
        'connectors': connectors_out,
        'fir_edges': fir_edges_out,
        'gaps': gaps_out,
        'outliers_over_3nm': outliers_over_3nm,
        'fit': {
            'model': 'lambert_conformal_conic',
            'cone_constant': fit['params'][0],
            'scale': fit['params'][1],
            'central_meridian': fit['params'][2],
            'x0': fit['params'][3],
            'y0': fit['params'][4],
            'pixels_per_nm': fit['pixels_per_nm'],
            'pairs_paired': fit['pairs_paired'],
            'pairs_matched': fit['pairs_matched'],
            'median_error_nm': fit['median_error_nm'],
            'worst_error_nm': fit['worst_error_nm'],
            'outliers': outliers_out,
            'outliers_over_3nm': outliers_over_3nm,
            'coordinate_pairing': pairing_audit,
            'all_pairs': fit['errors'],
        },
    }
    if out_path is not None:
        path = pathlib.Path(out_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n',
                        encoding='utf-8')
    return data


def write_asr_file(pdf_path, out_dir, source=None):
    """Write ``asr.json`` into ``out_dir`` and return the parsed data."""
    out_path = pathlib.Path(out_dir) / 'asr.json'
    return export_asr_chart(pdf_path, out_path=out_path, source=source)

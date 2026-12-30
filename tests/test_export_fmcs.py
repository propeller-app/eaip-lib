import contextlib
import io
import json
import os
import pathlib
import tempfile
import unittest

from eaip.export import (FMC_FAILURES_FILE, FMC_FILE, export_fmcs,
                         write_fmc_file)
from scripts.export_all import cli, main


FIXTURES = pathlib.Path(__file__).parent / 'fixtures'
ENR_FILES = ('EG-ENR-2.1.html', 'EG-ENR-4.1.html', 'EG-ENR-5.1.html')

BOUNDARY = '520000N 0010000W - 520100N 0010100W - 520000N 0010000W.'


def _page(icao, heading, paragraphs, subsection='6'):
    """A small AD-2 page with one FMC-shaped section."""
    body = ''.join(f'<p>{text}</p>' for text in paragraphs)
    return (
        '<html><body>'
        f'<div id="{icao}-AD-2.22.{subsection}"><h6>{heading}</h6>{body}</div>'
        '</body></html>'
    )


def _page_without_fmc(icao):
    """An AD-2 page with no Frequency Monitoring Code section."""
    return (
        '<html><body>'
        f'<div id="{icao}-AD-2.22.6"><h6>Other procedures</h6>'
        '<p>No monitoring code here.</p></div>'
        '</body></html>'
    )


def _one_code():
    return _page('EGZZ', '6 Frequency Monitoring Code (FMC)', [
        'Pilots operating outside Example controlled airspace within the area '
        'defined by the following points and maintaining a listening watch '
        'only on Example Radar frequency, 123.450 MHz, are encouraged to '
        'select SSR code 0010.',
        BOUNDARY,
        'Selection of 0010 does not imply the receipt of an ATC service.',
    ])


class TestExportFMCs(unittest.TestCase):

    def test_one_code_keeps_leading_zeros_frequency_and_boundary(self):
        records, failures = export_fmcs(
            {'EG-AD-2.EGZZ.html': _one_code()})
        self.assertEqual(failures, [])
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0], {
            'icao': 'EGZZ',
            'code': '0010',
            'frequency': ['123.450'],
            'text': (
                'Pilots operating outside Example controlled airspace within '
                'the area defined by the following points and maintaining a '
                'listening watch only on Example Radar frequency, 123.450 '
                'MHz, are encouraged to select SSR code 0010. ' + BOUNDARY),
            'boundary': [
                {'lat': 52.0, 'lng': -1.0},
                {'lat': 52.016666666666666, 'lng': -1.0166666666666666},
                {'lat': 52.0, 'lng': -1.0},
            ],
            'source': 'EGZZ AD 2.22.6',
        })

    def test_boundary_ignores_trailing_prose_and_unicode_dash(self):
        page = _page('EGZZ', '6 Frequency Monitoring Code (FMC)', [
            'Pilots outside Example Ctrl within the area defined by the '
            'following points and listening only on Example Radar, 123.450 '
            'MHz, may select SSR code 0010.',
            '520000N 0010000W \u2013 520100N 0010100W \u2013 '
            '520000N 0010000W Selection of 0010 does not imply a service.',
        ])
        records, failures = export_fmcs({'EG-AD-2.EGZZ.html': page})
        self.assertEqual(failures, [])
        boundary = records[0]['boundary']
        self.assertEqual(len(boundary), 3)
        self.assertEqual(boundary[0], {'lat': 52.0, 'lng': -1.0})
        self.assertEqual(boundary[-1], boundary[0])
        self.assertIn('Selection of 0010',
                      records[0]['text'])

    def test_boundary_with_arc(self):
        from eaip.airspace.boundary import _destination
        centre = {'lat': 51.0, 'lng': -1.0}
        start = _destination(centre, 270.0, 10.0)
        end = _destination(centre, 0.0, 10.0)
        def fmt(point):
            def dms(v, lat):
                hem = ('N' if v >= 0 else 'S') if lat else ('E' if v >= 0 else 'W')
                v = abs(v)
                d = int(v)
                m = int((v - d) * 60)
                s = round(((v - d) * 60 - m) * 60)
                if s == 60:
                    s, m = 0, m + 1
                if m == 60:
                    m, d = 0, d + 1
                return f'{d:0{2 if lat else 3}d}{m:02d}{s:02d}{hem}'
            return f"{dms(point['lat'], True)} {dms(point['lng'], False)}"
        page = _page('EGZZ', '6 Frequency Monitoring Code (FMC)', [
            'Pilots outside Example airspace within the area defined below '
            'listening on Example Radar, 123.450 MHz, may select SSR code '
            '0010. ' + fmt(end) + ' - ' + fmt(start) +
            ' thence clockwise by the arc of a circle radius 10 NM centred '
            'on ' + fmt(centre) + ' to ' + fmt(end) + '.',
        ])
        records, failures = export_fmcs({'EG-AD-2.EGZZ.html': page})
        self.assertEqual(failures, [])
        boundary = records[0]['boundary']
        self.assertGreater(len(boundary), 30)
        self.assertAlmostEqual(boundary[0]['lat'], end['lat'], places=3)
        self.assertAlmostEqual(boundary[0]['lng'], end['lng'], places=3)
        self.assertEqual(boundary[-1], boundary[0])

    def test_unclosed_boundary_is_kept_as_prose_and_reported(self):
        page = _page('EGZZ', '6 Frequency Monitoring Code (FMC)', [
            'Pilots outside Example airspace within the area defined below '
            'listening on Example Radar, 123.450 MHz, may select SSR code '
            '0010. 520000N 0010000W - 520100N 0010100W - 520200N 0010200W.',
        ])
        records, failures = export_fmcs({'EG-AD-2.EGZZ.html': page})
        self.assertEqual(len(records), 1)
        self.assertIsNone(records[0]['boundary'])
        self.assertIn('520200N 0010200W', records[0]['text'])
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0]['icao'], 'EGZZ')
        self.assertEqual(failures[0]['code'], '0010')
        self.assertIn('boundary failed to parse', failures[0]['reason'])
        self.assertIn('not closed', failures[0]['reason'])

    def test_prose_only_radius_is_kept_and_reported_not_guessed(self):
        page = _page('EGZZ', '6 Frequency Monitoring Code (FMC)', [
            'Pilots outside Example airspace within a 20 NM radius of the '
            'airport listening on Example Radar, 123.450 MHz, may select SSR '
            'code 0010.',
        ])
        records, failures = export_fmcs({'EG-AD-2.EGZZ.html': page})
        self.assertEqual(len(records), 1)
        self.assertIsNone(records[0]['boundary'])
        self.assertIn('within a 20 NM radius', records[0]['text'])
        self.assertEqual(len(failures), 1)
        self.assertIn('boundary failed to parse', failures[0]['reason'])
        self.assertIn('no coordinate boundary', failures[0]['reason'])

    def test_fixture_gatwick_fmc_boundary_parses(self):
        page = (FIXTURES / 'EG-AD-2.EGKK.html').read_text(encoding='utf-8')
        records, failures = export_fmcs({'EG-AD-2.EGKK.html': page})
        self.assertEqual(failures, [])
        self.assertEqual([record['code'] for record in records], ['7012'])
        boundary = records[0]['boundary']
        self.assertEqual(len(boundary), 9)
        self.assertEqual(boundary[0], boundary[-1])

    def test_two_codes_in_one_clause_share_frequency_and_text(self):
        page = _page('EGZZ', '6 Frequency Monitoring Code (FMC)', [
            'Pilots operating outside Example CTR within the area defined by '
            'the following points and maintaining a listening watch on '
            'Example Radar, frequency 118.580 MHz, are encouraged to select '
            'SSR code 7366 (7367 for student solo pilots).',
            BOUNDARY,
            'Selection of SSR code 7366/7367 does not imply a service.',
        ])
        records, failures = export_fmcs({'EG-AD-2.EGZZ.html': page})
        self.assertEqual(failures, [])
        self.assertEqual([record['code'] for record in records],
                         ['7366', '7367'])
        self.assertEqual([record['frequency'] for record in records],
                         [['118.580'], ['118.580']])
        self.assertEqual(records[0]['text'], records[1]['text'])
        self.assertIn('SSR code 7366 (7367 for student solo pilots)',
                      records[1]['text'])
        self.assertIn(BOUNDARY, records[1]['text'])

    def test_independent_clauses_keep_their_own_frequency_and_text(self):
        page = _page('EGZZ', '5 Frequency Monitoring Code (FMC)', [
            'During the hours of Oxford Radar operation, pilots operating in '
            'the vicinity of Oxford Airport within the area defined by the '
            'following points and maintaining a listening watch only on '
            'Oxford Radar frequency, 125.090 MHz, are encouraged to select '
            'SSR code 4517.',
            BOUNDARY,
            'Selection of 4517 does not imply the receipt of an ATC service.',
            'Pilots operating in this area but within 5 NM of the edge of the '
            'Brize Norton CTR may choose to maintain a listening watch on '
            'Brize Radar (LARS) on channel, 124.280 and select SSR code 3727.',
        ])
        records, failures = export_fmcs({'EG-AD-2.EGZZ.html': page})
        self.assertEqual(failures, [])
        self.assertEqual([record['code'] for record in records],
                         ['4517', '3727'])
        self.assertEqual(records[0]['frequency'], ['125.090'])
        self.assertEqual(records[1]['frequency'], ['124.280'])
        self.assertIn('125.090 MHz', records[0]['text'])
        self.assertNotIn('125.090 MHz', records[1]['text'])
        self.assertIn('Brize Radar (LARS)', records[1]['text'])
        self.assertNotEqual(records[0]['text'], records[1]['text'])

    def test_solo_student_code_inherits_the_above_criteria_frequency(self):
        page = _page('EGZZ', '10 Frequency Monitoring Code', [
            'Pilots operating outside the Example CTR/CTA but within the '
            'area bounded by the following coordinates and maintaining a '
            'listening watch only on the Example Radar frequency, 119.855 '
            'MHz, may select code 5060 with mode Charlie.',
            'Solo student pilots fulfilling the above criteria may select '
            'code 5067 with mode Charlie.',
            BOUNDARY,
            'Selection of 5060/5067 does not imply the receipt of a service.',
        ])
        records, failures = export_fmcs({'EG-AD-2.EGZZ.html': page})
        self.assertEqual(failures, [])
        self.assertEqual([record['code'] for record in records],
                         ['5060', '5067'])
        self.assertEqual([record['frequency'] for record in records],
                         [['119.855'], ['119.855']])
        self.assertIn('Solo student pilots fulfilling the above criteria',
                      records[1]['text'])
        self.assertIn('listening watch only on the Example Radar frequency',
                      records[1]['text'])
        self.assertIn(BOUNDARY, records[1]['text'])

    def test_only_the_frequency_monitoring_code_section_counts(self):
        html = (
            '<html><body>'
            '<div id="EGZZ-AD-2.22.5"><h6>Other procedures</h6>'
            '<p>Pilots may select SSR code 7777 elsewhere.</p></div>'
            + _one_code().split('<body>', 1)[1].rsplit('</body>', 1)[0]
            + '</body></html>'
        )
        records, failures = export_fmcs({'EG-AD-2.EGZZ.html': html})
        self.assertEqual(failures, [])
        self.assertEqual([record['code'] for record in records], ['0010'])

    def test_section_without_a_code_is_a_failure(self):
        page = _page('EGZZ', '6 Frequency Monitoring Code (FMC)', [
            'Pilots should listen on Example Radar, 123.450 MHz.',
        ])
        records, failures = export_fmcs({'EG-AD-2.EGZZ.html': page})
        self.assertEqual(records, [])
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0]['icao'], 'EGZZ')
        self.assertEqual(failures[0]['code'], '')
        self.assertIn('no code', failures[0]['reason'])

    def test_page_without_the_section_is_not_a_failure(self):
        records, failures = export_fmcs(
            {'EG-AD-2.EGZZ.html': _page_without_fmc('EGZZ')})
        self.assertEqual(records, [])
        self.assertEqual(failures, [])

    def test_code_without_a_frequency_is_a_failure_and_no_record(self):
        page = _page('EGZZ', '6 Frequency Monitoring Code (FMC)', [
            'Pilots are encouraged to select SSR code 1234.',
        ])
        records, failures = export_fmcs({'EG-AD-2.EGZZ.html': page})
        self.assertEqual(records, [])
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0]['code'], '1234')
        self.assertIn('frequency', failures[0]['reason'])

    def test_a_year_is_not_a_code(self):
        page = _page('EGZZ', '5 Frequency Monitoring Code (FMC)', [
            'Pilots operating outside Example airspace within the area '
            'defined below and maintaining a listening watch only on Example '
            'Radar channel, 118.855, are encouraged to select SSR code 7047.',
            BOUNDARY,
            'Pilots are to comply with The Rules of the Air Regulations 2015.',
        ])
        records, failures = export_fmcs({'EG-AD-2.EGZZ.html': page})
        self.assertEqual(failures, [])
        self.assertEqual([record['code'] for record in records], ['7047'])

    def test_the_same_code_on_two_airfields_gives_two_records(self):
        pages = {
            'EG-AD-2.EGZY.html': _one_code().replace('EGZZ', 'EGZY'),
            'EG-AD-2.EGZZ.html': _one_code(),
        }
        records, failures = export_fmcs(pages)
        self.assertEqual(failures, [])
        self.assertEqual([record['icao'] for record in records],
                         ['EGZY', 'EGZZ'])
        self.assertEqual([record['code'] for record in records],
                         ['0010', '0010'])

    def test_source_falls_back_when_the_section_has_no_number(self):
        page = (
            '<html><body><div id="EGZZ-AD-2.22"><h6>Frequency Monitoring '
            'Code</h6><p>Pilots maintaining a listening watch only on '
            'Example Radar frequency, 123.450 MHz, may select SSR code '
            '0010.</p></div></body></html>'
        )
        records, failures = export_fmcs({'EG-AD-2.EGZZ.html': page})
        self.assertEqual(failures, [])
        self.assertEqual(records[0]['source'], 'EGZZ AD 2.22')

    def test_write_fmc_file_writes_records_and_failures(self):
        pages = {
            'EG-AD-2.EGZY.html': _page_without_fmc('EGZY'),
            'EG-AD-2.EGZZ.html': _page('EGZZ', '6 Frequency Monitoring Code '
                                       '(FMC)', [
                                           'Pilots may select SSR code 0010.',
                                       ]),
        }
        with tempfile.TemporaryDirectory() as directory:
            result = write_fmc_file(pages, directory)
            self.assertEqual(result['fmcs'], [])
            self.assertEqual(len(result['failures']), 1)
            self.assertEqual(
                json.loads((pathlib.Path(directory) / FMC_FILE).read_text(
                    encoding='utf-8')),
                [])
            self.assertEqual(
                json.loads(
                    (pathlib.Path(directory) / FMC_FAILURES_FILE).read_text(
                        encoding='utf-8')),
                result['failures'])

    def test_no_inheritance_without_the_above_criteria_reference(self):
        page = _page('EGZZ', '6 Frequency Monitoring Code (FMC)', [
            'Pilots maintaining a listening watch only on Example Radar '
            'frequency, 123.450 MHz, may select SSR code 0010.',
            'Other pilots may select SSR code 1234.',
        ])
        records, failures = export_fmcs({'EG-AD-2.EGZZ.html': page})
        self.assertEqual([r['code'] for r in records], ['0010'])
        self.assertEqual([f['code'] for f in failures], ['1234'])


class TestExportAllFMCs(unittest.TestCase):

    def _pages_dir(self, directory):
        pages = pathlib.Path(directory)
        for name in ENR_FILES:
            os.symlink(FIXTURES / name, pages / name)
        return pages

    def test_export_all_writes_fmcs_and_prints_a_failure_and_exits_one(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            pages = self._pages_dir(directory)
            (pages / 'EG-AD-2.EGZZ.html').write_text(
                _one_code(), encoding='utf-8')
            (pages / 'EG-AD-2.EGZY.html').write_text(
                _page('EGZY', '6 Frequency Monitoring Code (FMC)', [
                    'Pilots should listen on Example Radar, 123.450 MHz.',
                ]),
                encoding='utf-8')
            output = io.StringIO()
            error = io.StringIO()
            with contextlib.redirect_stdout(output), \
                    contextlib.redirect_stderr(error):
                code = cli(['--pages-dir', str(pages), '--out-dir', out])

            self.assertEqual(code, 1)
            self.assertIn(f'{FMC_FILE}: 1 entries', output.getvalue())
            self.assertIn(f'{FMC_FAILURES_FILE}: 1 failures',
                          output.getvalue())
            self.assertIn('no code', error.getvalue())
            records = json.loads(
                (pathlib.Path(out) / FMC_FILE).read_text(encoding='utf-8'))
            self.assertEqual([record['code'] for record in records], ['0010'])
            self.assertTrue(
                (pathlib.Path(out) / 'ctrs.json').is_file())
            self.assertTrue(
                (pathlib.Path(out) / 'airfields.json').is_file())

    def test_export_all_result_contains_fmc_records_and_failures(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            pages = self._pages_dir(directory)
            (pages / 'EG-AD-2.EGZZ.html').write_text(
                _one_code(), encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()):
                result = main(out_dir=out, fixtures_dir=FIXTURES,
                              pages_dir=pages)
            self.assertEqual(len(result['fmcs']), 1)
            self.assertEqual(result['fmc_failures'], [])


if __name__ == '__main__':
    unittest.main()

import contextlib
import io
import json
import os
import pathlib
import tempfile
import unittest

from eaip.export import (AERIAL_SITES_FAILURES_FILE, AERIAL_SITES_FILE,
                         AERODROME_NAVAIDS_FILE)
from scripts.export_all import OUTPUT_FILES, cli, export_all, main


FIXTURES = pathlib.Path(__file__).parent / 'fixtures'
ENR_FILES = ('EG-ENR-2.1.html', 'EG-ENR-4.1.html', 'EG-ENR-5.1.html')

# Invented tiny ENR-5.5 page: one point site with no activity time.
ENR55_HTML = (
    '<html><body><div id="ENR-5.5"><table><thead>'
    '<tr><th>Designation<br/>Lateral limits</th><th>Vertical Limits</th>'
    '<th>Operator/User<br/>Tel No</th><th>Remarks<br/>Activity times</th>'
    '</tr><tr><th>1</th><th>2</th><th>3</th><th>4</th></tr></thead><tbody>'
    '<tr row_id="1"><td><p>'
    '<span class="SD">TEST GLIDER SITE</span>'
    '<span class="sdParams" style="display: none;">TAIRSPACE;TXT_NAME;1</span>'
    '</p><p>'
    '<span class="SD">510000N</span>'
    '<span class="sdParams" style="display: none;">TAIRSPACE_VERTEX;GEO_LAT;1</span> '
    '<span class="SD">0010000W</span>'
    '<span class="sdParams" style="display: none;">TAIRSPACE_VERTEX;GEO_LONG;1</span>'
    '</p></td><td><p>Upper limit: '
    '<span class="SD">-</span>'
    '<span class="sdParams" style="display: none;">TAIRSPACE_VOLUME;VAL_DIST_VER_UPPER;1</span>'
    '</p><p>Lower limit: '
    '<span class="SD">-</span>'
    '<span class="sdParams" style="display: none;">TAIRSPACE_VOLUME;VAL_DIST_VER_LOWER;1</span>'
    '</p></td><td><p>-</p></td><td><p/></td></tr>'
    '</tbody></table></div></body></html>'
)


def link_enr(directory):
    """Put the ENR fixtures in ``directory`` without copying them."""
    for name in ENR_FILES:
        os.symlink(FIXTURES / name, pathlib.Path(directory) / name)


class TestExportAll(unittest.TestCase):

    def test_main_writes_every_file_with_a_non_empty_list(self):
        with tempfile.TemporaryDirectory() as directory:
            with contextlib.redirect_stdout(io.StringIO()):
                main(out_dir=directory, fixtures_dir=FIXTURES)
            for filename in OUTPUT_FILES:
                path = pathlib.Path(directory) / filename
                self.assertTrue(path.is_file(), filename)
                value = json.loads(path.read_text(encoding='utf-8'))
                self.assertIsInstance(value, list, filename)
                if filename == AERODROME_NAVAIDS_FILE:
                    # The AD 2 fixtures (EGKK and EGKR) print no NDB rows.
                    self.assertEqual(value, [], filename)
                else:
                    self.assertTrue(value, filename)

    def test_missing_fixture_raises(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(FileNotFoundError, 'ENR-2\\.1'):
                export_all(out_dir=directory, fixtures_dir=directory)


class TestPagesDirectory(unittest.TestCase):

    def test_reads_ad2_from_pages_dir_and_prints_counts(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            pages = pathlib.Path(directory)
            link_enr(pages)
            os.symlink(FIXTURES / 'EG-AD-2.EGKR.html',
                       pages / 'EG-AD-2.EGKR.html')
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = main(out_dir=out, fixtures_dir=FIXTURES,
                              pages_dir=pages)
            text = output.getvalue()
            self.assertIn(f'pages directory: {pages}', text)
            self.assertIn('AD 2 pages read: 1', text)
            self.assertEqual(result['ad2_pages_read'], 1)
            self.assertEqual(len(result['airspaces']['atzs']), 1)
            self.assertFalse(result['ad2_failures'])

    def test_date_and_pages_dir_are_mutually_exclusive(self):
        error = io.StringIO()
        with contextlib.redirect_stderr(error):
            with self.assertRaises(SystemExit) as raised:
                cli(['--date', '2026-11-26', '--pages-dir', 'somewhere'])
        self.assertEqual(raised.exception.code, 2)
        self.assertIn('not allowed with argument', error.getvalue())

    def test_missing_pages_dir_fails_clearly(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = pathlib.Path(directory) / 'missing'
            with self.assertRaisesRegex(FileNotFoundError,
                                        'pages directory missing'):
                export_all(out_dir=directory, fixtures_dir=FIXTURES,
                           pages_dir=missing)

    def test_pages_dir_without_enr_does_not_fall_back_to_fixtures(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            pages = pathlib.Path(directory)
            os.symlink(FIXTURES / 'EG-AD-2.EGKR.html',
                       pages / 'EG-AD-2.EGKR.html')
            error = io.StringIO()
            with contextlib.redirect_stderr(error), \
                    contextlib.redirect_stdout(io.StringIO()):
                code = cli(['--pages-dir', str(pages), '--out-dir', out])
            self.assertNotEqual(code, 0)
            self.assertIn('ENR-2.1', error.getvalue())
            self.assertIn(str(pages), error.getvalue())
            self.assertEqual(list(pathlib.Path(out).iterdir()), [])

    def test_date_without_enr_does_not_fall_back_to_fixtures(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            root = pathlib.Path(directory) / 'cache'
            pages = root / '2026-11-26'
            pages.mkdir(parents=True)
            os.symlink(FIXTURES / 'EG-AD-2.EGKR.html',
                       pages / 'EG-AD-2.EGKR.html')
            error = io.StringIO()
            with contextlib.redirect_stderr(error), \
                    contextlib.redirect_stdout(io.StringIO()):
                code = cli(['--date', '2026-11-26', '--cache-root', str(root),
                            '--out-dir', out])
            self.assertNotEqual(code, 0)
            self.assertIn('ENR-2.1', error.getvalue())
            self.assertIn(str(pages), error.getvalue())
            self.assertEqual(list(pathlib.Path(out).iterdir()), [])

    def test_missing_manifest_warns(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            root = pathlib.Path(directory) / 'cache'
            pages = root / '2026-11-26'
            pages.mkdir(parents=True)
            link_enr(pages)
            error = io.StringIO()
            with contextlib.redirect_stderr(error), \
                    contextlib.redirect_stdout(io.StringIO()):
                main(out_dir=out, fixtures_dir=FIXTURES,
                     date='2026-11-26', cache_root=root)
            self.assertIn('manifest.json', error.getvalue())

    def test_manifest_date_mismatch_warns(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            root = pathlib.Path(directory) / 'cache'
            pages = root / '2026-11-26'
            pages.mkdir(parents=True)
            link_enr(pages)
            (pages / 'manifest.json').write_text(
                json.dumps({'eaip_date': '2026-10-29'}), encoding='utf-8')
            error = io.StringIO()
            with contextlib.redirect_stderr(error), \
                    contextlib.redirect_stdout(io.StringIO()):
                main(out_dir=out, fixtures_dir=FIXTURES,
                     date='2026-11-26', cache_root=root)
            self.assertIn('2026-10-29', error.getvalue())

    def test_bad_ad2_page_does_not_stop_export_and_exits_one(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            pages = pathlib.Path(directory)
            link_enr(pages)
            os.symlink(FIXTURES / 'EG-AD-2.EGKR.html',
                       pages / 'EG-AD-2.EGKR.html')
            (pages / 'EG-AD-2.EGZZ.html').write_text(
                '<html></html>', encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                code = cli(['--pages-dir', str(pages), '--out-dir', out])
            self.assertEqual(code, 1)
            for filename in OUTPUT_FILES:
                self.assertTrue((pathlib.Path(out) / filename).is_file(),
                                filename)
            failures = json.loads(
                (pathlib.Path(out) / 'ad2_failures.json').read_text(
                    encoding='utf-8'))
            self.assertEqual(len(failures), 1)
            self.assertEqual(failures[0]['icao'], 'EGZZ')
            self.assertIn('failed to parse', failures[0]['reason'])


class TestOptionalEnr55(unittest.TestCase):

    def test_missing_page_is_not_an_error_and_removes_stale_files(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            pages = pathlib.Path(directory)
            link_enr(pages)
            for filename in (AERIAL_SITES_FILE, AERIAL_SITES_FAILURES_FILE):
                (pathlib.Path(out) / filename).write_text('[]',
                                                          encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                result = export_all(out_dir=out, fixtures_dir=FIXTURES,
                                    pages_dir=pages)
            self.assertIsNone(result['aerial_sites'])
            self.assertIsNone(result['aerial_sites_error'])
            for filename in (AERIAL_SITES_FILE, AERIAL_SITES_FAILURES_FILE):
                self.assertFalse((pathlib.Path(out) / filename).exists(),
                                 filename)

    def test_present_page_writes_sites_and_failures(self):
        with tempfile.TemporaryDirectory() as directory, \
                tempfile.TemporaryDirectory() as out:
            pages = pathlib.Path(directory)
            link_enr(pages)
            (pages / 'EG-ENR-5.5.html').write_text(ENR55_HTML,
                                                   encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                result = export_all(out_dir=out, fixtures_dir=FIXTURES,
                                    pages_dir=pages)
            self.assertEqual(len(result['aerial_sites']), 1)
            self.assertEqual(result['aerial_sites'][0]['name'],
                             'TEST GLIDER SITE')
            self.assertEqual(result['aerial_sites'][0]['source'], 'ENR-5.5')
            self.assertEqual(result['aerial_site_failures'], [])
            sites = json.loads(
                (pathlib.Path(out) / AERIAL_SITES_FILE).read_text(
                    encoding='utf-8'))
            failures = json.loads(
                (pathlib.Path(out) / AERIAL_SITES_FAILURES_FILE).read_text(
                    encoding='utf-8'))
            self.assertEqual(sites, result['aerial_sites'])
            self.assertEqual(failures, [])


if __name__ == '__main__':
    unittest.main()

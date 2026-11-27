import contextlib
import io
import json
import pathlib
import tempfile
import unittest

from scripts.export_all import OUTPUT_FILES, export_all, main


class TestExportAll(unittest.TestCase):

    def test_main_writes_every_file_with_a_non_empty_list(self):
        with tempfile.TemporaryDirectory() as directory:
            with contextlib.redirect_stdout(io.StringIO()):
                main(out_dir=directory)
            for filename in OUTPUT_FILES:
                path = pathlib.Path(directory) / filename
                self.assertTrue(path.is_file(), filename)
                value = json.loads(path.read_text(encoding='utf-8'))
                self.assertIsInstance(value, list, filename)
                self.assertTrue(value, filename)

    def test_missing_fixture_raises(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(FileNotFoundError, 'ENR-2\\.1'):
                export_all(out_dir=directory, fixtures_dir=directory)


if __name__ == '__main__':
    unittest.main()

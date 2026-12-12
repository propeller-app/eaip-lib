import unittest

from eaip.runway import Runway


def _runway(threshold_cell):
    """A runway with invented data; only the AD 2.12 elevation cell matters."""
    return Runway(None, ['09', '', '', '', '', threshold_cell])


class TestRunwayThresholdElevation(unittest.TestCase):

    def test_decimal_threshold_elevation_rounds_to_whole_feet(self):
        runway = _runway('THR 123.6 FT\nTDZ 124.4 FT')
        self.assertEqual(runway.elevation, 124)
        self.assertIsInstance(runway.elevation, int)

    def test_decimal_below_half_rounds_down(self):
        self.assertEqual(_runway('THR 45.2 FT\n-').elevation, 45)

    def test_half_foot_rounds_up(self):
        self.assertEqual(_runway('THR 46.5 FT\n-').elevation, 47)

    def test_integer_threshold_elevation_still_parses(self):
        self.assertEqual(_runway('THR 100 FT\n-').elevation, 100)

    def test_missing_threshold_elevation_is_none(self):
        self.assertIsNone(_runway('-').elevation)

    def test_tdz_elevation_without_thr_is_none(self):
        self.assertIsNone(_runway('TDZ 124.4 FT').elevation)


if __name__ == '__main__':
    unittest.main()
